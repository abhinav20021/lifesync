"""Explicit, individually approved adapters; demo never sends external requests."""
import json
import re
from urllib.parse import urlparse
import httpx
from .config import Config

E164=re.compile(r'^\+[1-9]\d{7,14}$')

class IntegrationError(ValueError):pass


def _check_real(cfg:Config):
    if not cfg.external:return False
    if not cfg.supervisor_ready:
        raise IntegrationError('External execution requires SUPERVISOR_TOKEN >=16 characters')
    return True


def execute(action, cfg: Config):
    """Returns (status, outcome). Never substitutes a simulated result after a live failure."""
    kind=action['kind'];p=action['payload']
    if not _check_real(cfg):
        # A rendered simulation, not a claim that ServiceNow/Chat/calling succeeded.
        return 'executed_demo',{'mode':'SIMULATION','operation':kind,
                                'message':'No external API or telephone call was made.'}
    if kind=='ticket':
        if not (cfg.snow_url.startswith('https://') and cfg.snow_user and cfg.snow_password):
            raise IntegrationError('ServiceNow instance URL and credentials missing')
        message=f"Voice-reported store event {p.get('source_event')}; {action['reason']}. No automatic closure."
        result=httpx.post(cfg.snow_url+'/api/now/table/incident',auth=(cfg.snow_user,cfg.snow_password),
                     json={'short_description':action['title'],'description':message,
                           'impact':'2','urgency':'2'},timeout=15)
        result.raise_for_status()
        obj=result.json().get('result',{})
        return 'executed_real',{'mode':'LIVE','servicenow_sys_id':obj.get('sys_id'),'number':obj.get('number')}
    if kind=='chat':
        parsed=urlparse(cfg.chat_url)
        if parsed.scheme!='https' or parsed.hostname!='chat.googleapis.com' or not parsed.path.startswith('/v1/spaces/'):
            raise IntegrationError('Configure valid Google Chat incoming webhook URL')
        result=httpx.post(cfg.chat_url,json={'text':str(p['text'])},timeout=15)
        result.raise_for_status()
        return 'executed_real',{'mode':'LIVE','message_id':result.json().get('name'),'message':'Posted to configured Chat space'}
    if kind=='call':
        if not (cfg.twilio_sid and cfg.twilio_auth and cfg.twilio_from and cfg.technician_phone):
            raise IntegrationError('Twilio credentials, caller and technician number missing')
        if not (E164.fullmatch(cfg.technician_phone) and cfg.technician_phone in cfg.call_allowlist):
            raise IntegrationError('Recipient must be valid E.164 and allowlisted')
        if not (cfg.public_base.startswith('https://') and cfg.public_base.count('/')>=2):
            raise IntegrationError('Public HTTPS callback URL required for verified technician acknowledgement')
        from twilio.rest import Client
        client=Client(cfg.twilio_sid,cfg.twilio_auth)
        call=client.calls.create(to=cfg.technician_phone,from_=cfg.twilio_from,
                     url=f"{cfg.public_base}/twilio/voice/{action['id']}",method='POST',timeout=25)
        return 'awaiting_confirmation',{'mode':'LIVE','call_sid':call.sid,
             'message':'Call placed; assignment NOT acknowledged until validated callback'}
    # Local operational proposals deliberately require physical review and never alter inventory/orders.
    if kind in {'inventory_hold','order_review','order_exception','staffing_review','coverage_review', 'stock_review','replenishment_review', 'cross_event_review','continuity_review','cycle_count','dispatch_review','route_review','workload_review','quality_review','safety_review','power_review'}:
        return 'executed_demo',{'mode':'WORKFLOW_ONLY','operation':kind,
          'message':'Internal review queued; no changes to real inventory, orders, shifts or equipment.'}
    raise IntegrationError('Unknown tool kind')


def twiml_call(action, cfg:Config):
    from twilio.twiml.voice_response import VoiceResponse,Gather
    r=VoiceResponse()
    g=Gather(num_digits=1,timeout=9,action=f'{cfg.public_base}/twilio/confirm/{action["id"]}',method='POST')
    g.say('LifeSync Ops automated maintenance coordination. A refrigeration issue was reported at Kondapur store. '
          'Are you available for a technician dispatch discussion? Press 1 to acknowledge, or 2 if unavailable. '
          'No dispatch is assigned by this call.')
    r.append(g);r.say('No confirmed reply. We will request supervisor follow-up.');r.hangup()
    return str(r)


def validate_twilio(cfg:Config,full_url,form,signature):
    if not (cfg.twilio_auth and signature and cfg.public_base.startswith("https://")):
        return False
    from twilio.request_validator import RequestValidator
    return bool(RequestValidator(cfg.twilio_auth).validate(full_url,form,signature))
