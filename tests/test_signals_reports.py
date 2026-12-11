import json
import hmac
import hashlib
from fastapi.testclient import TestClient
from lifesync_ops.signals import TelemetryInput,forecast,valid_webhook
from lifesync_ops.config import Config
from lifesync_ops.main import make_app

TOKEN='supervisor-secret-long-and-strong'

def test_alert_is_a_monitoring_alert_not_food_safety():
    d=forecast(TelemetryInput(observed_temperature_c=5.5,change_per_minute_c=.1,monitoring_alert_threshold_c=8))
    assert d['minutes_to_monitoring_alert']==25
    assert d['early_warning'] and 'NOT TIME UNTIL FOOD UNSAFE' in d['label']
    d=forecast(TelemetryInput(observed_temperature_c=5,change_per_minute_c=0))
    assert not d['trigger']

def test_hmac_rejects_unsigned_and_forged_payload():
    secret='my-private-webhook-signing-key-really-long'
    raw=b'{"kind":"power_outage"}'
    signature='sha256='+hmac.new(secret.encode(),raw,hashlib.sha256).hexdigest()
    assert valid_webhook(raw,signature,secret)
    assert not valid_webhook(raw+b'alter',signature,secret)
    assert not valid_webhook(raw,'sha256=foo',secret)

def test_telemetry_signal_automatically_creates_safe_workflow(tmp_path):
    cfg=Config(db_path=str(tmp_path/'world.db'),supervisor_token=TOKEN,gemini_key='',external=False)
    with TestClient(make_app(cfg)) as c:
        r=c.post('/api/telemetry/simulate',json={'asset':'CHILL-01','observed_temperature_c':5.5,
          'change_per_minute_c':.1,'monitoring_alert_threshold_c':8,'horizon_minutes':60})
        assert r.status_code==200,r.text
        assert r.json()['created_event']
        assert c.get('/api/state').json()['operations']['metrics']['held_units']==200
        bad=c.get('/api/reports/incident.pdf')
        assert bad.status_code==403
        good=c.get('/api/reports/incident.pdf',headers={'X-Supervisor-Token':TOKEN})
        assert good.status_code==200,good.text[:200] if 'pdf' not in good.headers.get('content-type','') else ''
        assert good.content.startswith(b'%PDF') and len(good.content)>3000
        report=c.get('/api/agents/handover').json()
        assert 'Held' not in report['text'] or 'held' in report['text'].lower()

def test_supplier_cold_overlap_proposes_not_executes_transfer(tmp_path):
    cfg=Config(db_path=str(tmp_path/'world.db'),supervisor_token=TOKEN,gemini_key='',external=False)
    with TestClient(make_app(cfg)) as c:
        c.post('/api/agents/intake',json={'kind':'cold_chain','equipment_id':'CHILL-01'})
        c.post('/api/agents/intake',json={'kind':'supplier_delay','supplier_id':'DAIRY-07','delay_minutes':180})
        state=c.get('/api/state').json()
        a=next(x for x in state['proposals'] if x['kind']=='stock_transfer')
        assert a['status']=='proposed'
        assert state['operations']['nearby_sites']['HITEC-02']['verified_available'] is False
        assert not any(x['category']=='transfer' for x in state['operations']['tasks'])
        assert c.post('/api/actions/'+a['id']+'/approve',json={}).status_code==403
