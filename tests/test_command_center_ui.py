"""Feature-preview UI contract, distinct from the original main-branch simulator."""
from fastapi.testclient import TestClient
from lifesync_ops.config import Config
from lifesync_ops.main import make_app


def test_command_center_only_feature_workspace(tmp_path):
    app = make_app(Config(db_path=str(tmp_path/'new_ui.db')))
    with TestClient(app) as client:
        response = client.get('/')
        assert response.status_code == 200
        page = response.text
        assert 'EVENT-TO-ACTION AI' in page
        assert 'Incident command' not in page
        assert 'Report store event' in page
        assert 'Store event register' in page
        assert 'Six' not in page or 'specialist' in page.lower() # no fixed demo claim
        assert 'id="unified-report"' in page
        assert 'id="natural-report"' in page
        assert 'id="mic"' in page
        assert 'agent-grid' in page
        assert 'decision-list' in page
        assert 'plan-diff' in page
        assert 'evidence-content' in page
        assert 'What changed on the floor?' not in page
        assert 'scenario-list' not in page
        assert 'KONDAPUR-01' in page
        assert 'INTERNAL WORKFLOWS ACTIVE' in page
        for path in ('/static/command-center.css','/static/command-center.js','/static/login.html','/static/login.css'):
            asset = client.get(path)
            assert asset.status_code == 200, path
            assert asset.content


def test_new_interface_backend_action_still_changes_store(tmp_path):
    with TestClient(make_app(Config(db_path=str(tmp_path/'effects.db')))) as client:
        response=client.post('/api/agents/intake',json={'kind':'cold_chain','equipment_id':'CHILL-01','temperature_c':12,'source':'demo'})
        assert response.status_code==200
        snapshot=client.get('/api/state').json()
        assert snapshot['operations']['metrics']['held_units']==200
        assert snapshot['operations']['metrics']['orders_need_review']>0


def test_private_preview_login_css_remains_public(tmp_path):
    cfg = Config(db_path=str(tmp_path/'private.db'), public_deployment=True,
                 app_password='a' * 24, session_secret='b' * 40,
                 supervisor_token='c' * 32)
    with TestClient(make_app(cfg)) as client:
        page = client.get('/login')
        assert page.status_code == 200
        assert 'One store event. Every next action coordinated.' in page.text
        assert client.get('/static/login.css').status_code == 200
        assert client.get('/static/command-center.js').status_code == 401


def test_rollback_is_not_a_global_dashboard_banner(tmp_path):
    """Only a recent auto-applied action may offer reversal, in Decisions."""
    app = make_app(Config(db_path=str(tmp_path/'undo-layout.db')))
    with TestClient(app) as client:
        page = client.get('/').text
        assert page.count('id="undo-banner"') == 1
        assert page.index('id="view-decisions"') < page.index('id="undo-banner"') < page.index('id="decision-list"')
        assert 'Just applied' not in page
        css = client.get('/static/command-center.css').text
        assert '#undo-banner[hidden]{display:none!important}' in css
        js = client.get('/static/command-center.js').text
        assert 'if(r.auto_executed?.length)startUndo(r.run_id)' in js
        assert 'if(d.run_id&&Number(d.auto_executed)>0)startUndo(d.run_id)' in js


def test_storepulse_name_and_accurate_next_step_ui(tmp_path):
    with TestClient(make_app(Config(db_path=str(tmp_path/'brand.db')))) as client:
        page=client.get('/').text
        assert 'StorePulse Ops' in page
        assert 'LifeSync Ops' not in page
        assert 'SANDBOX EFFECTS' not in page
        assert 'INTERNAL WORKFLOWS ACTIVE' in page
        js=client.get('/static/command-center.js').text
        assert "a.kind==='picking_priority_override'" in js
        assert "View assigned tasks" in js
        assert "if(to==='evidence')showEvidence('work')" in js
        assert 'sandbox actions completed' not in js


def test_event_to_action_sidebar_communicates_broader_scope(tmp_path):
    with TestClient(make_app(Config(db_path=str(tmp_path/'event-navigation.db')))) as client:
        page=client.get('/').text
        assert '<small>EVENT-TO-ACTION AI</small>' in page
        assert 'Report store event' in page
        assert 'Live operations' in page
        assert 'AI coordination' in page
        assert 'Approvals &amp; decisions' in page
        assert 'Store records' in page
        assert 'What changed, and what needs to happen?' in page
        assert 'INCIDENT COMMAND' not in page
        js=client.get('/static/command-center.js').text
        assert "overview:'LIVE OPERATIONS'" in js
        assert "report:'REPORT STORE EVENT'" in js
        assert "decisions:'APPROVALS & DECISIONS'" in js
        login=client.get('/static/login.html').text
        assert 'EVENT-TO-ACTION AI' in login


def test_preview_copy_is_precise_without_repeated_demo_labels(tmp_path):
    with TestClient(make_app(Config(db_path=str(tmp_path/'copy.db')))) as client:
        page=client.get('/').text
        login=client.get('/static/login.html').text
        js=client.get('/static/command-center.js').text
        assert 'DEMO STORE' not in page
        assert 'DEMO STORE' not in login
        assert 'SANDBOX DATABASE' not in page
        assert 'INTERNAL WORKFLOWS ACTIVE' in page
        assert 'sample store records' in page.lower()
        assert 'sample operational records' in login.lower()
        assert 'EXTERNAL EXECUTION ENABLED' in js


def test_report_page_redesign_avoids_plan_version_and_moves_microphone_settings(tmp_path):
    with TestClient(make_app(Config(db_path=str(tmp_path/'report-appearance.db')))) as client:
        page=client.get('/').text
        js=client.get('/static/command-center.js').text
        css=client.get('/static/command-center.css').text
        report=page.split('id="view-report"',1)[1].split('id="view-agents"',1)[0]
        assert report.count('id="voice-health-panel"') == 1
        assert report.index('id="voice-health-panel"') < report.index('id="intake"')
        assert 'aria-label="Microphone settings"' in report
        assert 'Microphone settings &amp; troubleshooting (optional)' not in report
        assert 'id="voice-result-done"' in report
        assert 'id="voice-pending-row"' in report
        assert 'Plan v'+chr(39) not in js
        assert "' internal update'" in js
        assert '#view-report .voice-result-head' in css
        assert '#view-report #voice-health-panel .voice-support-content' in css
        assert 'data-workspace="overview"' in page
        assert 'data-workspace="decisions"' in page



def test_no_plan_version_widgets_or_raw_agent_sources_are_shown(tmp_path):
    with TestClient(make_app(Config(db_path=str(tmp_path/'live-assessments.db')))) as client:
        page=client.get('/').text
        js=client.get('/static/command-center.js').text
        css=client.get('/static/command-center.css').text
        assert 'PLAN VERSION' not in page
        assert 'id="plan-version"' not in page
        assert 'id="plan-source"' not in page
        assert 'v0 → v0' not in page
        assert "Plan v"+chr(36)+"{" not in js
        assert "$('plan-version')" not in js
        assert "$('plan-source')" not in js
        assert 'function analysisSourceLabel(source)' in js
        assert 'Policy analysis (AI unavailable)' in js
        assert 'specialist assessments used policy-based analysis' in js
        assert 'Policy-based analysis' in js
        assert 'Gemini analysis' in js
        assert "agentResults[a.id].source||'rules'" not in js
        assert '.plan-version{' not in css
        assert 'function renderCoordination(' in js
        assert 'id="plan-diff"' in page


def test_single_voice_and_text_composer_with_no_examples(tmp_path):
    with TestClient(make_app(Config(db_path=str(tmp_path/'unified-report.db')))) as client:
        html=client.get('/').text
        js=client.get('/static/command-center.js').text
        css=client.get('/static/command-center.css').text
        report=html.split('id="view-report"',1)[1].split('id="view-agents"',1)[0]
        assert report.count('id="unified-report"')==1
        assert report.count('id="natural-report"')==1
        assert report.count('id="mic"')==1
        assert report.count('id="submit-natural"')==1
        assert 'id="voice-session"' in report
        assert 'id="voice-result"' in report
        assert 'id="coordination-panel"' in report
        assert 'id="voice-health-panel"' in report
        assert 'data-panel="replay"' not in report
        assert 'data-intake=' not in report
        assert 'role="tablist"' not in report
        assert 'id="run-cascade"' not in report
        assert 'id="run-single"' not in report
        assert 'Examples</button>' not in report
        assert 'Voice report</button>' not in report
        assert 'Type report</button>' not in report
        assert "function showTypedOutcome(result)" in js
        assert "showTypedOutcome(r);" in js
        assert "showVoiceOutcome(d)" in js
        assert "function setMicrophoneLabel(label)" in js
        assert "if(activeSubmit||socket)return;" in js
        assert "data-coordination-inspect=" in js
        assert "#view-report .report-composer" in css
        for kind in ('pickfaces','batches','handoffs'):
            assert f'data-evidence="{kind}"' in html


def test_unified_composer_preserves_voice_safety_tools_and_backend(tmp_path):
    from lifesync_ops.voice import tools
    with TestClient(make_app(Config(db_path=str(tmp_path/'unified-controls.db')))) as client:
        page=client.get('/').text
        js=client.get('/static/command-center.js').text
        assert 'id="finish-voice"' in page
        assert 'id="voice-check"' in page
        assert 'id="voice-meter-fill"' in page
        assert 'id="photo-file"' in page
        assert 'id="vision-btn"' in page
        assert "d.type==='ready'" in js
        assert "voicePreroll.push(e.data)" in js
        assert "for(const packet of voicePreroll)" in js
        assert "runNatural()" in js
        assert "showCoordinationChecking(" in js
        assert "voiceOutcome" in js
        kinds=tools()[0]['function_declarations'][0]['parameters']['properties']['kind']['enum']
        for kind in ('receiving_shortage','pick_face_empty','near_expiry_batch','rider_handoff_delay','peak_staff_gap'):
            assert kind in kinds



def test_agent_cards_explain_gemini_failures_without_leaking_raw_backend_labels(tmp_path):
    with TestClient(make_app(Config(db_path=str(tmp_path/'gemini-diagnostics.db')))) as client:
        html=client.get('/').text
        js=client.get('/static/command-center.js').text
        assert '/static/command-center.js?v=' in html
        assert 'agent-provider-notice' in js
        assert 'function geminiFailureLabel(reason)' in js
        assert 'Gemini request timed out' in js
        assert 'Gemini usage or rate limit reached' in js
        assert 'Gemini API access rejected' in js
        assert 'Gemini model not available for this key' in js
        assert 'Gemini service temporarily unavailable' in js
        assert "evt.phase==='fallback'" in js
        assert "reasons.map(geminiFailureLabel)" in js
        assert "geminiFailureLabel(p.reason)" in js
        assert "Provider details remain in the execution trace." in js
        assert 'id="agent-run-findings"' in html
