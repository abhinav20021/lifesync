"""Deterministic synthetic telemetry forecast. Never claims product safety or regulatory clearance."""
import json
import hmac
import hashlib
import math
from pydantic import BaseModel, Field
from typing import Literal

class TelemetryInput(BaseModel):
    asset:Literal['CHILL-01','CHILL-02']='CHILL-01'
    observed_temperature_c:float=Field(default=5.5,ge=-25,le=60)
    change_per_minute_c:float=Field(default=.1,ge=-2,le=2)
    monitoring_alert_threshold_c:float=Field(default=8.0,ge=0,le=20)
    horizon_minutes:int=Field(default=60,ge=1,le=240)

def forecast(data:TelemetryInput):
    # These are operator-configurable illustrative MONITORING alerts, not food safety limits.
    d=data.model_dump()
    drift=d['change_per_minute_c'];current=d['observed_temperature_c'];threshold=d['monitoring_alert_threshold_c']
    minutes=(threshold-current)/drift if drift>0 and current<threshold else (0 if current>=threshold else None)
    estimated=round(minutes,1) if minutes is not None and minutes<=d['horizon_minutes'] else None
    return {'asset':d['asset'],'observation_c':current,'slope_c_per_minute':drift,'monitoring_alert_c':threshold,
            'minutes_to_monitoring_alert':estimated,'early_warning':estimated is not None and estimated>0,
            'trigger':estimated is not None,
            'label':'SYNTHETIC PREDICTED TIME TO MONITORING ALERT; NOT TIME UNTIL FOOD UNSAFE',
            'samples':[{'minute':i,'temperature_c':round(current+drift*i,2)} for i in range(0,d['horizon_minutes']+1,10)]}

def valid_webhook(payload:bytes,signature:str,secret:str):
    if len(secret)<24 or not signature.startswith('sha256='):return False
    expected='sha256='+hmac.new(secret.encode(),payload,hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected,signature)
