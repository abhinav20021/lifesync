import pytest
from fastapi.testclient import TestClient
from lifesync_ops.config import Config
from lifesync_ops.main import make_app

TOKEN='test-supervisor-token-very-long-and-secret'

@pytest.fixture
def client(tmp_path):
    cfg=Config(db_path=str(tmp_path/'ops.db'),supervisor_token=TOKEN,
               gemini_key='',external=False)
    with TestClient(make_app(cfg)) as c:
        yield c

def create(client,kind='cold_chain',**data):
    payload={'kind':kind,'source':'demo',**data}
    if kind=='cold_chain':payload.setdefault('equipment_id','CHILL-01')
    elif kind=='staff_absence':payload.setdefault('role','picker')
    elif kind=='supplier_delay':payload.update({'supplier_id':'DAIRY-07','delay_minutes':180}|data)
    r=client.post('/api/events',json=payload)
    assert r.status_code==200,r.text
    return r.json()

def approve(client,id,token=TOKEN):
    return client.post('/api/actions/'+id+'/approve',json={'reason':'Test supervisor approval'},headers={'X-Supervisor-Token':token})

def test_empty_state(client):
    state=client.get('/api/state').json()
    assert state['version']==0 and state['active_events']==[] and state['proposals']==[]

def test_cold_chain_dependencies_and_nonautomatic_execution(client):
    state=create(client,temperature_c=12)['plan']
    kinds={a['kind'] for a in state['proposals']}
    assert kinds=={'ticket','inventory_hold','call','order_review'}
    assert all(a['status']=='proposed' for a in state['proposals'])
    assert all(a['risk']=='high' for a in state['proposals'] if a['kind'] in ('inventory_hold','order_review'))

def test_unknown_asset_rejected(client):
    resp=client.post('/api/events',json={'kind':'cold_chain','equipment_id':'UNKNOWN-999'})
    assert resp.status_code==422
    assert client.get('/api/state').json()['version']==0

def test_unknown_store_rejected(client):
    r=client.post('/api/events',json={'kind':'cold_chain','equipment_id':'CHILL-01','store_id':'UNKNOWN'})
    assert r.status_code==422

def test_missing_supplier_delay_rejected(client):
    r=client.post('/api/events',json={'kind':'supplier_delay','supplier_id':'DAIRY-07'})
    assert r.status_code==422

def test_missing_staff_role_rejected(client):
    r=client.post('/api/events',json={'kind':'staff_absence','role':'unknown'})
    assert r.status_code==422

def test_stale_plan_cannot_be_approved(client):
    a=create(client,temperature_c=12)['plan']['proposals'][0]
    create(client,'staff_absence')
    r=approve(client,a['id'])
    assert r.status_code==409 and 'Stale' in r.json()['detail']
    history=client.get('/api/state').json()['history']
    assert any(x['id']==a['id'] and x['status']=='superseded' for x in history)

def test_compound_events_create_new_cross_event_workflows(client):
    create(client,'cold_chain',temperature_c=12)
    state=create(client,'staff_absence')['plan']
    assert any(a['event_key']=='combined:cold+staff' for a in state['proposals'])
    state=create(client,'supplier_delay')['plan']
    keys={a['event_key'] for a in state['proposals']}
    assert 'combined:cold+delay' in keys and 'combined:triple' in keys
    assert 'COMPOUND DISRUPTION' in state['risk_summary']

def test_supervisor_token_required(client):
    a=create(client)['plan']['proposals'][0]
    assert approve(client,a['id'],'badtoken').status_code==403
    assert approve(client,a['id'],'').status_code==403
    assert client.get('/api/state').json()['proposals'][0]['status']=='proposed'

def test_no_external_calls_when_disabled(client):
    a=next(a for a in create(client)['plan']['proposals'] if a['kind']=='call')
    r=approve(client,a['id']);assert r.status_code==200,r.text
    outcome=r.json()['action']
    assert outcome['status']=='executed_demo'
    assert outcome['outcome']['mode']=='SIMULATION'
    assert 'No external API' in outcome['outcome']['message']

def test_no_double_execution(client):
    a=create(client)['plan']['proposals'][0]
    assert approve(client,a['id']).status_code==200
    assert approve(client,a['id']).status_code==409

def test_done_operation_not_recreated_on_new_event(client):
    a=create(client)['plan']['proposals'][0]
    assert approve(client,a['id']).status_code==200
    state=create(client,'staff_absence')['plan']
    assert a['event_key'] not in {x['event_key'] for x in state['proposals']}

def test_resolve_requires_supervisor_and_no_automatic_reversal(client):
    r=create(client)
    action=r['plan']['proposals'][0]
    assert approve(client,action['id']).status_code==200
    event_id=r['event_id']
    assert client.post('/api/events/'+event_id+'/resolve').status_code==403
    good=client.post('/api/events/'+event_id+'/resolve',headers={'X-Supervisor-Token':TOKEN})
    assert good.status_code==200
    after=good.json()
    assert len(after['active_events'])==0
    old=[x for x in after['history'] if x['id']==action['id']][0]
    assert old['status']=='executed_demo'

def test_confirmation_without_twilio_signature_rejected(client):
    a=next(x for x in create(client)['plan']['proposals'] if x['kind']=='call')
    assert client.post('/twilio/confirm/'+a['id'],data={'Digits':'1'}).status_code==403

def test_text_requires_gemini_key(client):
    assert client.post('/api/events/interpret',json={'text':'CHILL-01 at 12 Celsius'}).status_code==503

def test_live_mode_fails_closed_if_adapter_missing(tmp_path):
    cfg=Config(db_path=str(tmp_path/'real.db'),supervisor_token=TOKEN,external=True,
               snow_url='',snow_user='',snow_password='')
    with TestClient(make_app(cfg)) as c:
        a=next(x for x in create(c)['plan']['proposals'] if x['kind']=='ticket')
        r=approve(c,a['id']);assert r.status_code==502
        target=next(x for x in c.get('/api/state').json()['proposals'] if x['id']==a['id'])
        assert target['status']=='failed'

def test_reported_temperature_not_declared_food_safe(client):
    s=create(client,temperature_c=12)['plan']
    assert 'unverified' in s['risk_summary']
    assert not any(a['kind'] in ('release_stock','destroy_stock','dispatch') for a in s['proposals'])

