"""UI separation and voice diagnostics contract for the feature-branch command center."""
from html.parser import HTMLParser
from fastapi.testclient import TestClient
from lifesync_ops.config import Config
from lifesync_ops.main import make_app


class ViewIndex(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack=[]
        self.ids={}
        self.visibility={}
        self.nav=[]

    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        parent=self.stack[-1][1] if self.stack else None
        current=attrs.get('data-workspace',parent)
        if 'data-workspace' in attrs:
            self.ids[current]=[]
            self.visibility[current]='hidden' not in attrs
        if current and 'id' in attrs:
            self.ids[current].append(attrs['id'])
        if 'data-nav-view' in attrs:
            self.nav.append(attrs['data-nav-view'])
        self.stack.append((tag,current))

    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        self.handle_endtag(tag)

    def handle_endtag(self,tag):
        for index in range(len(self.stack)-1,-1,-1):
            if self.stack[index][0]==tag:
                del self.stack[index:]
                return


def test_domain_views_have_distinct_content(tmp_path):
    with TestClient(make_app(Config(db_path=str(tmp_path/'views.db')))) as client:
        page=ViewIndex()
        page.feed(client.get('/').text)
        assert set(page.ids)=={'report','overview','agents','decisions','evidence','handover'}
        assert [key for key,visible in page.visibility.items() if visible]==['overview']
        assert sorted(page.nav)==sorted(page.ids)
        for identifier,correct_view in {
          'mic':'report','voice-check':'report','priority-orders':'overview',
          'consequence-map':'overview','agent-grid':'agents','agent-run-health':'agents',
          'decision-list':'decisions','plan-diff':'decisions','effects-ledger':'decisions',
          'evidence-content':'evidence','handover-risks':'handover',
          'generate-handover':'handover'
        }.items():
            assert identifier in page.ids[correct_view],identifier
            assert sum(ids.count(identifier) for ids in page.ids.values())==1,identifier


def test_voice_is_not_marked_ready_only_because_key_is_configured(tmp_path):
    cfg=Config(db_path=str(tmp_path/'voice.db'),gemini_key='example_only_key')
    with TestClient(make_app(cfg)) as client:
        info=client.get('/api/info').json()
        assert info['voice_enabled'] is True  # configured, not upstream handshake
        js=client.get('/static/command-center.js').text
        assert "d.type==='ready'" in js
        assert 'voiceModelReady=true' in js
        assert "voiceStage('voice-status','Connecting voice…')" in js
        assert "voiceStage('voice-status','Listening…')" in js
        assert js.index("if(d.type==='ready')") < js.index("voiceStage('voice-status','Listening…')")
        assert 'voice-check' in js
        assert client.get('/static/pcm-worklet.js').status_code==200


def test_sandbox_effects_still_work_after_view_change(tmp_path):
    with TestClient(make_app(Config(db_path=str(tmp_path/'effects.db')))) as client:
        response=client.post('/api/agents/intake',json={'kind':'cold_chain','equipment_id':'CHILL-01','temperature_c':12,'source':'demo'})
        assert response.status_code==200
        state=client.get('/api/state').json()
        assert state['operations']['metrics']['held_units']==200
        assert state['operations']['metrics']['orders_need_review']>0


def test_execution_ledger_keeps_event_identity_after_resolution(tmp_path):
    with TestClient(make_app(Config(db_path=str(tmp_path/'ledger.db'),supervisor_token='test-ledger-supervisor-token'))) as client:
        response=client.post('/api/agents/intake',json={'kind':'cold_chain','equipment_id':'CHILL-01','temperature_c':12,'source':'demo'})
        assert response.status_code==200
        event_id=response.json()['event_id']
        state=client.get('/api/state').json()
        assert any(e['id']==event_id and e['active'] for e in state['event_history'])
        actions={a['id']:a for a in state['history']}
        effects=state['operations']['recent_effects']
        assert effects
        assert all(actions[e['action_id']]['payload']['source_event']==event_id for e in effects)
        resolved=client.post(f'/api/events/{event_id}/resolve',headers={'X-Supervisor-Token':'test-ledger-supervisor-token'})
        assert resolved.status_code==200
        closed=resolved.json()
        assert any(e['id']==event_id and not e['active'] for e in closed['event_history'])
        assert {e['action_id'] for e in effects} <= {e['action_id'] for e in closed['operations']['recent_effects']}
        js=client.get('/static/command-center.js').text
        assert 'function buildEffectGroups(s)' in js
        assert 'data-ledger-group' in js
        assert 'payload.source_event' in js


def test_public_guest_demo_no_password_and_protected_supervisor(tmp_path):
    cfg=Config(db_path=str(tmp_path/'public-guest.db'),public_deployment=True,public_guest_demo=True,
               app_password='',session_secret='g'*40,supervisor_token='test-supervisor-token-123',external=False)
    with TestClient(make_app(cfg),base_url='https://testserver') as client:
        assert client.get('/api/info').status_code==401
        root=client.get('/',follow_redirects=False)
        assert root.status_code==200
        assert 'lifesync_ops_session' in root.headers['set-cookie']
        assert 'HttpOnly' in root.headers['set-cookie'] and 'Secure' in root.headers['set-cookie']
        assert client.get('/api/info').json()['public_guest_demo'] is True
        assert client.get('/api/state').status_code==200
        assert client.post('/api/demo/reset').status_code==403
        assert client.post('/api/events/webhook',json={}).status_code==403
        assert client.get('/login',follow_redirects=False).headers['location']=='/'

def test_public_guest_mode_refuses_external_actions(tmp_path):
    import pytest
    cfg=Config(db_path=str(tmp_path/'unsafe-guest.db'),public_deployment=True,public_guest_demo=True,
               session_secret='g'*40,external=True)
    with pytest.raises(RuntimeError,match='external actions disabled'):
        make_app(cfg)
