"""Synthetic counterfactual, NOT a measured human baseline or production ROI."""
import json
import sys
import tempfile
import time
from pathlib import Path
from fastapi.testclient import TestClient
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from lifesync_ops.config import Config
from lifesync_ops.main import make_app

INPUTS=[{'kind':'cold_chain','equipment_id':'CHILL-01','temperature_c':12},
        {'kind':'staff_absence','role':'picker'},
        {'kind':'supplier_delay','supplier_id':'DAIRY-07','delay_minutes':180}]

def evaluate():
    with tempfile.TemporaryDirectory() as folder:
        cfg=Config(db_path=str(Path(folder)/'pilot.db'),gemini_key='',external=False,supervisor_token='synthetic-test-supervisor-key')
        durations=[];first_effect=[]
        with TestClient(make_app(cfg)) as client:
            for event in INPUTS:
                start=time.perf_counter()
                r=client.post('/api/agents/intake',json=event)
                if r.status_code!=200:raise RuntimeError(r.text)
                data=r.json();durations.append(round((time.perf_counter()-start)*1000,2))
                first_effect.append(len(data['auto_executed']))
            state=client.get('/api/state').json()
        return {
            'label':'SYNTHETIC TEST STORE, LOCAL MEASURED PROGRAM LATENCY + HYPOTHETICAL MANUAL MODEL',
            'events':len(INPUTS),'auto_actions':sum(first_effect),
            'pipeline_ms_by_event':durations,'observed_total_pipeline_ms':round(sum(durations),2),
            'synthetic_held_units':state['operations']['metrics']['held_units'],
            'synthetic_orders_flagged':state['operations']['metrics']['orders_need_review'],
            'manual_baseline_assumption_seconds_per_event':90,
            'manual_baseline_model_total_seconds':90*len(INPUTS),
            'caution':'Manual baseline is an assumption only, not measured human time or business ROI. Gemini OFF; rules used.'
        }

if __name__=='__main__':print(json.dumps(evaluate(),indent=2))
