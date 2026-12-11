"""Five cross-team StorePulse workflows must produce persisted operational effects.

These tests exercise the same FastAPI routes used by the UI and Gemini tool intake.
"""
from fastapi.testclient import TestClient
from lifesync_ops.config import Config
from lifesync_ops.main import make_app
import pytest

TOKEN='a-supervisor-token-long-enough-for-tests'

@pytest.fixture
def client(tmp_path):
    with TestClient(make_app(Config(db_path=str(tmp_path/'five.db'),
                                  supervisor_token=TOKEN,external=False))) as c:
        yield c

def report(client,kind,**fields):
    response=client.post('/api/agents/intake',json={'kind':kind,'source':'api',**fields})
    assert response.status_code==200,response.text
    return response.json()

def snapshot(client):
    return client.get('/api/state').json()

def select_approval(client,kind):
    proposal=next(a for a in snapshot(client)['proposals'] if a['kind']==kind and a['status']=='proposed')
    assert client.post('/api/actions/'+proposal['id']+'/approve',json={}).status_code==403
    response=client.post('/api/actions/'+proposal['id']+'/approve',json={},
                         headers={'X-Supervisor-Token':TOKEN})
    assert response.status_code==200,response.text
    return response.json()

def test_receiving_shortage_changes_related_record_sets(client):
    r=report(client,'receiving_shortage',supplier_id='DAIRY-07',
             sku='MILK-1L',expected_quantity=100,received_quantity=70)
    o=snapshot(client)['operations']
    assert o['receiving'][-1]['shortfall']==30
    assert o['inventory']['MILK-1L']['on_hand']==140
    assert any(t['category']=='receiving' for t in o['tasks'])
    assert any(t['category']=='replenishment' for t in o['tasks'])
    assert any(x['sku']=='MILK-1L' and x['attention'] for x in o['orders'])
    assert any(n.get('delivery')=='internal_draft_only' for n in o['notifications'])
    assert len(r['auto_executed'])==4
    select_approval(client,'receipt_supervisor_ack')
    assert snapshot(client)['operations']['receiving'][-1]['status']=='supervisor_acknowledged_pending_verification'

def test_empty_pick_face_triggers_replenishment_and_order_exception(client):
    before=snapshot(client)['operations']
    report(client,'pick_face_empty',sku='MILK-1L')
    o=snapshot(client)['operations']
    assert before['pick_faces']['MILK-1L']['face_units']==14
    assert o['pick_faces']['MILK-1L']['face_units']==0
    assert o['pick_faces']['MILK-1L']['status']=='reported_empty'
    assert o['pick_faces']['MILK-1L']['reserve_units']==32
    assert o['inventory']['MILK-1L']['on_hand']==140
    assert any(t['category']=='replenishment' and t['target']=='MILK-1L' for t in o['tasks'])
    assert any(t['category']=='orders' and t['target']=='MILK-1L' for t in o['tasks'])
    assert any(x['sku']=='MILK-1L' and x['attention'] for x in o['orders'])
    assert any(n['channel']=='internal_replenishment' for n in o['notifications'])
    assert not any(x['status']=='proposed' and x['kind']=='stock_transfer' for x in snapshot(client)['proposals'])

def test_expiry_hold_is_batch_scoped_and_supervisor_gated(client):
    before=snapshot(client)['operations']
    report(client,'near_expiry_batch',sku='MILK-1L',batch_id='BATCH-MILK-DEC',days_until_expiry=2)
    o=snapshot(client)['operations']
    assert o['quality_batches']['BATCH-MILK-DEC']['status']=='inspection_hold'
    assert o['inventory']['MILK-1L']['held']==18
    assert o['quality_batches']['BATCH-MILK-DEC']['held_qty']==18
    assert o['inventory']['CURD-500']['held']==before['inventory']['CURD-500']['held']
    assert any(t['category']=='quality' for t in o['tasks'])
    assert any(t['category']=='inventory' for t in o['tasks'])
    assert any(x['sku']=='MILK-1L' and x['attention'] for x in o['orders'])
    select_approval(client,'expiry_supervisor_ack')
    b=snapshot(client)['operations']['quality_batches']['BATCH-MILK-DEC']
    assert b['status']=='inspection_hold'
    assert b['supervisor_review']=='acknowledged_inspection_pending'

def test_packed_order_waiting_rider_updates_dispatch_and_order(client):
    first=snapshot(client)['operations']
    assert next(x for x in first['orders'] if x['id']=='ORD-0029')['status']=='packed'
    r=report(client,'rider_handoff_delay',order_id='ORD-0029',wait_minutes=24)
    o=snapshot(client)['operations']
    order=next(x for x in o['orders'] if x['id']=='ORD-0029')
    assert order['status']=='packed' and order['wait_minutes']==24
    assert order['attention'] is True and not order['rider_assigned']
    assert o['handoff_exceptions'][-1]['wait_minutes']==24
    assert any(t['category']=='dispatch' for t in o['tasks'])
    assert any(n['channel']=='dispatch_internal' for n in o['notifications'])
    assert len(r['auto_executed'])==4
    select_approval(client,'rider_supervisor_ack')
    assert snapshot(client)['operations']['handoff_exceptions'][-1]['status']=='supervisor_acknowledged_dispatch_pending'
    assert not next(x for x in snapshot(client)['operations']['orders'] if x['id']=='ORD-0029')['rider_assigned']

def test_shift_shortage_and_surge_updates_actual_workforce_and_queue(client):
    initial=snapshot(client)['operations']
    r=report(client,'peak_staff_gap',role='picker',affected_orders=65)
    o=snapshot(client)['operations']
    assert o['metrics']['pickers_available']==2, (r['auto_executed'],[(a['kind'],a['status'],a.get('outcome')) for a in r['state']['proposals']])
    assert o['capacity_pressure'][-1]['reported_extra_orders']==65
    assert o['capacity_pressure'][-1]['pickers_available']==2
    assert o['capacity_pressure'][-1]['existing_open_orders']>0
    assert len(o['orders'])==len(initial['orders'])
    assert any(t['category']=='staffing' for t in o['tasks'])
    assert any(t['category']=='workforce' for t in o['tasks'])
    assert any(x['attention'] and x['status'] in ('queued','picking') for x in o['orders'])
    assert next(a for a in r['state']['proposals'] if a['kind']=='picking_priority_override')['status']=='proposed'
    select_approval(client,'picking_priority_override')
    assert any(x.get('priority')=='expedite' for x in snapshot(client)['operations']['orders'])

def test_all_five_events_have_real_coordination_trace_and_database_effects(client):
    scenarios=[
        ('receiving_shortage',dict(supplier_id='DAIRY-07',sku='MILK-1L',expected_quantity=100,received_quantity=70)),
        ('pick_face_empty',dict(sku='BREAD-400')),
        ('near_expiry_batch',dict(sku='CURD-500',batch_id='BATCH-CURD-DEC',days_until_expiry=1)),
        ('rider_handoff_delay',dict(order_id='ORD-0030',wait_minutes=18)),
        ('peak_staff_gap',dict(role='picker',affected_orders=40)),
    ]
    for kind,payload in scenarios:
        r=report(client,kind,**payload)
        evts=client.get('/api/agents/trace',params={'run_id':r['run_id'],'limit':250}).json()['events']
        events=[x for x in evts if x['agent']=='Coordination']
        assert any(x['phase']=='overview' for x in events),kind
        applied=[x for x in events if x['phase']=='applied']
        assert applied,kind
        assert any(x['phase']=='finished' for x in events),kind
        for x in applied:
            effect=r['state']['operations']['recent_effects']
            assert any(y['action_id']==x['payload']['action_id'] for y in effect),kind
        assert any(x['phase']=='approval_required' for x in events) if kind!='pick_face_empty' else True

def test_shared_context_links_five_scenarios_without_erasing_records(client):
    report(client,'receiving_shortage',supplier_id='DAIRY-07',sku='MILK-1L',
           expected_quantity=100,received_quantity=70)
    report(client,'pick_face_empty',sku='MILK-1L')
    report(client,'near_expiry_batch',sku='MILK-1L',batch_id='BATCH-MILK-DEC',days_until_expiry=2)
    report(client,'rider_handoff_delay',order_id='ORD-0029',wait_minutes=25)
    result=report(client,'peak_staff_gap',role='picker',affected_orders=65)
    s=result['state'];o=s['operations']
    assert len(s['active_events'])==5
    assert o['receiving'][-1]['shortfall']==30
    assert o['pick_faces']['MILK-1L']['status']=='reported_empty'
    assert o['quality_batches']['BATCH-MILK-DEC']['status']=='inspection_hold'
    assert o['handoff_exceptions'][-1]['order_id']=='ORD-0029'
    assert o['metrics']['pickers_available']==2
    assert 'combined:receiving+peak' in result['diff']['added']
    assert 'combined:handoff+peak' in result['diff']['added']
    assert all(not (a['status']=='proposed' and a['version']<s['version']) for a in s['history'])

@pytest.mark.parametrize('payload',[
    dict(kind='pick_face_empty',sku='NOT-LISTED'),
    dict(kind='near_expiry_batch',sku='MILK-1L',batch_id='BATCH-CURD-DEC',days_until_expiry=2),
    dict(kind='near_expiry_batch',sku='MILK-1L',batch_id='BATCH-MILK-DEC',days_until_expiry=9),
    dict(kind='rider_handoff_delay',order_id='ORD-0999',wait_minutes=20),
    dict(kind='peak_staff_gap',role='cashier',affected_orders=60),
    dict(kind='peak_staff_gap',role='picker',affected_orders=0),
])
def test_invalid_facts_rejected_without_state_writes(client,payload):
    before=snapshot(client)['version']
    r=client.post('/api/agents/intake',json=payload)
    assert r.status_code==422
    assert snapshot(client)['version']==before


def test_voice_tools_cover_five_locked_workflows():
    from lifesync_ops.voice import tools
    kind=tools()[0]['function_declarations'][0]['parameters']['properties']['kind']['enum']
    for name in ('receiving_shortage','pick_face_empty','near_expiry_batch',
                 'rider_handoff_delay','peak_staff_gap'):
        assert name in kind
    properties=tools()[0]['function_declarations'][0]['parameters']['properties']
    assert {'sku','expected_quantity','received_quantity','batch_id','days_until_expiry',
            'order_id','wait_minutes','affected_orders','role'}.issubset(properties)


def test_priority_order_is_operational_not_random_database_id(client):
    surge=report(client,'peak_staff_gap',role='picker',affected_orders=40)
    evt=client.get('/api/agents/trace',params={'run_id':surge['run_id'],'limit':250}).json()['events']
    applied=[x for x in evt if x['agent']=='Coordination' and x['phase']=='applied']
    kinds={a['id']:a['kind'] for a in surge['state']['history']}
    actual=[kinds[x['payload']['action_id']] for x in applied]
    assert actual.index('staffing_review')<actual.index('capacity_pressure_record')
    assert actual.index('capacity_pressure_record')<actual.index('capacity_order_review')
    assert surge['state']['operations']['capacity_pressure'][-1]['pickers_available']==2

def test_clickthrough_uses_current_affected_store_record(client):
    html=client.get('/').text
    js=client.get('/static/command-center.js').text
    assert 'data-coordination-kind=' in js
    for kind in ('pickfaces','batches','handoffs'):
        assert f'data-evidence="{kind}"' in html
    assert "kind.startsWith('pick_face')?'pickfaces'" in js
    assert "kind.startsWith('expiry')?'batches'" in js
    assert "kind.startsWith('rider_')?'handoffs'" in js
    assert 'const entries=coordinationShownEvents' in js
