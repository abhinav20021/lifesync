"""Regression: actions change persisted sandbox state, not simply return a success string."""
import pytest
from fastapi.testclient import TestClient
from lifesync_ops.config import Config
from lifesync_ops.main import make_app

TOKEN='test-supervisor-token-very-long'

@pytest.fixture
def client(tmp_path):
    cfg=Config(db_path=str(tmp_path/'operations.db'),supervisor_token=TOKEN,external=False)
    with TestClient(make_app(cfg)) as c:yield c

def event(c,kind,**data):
    r=c.post('/api/events',json={'kind':kind,'source':'demo',**data})
    assert r.status_code==200,r.text
    return r.json()['plan']

def approve_kind(c,kind):
    actions=c.get('/api/state').json()['proposals'];a=next(a for a in actions if a['kind']==kind and a['status']=='proposed')
    r=c.post('/api/actions/'+a['id']+'/approve',json={},headers={'X-Supervisor-Token':TOKEN})
    assert r.status_code==200,r.text
    return r.json()['action']

def ops(c):return c.get('/api/state').json()['operations']

def test_cold_chain_real_sandbox_hold_and_order_review(client):
    event(client,'cold_chain',equipment_id='CHILL-01',temperature_c=12)
    assert ops(client)['metrics']['held_units']==0
    a=approve_kind(client,'inventory_hold')
    assert a['outcome']['sandbox_state_changed'] is True
    assert ops(client)['metrics']['held_units']==200
    assert ops(client)['assets']['CHILL-01']['inspection']=='requested'
    approve_kind(client,'order_review')
    assert ops(client)['metrics']['orders_need_review']>0
    assert all(o['status'] in {'queued','picking','packed'} for o in ops(client)['orders'])

def test_shift_gap_changes_capacity_only_after_approval(client):
    event(client,'staff_absence',role='picker')
    assert ops(client)['metrics']['pickers_available']==3
    approve_kind(client,'staffing_review')
    assert ops(client)['metrics']['pickers_available']==2
    assert ops(client)['staff']['coverage']=='review_required'

def test_delayed_supplier_report_updates_eta_without_fake_confirmation(client):
    event(client,'supplier_delay',supplier_id='DAIRY-07',delay_minutes=180)
    approve_kind(client,'stock_review')
    inbound=ops(client)['inbound']['DAIRY-07']
    assert inbound['eta_delay_minutes']==180
    assert 'pending' in inbound['eta_status']

def test_demand_spike_creates_real_capacity_review_task(client):
    event(client,'demand_spike',affected_orders=65)
    approve_kind(client,'workload_review')
    assert any(t['category']=='workforce' for t in ops(client)['tasks'])

def test_stock_mismatch_never_mutates_unverified_book_stock(client):
    event(client,'stock_mismatch',sku='MILK-1L')
    initial=ops(client)['inventory']['MILK-1L']['on_hand']
    approve_kind(client,'cycle_count')
    assert ops(client)['inventory']['MILK-1L']['on_hand']==initial
    assert any(t['category']=='inventory' for t in ops(client)['tasks'])
    approve_kind(client,'order_review')
    assert any(x['sku']=='MILK-1L' and x['attention'] for x in ops(client)['orders'])

def test_courier_route_delay_does_not_auto_reassign_driver(client):
    event(client,'courier_delay',route_id='ROUTE-02',delay_minutes=45)
    approve_kind(client,'dispatch_review')
    assert ops(client)['deliveries']['reported_delays_minutes']==45
    assert any(t['category']=='dispatch' for t in ops(client)['tasks'])

def test_power_and_cold_chain_create_cross_event_continuity_case(client):
    event(client,'power_outage')
    event(client,'cold_chain',equipment_id='CHILL-01',temperature_c=12)
    keys={a['event_key'] for a in client.get('/api/state').json()['proposals']}
    assert 'combined:power+cold' in keys
    approve_kind(client,'continuity_review')
    assert any(t['category']=='incident_command' for t in ops(client)['tasks'])

def test_quality_complaint_only_flags_orders_and_creates_review(client):
    event(client,'customer_complaint',sku='CURD-500')
    approve_kind(client,'quality_review')
    assert any(t['category']=='orders' for t in ops(client)['tasks'])
    assert ops(client)['metrics']['orders_need_review']>0

def test_hazard_requires_verified_zone_and_human_inspection(client):
    bad=client.post('/api/events',json={'kind':'safety_hazard','zone':'UNKNOWN'})
    assert bad.status_code==422
    event(client,'safety_hazard',zone='LOADING-BAY')
    approve_kind(client,'safety_review')
    assert any(t['category']=='safety' for t in ops(client)['tasks'])

def test_inbox_internal_only_no_fake_delivery(client):
    event(client,'supplier_delay',supplier_id='DAIRY-07',delay_minutes=180)
    a=approve_kind(client,'chat')
    assert 'No external API' in a['outcome']['message']
    assert ops(client)['notifications'][0]['delivery']=='local_only'

def test_version_conflict_prevents_outdated_effect(client):
    s=event(client,'cold_chain',equipment_id='CHILL-01')
    stale=next(a for a in s['proposals'] if a['kind']=='inventory_hold')
    event(client,'staff_absence',role='picker')
    r=client.post('/api/actions/'+stale['id']+'/approve',json={},headers={'X-Supervisor-Token':TOKEN})
    assert r.status_code==409
    assert ops(client)['metrics']['held_units']==0

def test_demo_reset_requires_supervisor_and_clears_sandbox(client):
    event(client,'cold_chain',equipment_id='CHILL-01')
    approve_kind(client,'inventory_hold')
    assert client.post('/api/demo/reset').status_code==403
    r=client.post('/api/demo/reset',headers={'X-Supervisor-Token':TOKEN},json={})
    assert r.status_code==200
    state=r.json()['state'];assert state['version']==0
    assert state['active_events']==[]
    assert state['operations']['metrics']['held_units']==0
    assert state['operations']['metrics']['open_tasks']==0

def test_effects_persist_across_app_recreation(tmp_path):
    path=str(tmp_path/'db.sqlite');config=Config(db_path=path,supervisor_token=TOKEN,external=False)
    with TestClient(make_app(config)) as c:
        event(c,'cold_chain',equipment_id='CHILL-01')
        approve_kind(c,'inventory_hold')
        rev=ops(c)['revision']
    with TestClient(make_app(config)) as c:
        assert ops(c)['metrics']['held_units']==200
        assert ops(c)['revision']==rev
