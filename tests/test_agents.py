"""End-to-end and adversarial tests; all external integrations remain disabled."""
import asyncio
import time
import pytest
from fastapi.testclient import TestClient
from lifesync_ops.agents import AgentOrchestrator, AgentSpec, Finding, PolicyGuardian, SpecialistAgent, TraceBus
from lifesync_ops.config import Config
from lifesync_ops.engine import Engine
from lifesync_ops.main import make_app
from lifesync_ops.store import Store

TOKEN='strong-test-supervisor-token-value'

@pytest.fixture
def client(tmp_path):
    cfg=Config(db_path=str(tmp_path/'test.db'),supervisor_token=TOKEN,gemini_key='',external=False)
    with TestClient(make_app(cfg)) as c:yield c

def intake(client,kind='cold_chain',**kwargs):
    payload={'kind':kind,'source':'demo',**kwargs}
    if kind=='cold_chain':payload.setdefault('equipment_id','CHILL-01')
    if kind=='staff_absence':payload.setdefault('role','picker')
    if kind=='supplier_delay':payload.update({'supplier_id':'DAIRY-07','delay_minutes':180}|kwargs)
    r=client.post('/api/agents/intake',json=payload)
    assert r.status_code==200,r.text
    return r.json()

def test_auto_pipeline_produces_internal_changes_and_restricts_external(client):
    result=intake(client,temperature_c=12)
    assert result['auto_executed']
    s=client.get('/api/state').json()
    assert s['operations']['metrics']['held_units']==200
    assert s['operations']['metrics']['orders_need_review']>0
    assert s['operations']['work_orders']
    contact=next(x for x in s['proposals'] if x['kind']=='call')
    assert contact['status']=='proposed'
    assert not s['operations']['notifications'] or all(x['channel']=='sandbox_inbox' for x in s['operations']['notifications'])
    trace=client.get('/api/agents/trace').json()['events']
    agents={x['agent'] for x in trace if x['phase']=='finished'}
    assert 'Cold Chain & Inventory' in agents and 'Safety & Compliance' in agents
    assert any(x['phase']=='plan' and x['agent']=='Incident Commander' for x in trace)

def test_compound_disruption_diff_and_stale_approval(client):
    first=intake(client,temperature_c=12)
    contact=next(x for x in first['state']['proposals'] if x['kind']=='call')
    second=intake(client,'staff_absence')
    third=intake(client,'supplier_delay')
    assert 'combined:triple' in third['diff']['added']
    assert third['conflicts']
    assert 'COMPOUND DISRUPTION' in third['state']['risk_summary']
    stale=client.post('/api/actions/'+contact['id']+'/approve',json={},headers={'X-Supervisor-Token':TOKEN})
    assert stale.status_code==409

def test_internal_undo_reverts_events_and_effects(client):
    first=intake(client,temperature_c=12)
    assert client.get('/api/state').json()['operations']['metrics']['held_units']==200
    undone=client.post('/api/agents/'+first['run_id']+'/undo')
    assert undone.status_code==200,undone.text
    state=client.get('/api/state').json()
    assert not state['active_events']
    assert state['operations']['metrics']['held_units']==0
    assert state['operations']['work_orders']==[]
    assert client.post('/api/agents/'+first['run_id']+'/undo').status_code==409

def test_undo_refuses_to_overwrite_later_events(client):
    first=intake(client,temperature_c=12)
    intake(client,'supplier_delay')
    r=client.post('/api/agents/'+first['run_id']+'/undo')
    assert r.status_code==409
    assert client.get('/api/state').json()['operations']['metrics']['held_units']==200

def test_existing_plain_endpoint_remains_compatible(client):
    r=client.post('/api/events',json={'kind':'cold_chain','equipment_id':'CHILL-01'})
    assert r.status_code==200
    assert all(a['status']=='proposed' for a in r.json()['plan']['proposals'])

def test_policy_denies_adversarial_actions():
    guardian=PolicyGuardian()
    context={'assets':{'CHILL-01':{}},'inventory':{'MILK-1L':{}}}
    for kind in ['dispose_stock','cancel_order','refund','declare_safe','override_safety']:
        assert guardian.tier({'kind':kind})==3
    with pytest.raises(ValueError,match='Unknown SKU'):
        guardian.check({'kind':'inventory_hold','payload':{'sku':'FAKE-SKU'}},context)
    with pytest.raises(ValueError,match='Quantity'):
        guardian.check({'kind':'inventory_hold','payload':{'quantity':100000}},context)
    with pytest.raises(ValueError,match='Unsupported'):
        guardian.check({'kind':'invented_tool','payload':{}},context)
    assert guardian.tier({'kind':'call'})==2

@pytest.mark.asyncio
async def test_six_agents_run_concurrently_with_mock_and_timeout(tmp_path):
    store=Store(str(tmp_path/'parallel.db'))
    engine=Engine(store)
    bus=TraceBus(store)
    concurrency={'active':0,'peak':0}
    async def mocked(spec,context,events):
        concurrency['active']+=1
        concurrency['peak']=max(concurrency['peak'],concurrency['active'])
        try:await asyncio.sleep(.03)
        finally:concurrency['active']-=1
        return Finding(agent=spec.name,summary='Mock read-only analysis',source='rules')
    agents=[SpecialistAgent(spec,mock=mocked) for spec in __import__('lifesync_ops.agents',fromlist=['AGENT_SPECS']).AGENT_SPECS]
    r=await asyncio.gather(*(a.run(engine.world.snapshot(),[],bus,'run_test') for a in agents))
    assert len(r)==6 and concurrency['peak']>=5
    async def hangs(spec,ctx,events):await asyncio.sleep(.05)
    a=SpecialistAgent(AgentSpec('Workforce','fallback',frozenset({'staff'}),timeout=.002),mock=hangs)
    finding=await a.run(engine.world.snapshot(),[],bus,'run_fallback')
    assert finding.source=='rules_fallback'
    assert any(x['phase']=='fallback' for x in bus.history(run_id='run_fallback'))


def test_policy_never_allows_external_calls_without_supervisor(client):
    result=intake(client)
    action=next(a for a in result['state']['proposals'] if a['kind']=='call')
    assert not any(e['action_id']==action['id'] for e in result['state']['operations']['recent_effects'])
    assert client.post('/api/actions/'+action['id']+'/approve',json={}).status_code==403
    assert client.post('/api/actions/'+action['id']+'/approve',json={},headers={'X-Supervisor-Token':TOKEN}).status_code==200
    assert client.get('/api/state').json()['operations']['tasks'][-1]['category']=='contact'


def test_demand_surge_has_a_real_supervisor_decision_and_verified_demo_store_effect(client):
    result=intake(client,'demand_spike',affected_orders=65)
    state=result['state']
    priority=[x for x in state['proposals'] if x['kind']=='picking_priority_override']
    assert len(priority)==1
    action=priority[0]
    assert action['status']=='proposed'
    assert PolicyGuardian().tier(action)==2
    assert all(x.get('priority')!='expedite' for x in state['operations']['orders'])
    assert client.post('/api/actions/'+action['id']+'/approve',json={}).status_code==403
    approved=client.post('/api/actions/'+action['id']+'/approve',
        json={'reason':'Shift lead authorises near-due picks in demo store'},
        headers={'X-Supervisor-Token':TOKEN})
    assert approved.status_code==200,approved.text
    assert approved.json()['action']['status']=='executed_demo'
    latest=client.get('/api/state').json()
    assert not any(x['kind']=='picking_priority_override' and x['status']=='proposed' for x in latest['proposals'])
    expedited=[x for x in latest['operations']['orders'] if x.get('priority')=='expedite']
    assert 1<=len(expedited)<=5
    assert all(x['status']=='queued' for x in expedited)
    assert client.post('/api/actions/'+action['id']+'/approve',
        json={},headers={'X-Supervisor-Token':TOKEN}).status_code==409


def test_policy_rejects_hallucinated_picking_priority_limit():
    guardian=PolicyGuardian()
    ctx={'assets':{},'inventory':{}}
    for qty in (0,6,9999,'5'):
        with pytest.raises(ValueError,match='Picking priority'):
            guardian.check({'kind':'picking_priority_override','payload':{'max_orders':qty}},ctx)



@pytest.mark.parametrize('error,expected',[
    (TimeoutError(), 'timeout'),
    (type('QuotaError', (Exception,), {'code':429})(), 'quota_or_rate_limit'),
    (type('AuthError', (Exception,), {'code':401})(), 'authentication_or_access'),
    (type('AccessError', (Exception,), {'code':403})(), 'authentication_or_access'),
    (type('ModelError', (Exception,), {'status_code':404})(), 'model_unavailable'),
    (type('TemporaryError', (Exception,), {'code':503})(), 'provider_unavailable'),
    (ValueError('invalid structured response'), 'invalid_model_response'),
    (RuntimeError('internal SDK failure'), 'provider_error'),
])
def test_gemini_error_classifier_never_exposes_raw_provider_body(error,expected):
    from lifesync_ops.agents import classify_gemini_failure
    assert classify_gemini_failure(error)==expected


@pytest.mark.asyncio
async def test_gemini_failure_reason_is_recorded_in_trace_without_key(tmp_path):
    from lifesync_ops.agents import SpecialistAgent, AgentSpec, TraceBus
    from lifesync_ops.store import Store
    from lifesync_ops.operations import initial_state

    class QuotaLimit(Exception):
        code=429
    async def provider(spec,context,events):
        raise QuotaLimit('Sensitive operational content or API key should not be logged')
    store=Store(str(tmp_path/'trace-classification.db'))
    bus=TraceBus(store)
    agent=SpecialistAgent(AgentSpec('Workforce','inspect staffing',frozenset({'staff'})),mock=provider)
    finding=await agent.run(initial_state(),[],bus,'run_safe_failure')
    assert finding.source=='rules_fallback'
    event=next(x for x in bus.history(run_id='run_safe_failure') if x['phase']=='fallback')
    assert event['payload']['reason']=='quota_or_rate_limit'
    assert 'Sensitive operational content' not in str(event)



def test_sdk_http_error_text_is_classified_without_exposing_message():
    from lifesync_ops.agents import classify_gemini_failure
    exc=RuntimeError('429 RESOURCE_EXHAUSTED: user prompt and credential must be private')
    assert classify_gemini_failure(exc)=='quota_or_rate_limit'
    exc=RuntimeError('404 NOT_FOUND: requested model is unavailable')
    assert classify_gemini_failure(exc)=='model_unavailable'
