"""FastAPI local MVP. Real integrations disabled unless explicitly configured."""
import hmac
import json
import logging
import hashlib
import base64
import binascii
import time
from collections import defaultdict,deque
from fastapi.responses import JSONResponse, RedirectResponse
from pathlib import Path
from fastapi import FastAPI,HTTPException,WebSocket,Header,Request
from fastapi.responses import HTMLResponse,Response,StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel,Field
from .config import Config,config as default_config
from .engine import CONTEXT,STORE_ID,Engine,EventInput,EVENT_LABELS
from .store import Store
from .integrations import execute,IntegrationError,twiml_call,validate_twilio
from .voice import live_socket
from .agents import AgentOrchestrator,TraceBus
from .signals import TelemetryInput,forecast,valid_webhook
from .reports import make_incident_pdf

log=logging.getLogger(__name__)
STATIC_DIR=Path(__file__).resolve().parent.parent/'static'

class TextIn(BaseModel):
    text:str=Field(min_length=5,max_length=1800)

class ImageReport(BaseModel):
    image_base64:str=Field(min_length=100,max_length=1400000)
    mime_type:str='image/jpeg'

class Approval(BaseModel):
    reason:str=Field(default='Approved by on-duty supervisor',max_length=240)


def make_app(cfg:Config|None=None):
    cfg=cfg or default_config
    if cfg.public_guest_demo and (not cfg.public_deployment or cfg.external or len(cfg.session_secret)<32):
        raise RuntimeError('PUBLIC_GUEST_DEMO requires PUBLIC_DEPLOYMENT, a strong session secret, and external actions disabled')
    if cfg.public_deployment and not cfg.public_guest_demo and not cfg.staging_ready:
        raise RuntimeError('PUBLIC_DEPLOYMENT requires APP_ACCESS_PASSWORD (16+ chars) and APP_SESSION_SECRET (32+ chars); APP_ACCESS_PASSWORD must differ from SUPERVISOR_TOKEN')
    store=Store(cfg.db_path)
    engine=Engine(store)
    app=FastAPI(title='StorePulse Ops - Frontline Coordination MVP',version='0.1.0')
    trace_bus=TraceBus(store)
    orchestrator=AgentOrchestrator(engine,trace_bus,cfg)
    event_lock=__import__("asyncio").Lock()
    request_windows=defaultdict(deque)
    guest_http=deque()
    guest_voice=deque()
    active_guest_voice=0

    def guest_budget(window, limit, seconds=600):
        t=time.monotonic()
        while window and window[0]<t-seconds:window.popleft()
        if len(window)>=limit:return False
        window.append(t)
        return True
    app.state.db=store;app.state.engine=engine;app.state.cfg=cfg
    app.state.trace_bus=trace_bus;app.state.orchestrator=orchestrator

    SESSION_COOKIE = 'lifesync_ops_session'

    def signed_session_valid(raw: str | None) -> bool:
        if not cfg.public_deployment:
            return True
        if not raw:
            return False
        try:
            expires_raw, signature = raw.split('.', 1)
            expires = int(expires_raw)
            if expires < int(time.time()) or expires > int(time.time()) + 24 * 3600:
                return False
            expected = hmac.new(cfg.session_secret.encode(), expires_raw.encode(), hashlib.sha256).hexdigest()
            return hmac.compare_digest(signature, expected)
        except (ValueError, TypeError):
            return False

    def new_session() -> str:
        expires_raw = str(int(time.time()) + 12 * 3600)
        signature = hmac.new(cfg.session_secret.encode(), expires_raw.encode(), hashlib.sha256).hexdigest()
        return expires_raw + '.' + signature

    @app.middleware('http')
    async def protect_demo(request: Request, call_next):
        p=request.url.path
        # Guest mode is deliberately single-instance, bounded and sample-data only.
        if cfg.public_guest_demo and request.method=='POST':
            if p=='/api/events/webhook' or p.startswith('/twilio/'):
                return JSONResponse({'detail':'External integrations are disabled in the public demo.'},status_code=403)
            if p in ('/api/events/interpret','/api/agents/intake','/api/vision/intake','/api/telemetry/simulate','/api/events'):
                if not signed_session_valid(request.cookies.get(SESSION_COOKIE)):
                    return JSONResponse({'detail':'Open the demo homepage first.'},status_code=401)
                if not guest_budget(guest_http,24):
                    return JSONResponse({'detail':'Shared demo capacity reached. Please retry later.'},status_code=429)
        # Per-process staging limiter; for production use a shared edge rate limiter.
        if request.method=='POST' and p in ('/login','/api/agents/intake','/api/vision/intake',
                                            '/api/telemetry/simulate','/api/events/webhook'):
            key=(request.client.host if request.client else 'unknown',p)
            recent=request_windows[key];now_time=time.monotonic()
            while recent and recent[0]<now_time-60:recent.popleft()
            if len(recent)>=60:
                return JSONResponse({'detail':'Rate limit exceeded'},status_code=429)
            recent.append(now_time)
        if cfg.public_deployment and p not in ('/healthz','/readyz','/login','/static/login.css') and not p.startswith('/twilio/') and p!='/api/events/webhook':
            if not signed_session_valid(request.cookies.get(SESSION_COOKIE)):
                if p=='/' and request.method=='GET':
                    if cfg.public_guest_demo:
                        response=await call_next(request)
                        response.set_cookie(SESSION_COOKIE,new_session(),max_age=12*3600,httponly=True,secure=True,samesite='strict')
                        response.headers['Cache-Control']='no-store'
                    else:response=RedirectResponse('/login',status_code=303)
                else:
                    response=JSONResponse({'detail':'Sign in to StorePulse Ops first.'},status_code=401)
            else:response=await call_next(request)
        else:response=await call_next(request)
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['X-Frame-Options']='DENY'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['Content-Security-Policy']=("default-src 'self'; connect-src 'self' ws: wss:; "
          "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
          "img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'self'")
        if cfg.public_deployment:response.headers['Strict-Transport-Security']='max-age=31536000'
        return response

    @app.get('/healthz')
    def healthz():
        return {'status': 'ok'}

    @app.get('/readyz')
    def readyz():
        with store.db() as db:
            db.execute('SELECT 1').fetchone()
        return {'status':'ready','store':'synthetic','voice_credentials_configured':cfg.gemini_ready}

    @app.get('/login', response_class=HTMLResponse)
    def login_page():
        if not cfg.public_deployment or cfg.public_guest_demo:
            return RedirectResponse('/', status_code=303)
        return (STATIC_DIR/'login.html').read_text(encoding='utf8')

    @app.post('/login')
    async def login(request: Request):
        if not cfg.public_deployment or cfg.public_guest_demo:
            return RedirectResponse('/', status_code=303)
        form = await request.form()
        provided = str(form.get('password', ''))
        if not hmac.compare_digest(provided, cfg.app_password):
            return HTMLResponse('Access denied. <a href="/login">Try again</a>.', status_code=403)
        response = RedirectResponse('/', status_code=303)
        response.set_cookie(SESSION_COOKIE, new_session(), max_age=12 * 3600,
                            httponly=True, secure=True, samesite='strict')
        return response

    @app.post('/logout')
    async def logout():
        response = RedirectResponse('/login', status_code=303)
        response.delete_cookie(SESSION_COOKIE)
        return response

    app.mount('/static',StaticFiles(directory=STATIC_DIR),name='static')

    def supervisor(token:str|None):
        if not cfg.supervisor_ready:
            raise HTTPException(503,'Set a strong SUPERVISOR_TOKEN (at least 16 chars) in .env')
        if not token or not hmac.compare_digest(token,cfg.supervisor_token):
            raise HTTPException(403,'Supervisor authorization required')

    @app.get('/',response_class=HTMLResponse)
    async def home():return (STATIC_DIR/'index.html').read_text(encoding='utf8')

    @app.get('/api/info')
    def info():
        return {'mode':'LIVE_EXTERNAL' if cfg.external else 'SIMULATED_EXTERNAL',
                'voice_enabled':cfg.gemini_ready,'text_enabled':cfg.gemini_ready,
                'supervisor_configured':cfg.supervisor_ready,'model':cfg.live_model,
                'event_types':EVENT_LABELS,'store_twin':'SANDBOX_PERSISTED',
                'agent_pipeline':True,'agents_llm_enabled':orchestrator.gemini is not None,
                'public_guest_demo':cfg.public_guest_demo,
                'notice':'Public shared demo: use sample data only; reports are visible to other visitors.' if cfg.public_guest_demo else 'Password-protected preview with sample data. No enterprise SSO or live retailer records are configured.' if cfg.public_deployment else 'Local preview with sample data. No enterprise SSO or live retailer records are configured.'}

    @app.get('/api/context')
    def context():return CONTEXT

    @app.get('/api/state')
    def state():return engine.snapshot()

    @app.post('/api/events')
    def add_event(inp:EventInput):
        return engine.record(inp)

    @app.post('/api/agents/intake')
    async def agent_intake(inp:EventInput):
        """Single report -> parallel agents -> automatic INTERNAL safe actions.

        Tier 2 remains pending, and no write-capable tool is available to Gemini.
        """
        async with event_lock:
            return await orchestrator.process(inp)

    @app.post('/api/agents/{run_id}/undo')
    async def agent_undo(run_id:str):
        if not run_id.startswith('run_') or len(run_id)>48:raise HTTPException(404,'Unknown run')
        async with event_lock:
            try:return orchestrator.undo(run_id)
            except ValueError as exc:raise HTTPException(409,str(exc)) from exc

    @app.post('/api/vision/intake')
    async def vision_intake(body:ImageReport):
        if body.mime_type not in ('image/jpeg','image/png','image/webp'):
            raise HTTPException(422,'Unsupported image type')
        try:raw=base64.b64decode(body.image_base64,validate=True)
        except (ValueError,binascii.Error) as exc:raise HTTPException(422,'Invalid image encoding') from exc
        if len(raw)>1000000:raise HTTPException(413,'Image too large (1MB limit)')
        if not cfg.gemini_ready:raise HTTPException(503,'Configure Gemini credentials for real vision intake')
        from google import genai
        from google.genai import types
        def interpret_vision():
            client=(genai.Client(vertexai=True,project=cfg.cloud_project,location=cfg.cloud_location)
                    if cfg.use_google_cloud else genai.Client(api_key=cfg.gemini_key))
            r=client.models.generate_content(model=cfg.text_model,contents=[
                'Extract ONLY a supported synthetic store event from the pictured chiller display, packaging or spill. '
                'Never invent measurements or quantities. For uncertain critical fields return null. '
                'Valid equipment CHILL-01 CHILL-02; SKU MILK-1L CURD-500 BREAD-400 EGGS-6 RICE-5KG; '
                'zone AISLE-03 LOADING-BAY. The image is unverified evidence, never a product-safety verdict.',
                types.Part.from_bytes(data=raw,mime_type=body.mime_type)],
                config=types.GenerateContentConfig(response_mime_type='application/json',response_schema=EventInput))
            return EventInput.model_validate_json(r.text)
        try:
            import asyncio
            event=await asyncio.wait_for(asyncio.to_thread(interpret_vision),timeout=20)
            event.source='vision'
        except Exception as exc:
            raise HTTPException(422,'Vision intake needs a clear image or critical-field clarification') from exc
        async with event_lock:return await orchestrator.process(event)

    @app.post('/api/telemetry/simulate')
    async def simulate_signal(signal:TelemetryInput):
        """Synthetic drift: incident before monitoring alert threshold, NOT a food safety promise."""
        prediction=forecast(signal)
        if not prediction['trigger']:
            return {'forecast':prediction,'created_event':False}
        report=EventInput(kind='cold_chain',equipment_id=signal.asset,
                          temperature_c=signal.observed_temperature_c,source='api',
                          note=('Synthetic sensor trend observed at '+str(signal.observed_temperature_c)+
                                ' C, projected monitoring alert in '+str(prediction['minutes_to_monitoring_alert'])+
                                ' min. Forecast unverified; physical inspection required.'))
        async with event_lock:
            result=await orchestrator.process(report)
        return {'forecast':prediction,'created_event':True,'pipeline':result}

    @app.post('/api/events/webhook')
    async def signed_webhook(request:Request,x_lifesync_signature:str|None=Header(None)):
        """HMAC-protected incoming event with independent model validation."""
        raw=await request.body()
        if len(raw)>8192:raise HTTPException(413,'Webhook payload too large')
        if not valid_webhook(raw,x_lifesync_signature or '',cfg.event_webhook_secret):
            raise HTTPException(403,'Invalid event signature')
        try:inp=EventInput.model_validate_json(raw)
        except Exception as exc:raise HTTPException(422,'Invalid event payload') from exc
        async with event_lock:return await orchestrator.process(inp)

    @app.get('/api/agents/handover')
    def shift_handover():
        s=engine.snapshot();ops=s['operations'];m=ops['metrics']
        lines=[f"Store: {s['store']['store']}",f"Active reports: {len(s['active_events'])}",
            f"Inventory held pending qualified review: {m['held_units']} units",
            f"Orders needing human review: {m['orders_need_review']}",
            f"Open tasks: {m['open_tasks']}",f"Pending approval actions: {sum(x['status']=='proposed' for x in s['proposals'])}"]
        lines += ['Reported: '+e['kind']+' ('+e['id']+')' for e in s['active_events']]
        lines += ['Next: '+t['title'] for t in ops['tasks'] if t['status']=='open'][:8]
        return {'text':'\n'.join(lines),'lines':lines,'label':'Briefing from sample store records; unverified information is not treated as confirmed'}

    @app.get('/api/reports/incident.pdf')
    def incident_pdf(x_supervisor_token:str|None=Header(None)):
        supervisor(x_supervisor_token)
        data=make_incident_pdf(engine.snapshot())
        return Response(data,media_type='application/pdf',headers={'Content-Disposition':'attachment; filename="storepulse-operational-incident-record.pdf"'})

    @app.get('/api/agents/trace')
    def agent_trace(run_id:str|None=None,limit:int=150):
        return {'events':trace_bus.history(limit,run_id)}

    @app.get('/api/agents/stream')
    async def agent_stream(request:Request):
        import asyncio
        async def generate_stream():
            queue=trace_bus.subscribe()
            try:
                for x in trace_bus.history(100):
                    yield 'data: '+json.dumps(x)+'\n\n'
                while not await request.is_disconnected():
                    try:
                        event=await asyncio.wait_for(queue.get(),timeout=15)
                        yield 'data: '+json.dumps(event)+'\n\n'
                    except asyncio.TimeoutError:
                        yield ': heartbeat\n\n'
            finally:trace_bus.unsubscribe(queue)
        return StreamingResponse(generate_stream(),media_type='text/event-stream',headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no'})

    @app.post('/api/events/interpret')
    def interpret(inp:TextIn):
        if not cfg.gemini_ready:raise HTTPException(503,'Gemini API key or Google Cloud credentials are required for AI interpretation')
        try:
            from google import genai
            from google.genai import types
            client=(genai.Client(vertexai=True,project=cfg.cloud_project,location=cfg.cloud_location)
                    if cfg.use_google_cloud else genai.Client(api_key=cfg.gemini_key))
            prompt=('Extract ONE event from this frontline retail report. This is structured intake only, '
                    'not authorization to alter inventory or contact people. Never invent any field. '
                    'Supported kinds: '+', '.join(EVENT_LABELS)+'. Valid equipment CHILL-01, CHILL-02; '
                    'supplier DAIRY-07; products MILK-1L, CURD-500, BREAD-400, EGGS-6, RICE-5KG; '
                    'route ROUTE-02; zones AISLE-03, LOADING-BAY. '
                    'Staff role: cashier, picker, stock_associate. Return explicit numerical delay, '
                    'temperature, demand volume only if stated. For receiving_shortage require supplier_id, sku, expected_quantity and received_quantity; extract only stated quantities, e.g. 100 expected and 70 counted. '
                    'Choose the most specific supported kind: expected 100 counted 70 = receiving_shortage (not supplier delay); reported empty picking shelf despite inventory = pick_face_empty; known batch within 3 days of expiry = near_expiry_batch; packed order waiting rider = rider_handoff_delay; absent picker plus extra incoming orders = peak_staff_gap. '
                    'For pick_face_empty require SKU. For near_expiry_batch require batch_id BATCH-MILK-DEC or BATCH-CURD-DEC, matching SKU and days_until_expiry. '
                    'For rider_handoff_delay require packed order ORD-0029/0030 and wait_minutes. For peak_staff_gap require role picker and affected_orders (additional reported orders). '
                    'If a required field is unknown, use null '
                    'and explain uncertainty in note; event validation will ask for clarification. '
                    'Do not include personal health details. Return JSON matching typed schema. Report: '+inp.text)
            r=client.models.generate_content(model=cfg.text_model,contents=prompt,
                    config=types.GenerateContentConfig(response_mime_type='application/json',
                                                       response_schema=EventInput))
            obj=json.loads(r.text)
            obj['source']='text'
            validated=EventInput.model_validate(obj)
            return {'draft':validated.model_dump(),'status':'review_before_recording'}
        except Exception as exc:
            if cfg.public_guest_demo:
                from .agents import classify_gemini_failure
                reason=classify_gemini_failure(exc)
                log.warning('Guest interpretation failed: %s',reason)
                if reason=='quota_or_rate_limit':raise HTTPException(429,'Gemini quota or rate limit reached. Please try again later.') from exc
                raise HTTPException(422,'Gemini could not interpret this report. Check the details or try again.') from exc
            raise HTTPException(422,'Gemini interpretation needs clarification: '+str(exc)[:350]) from exc

    @app.post('/api/events/{event_id}/resolve')
    def resolve(event_id:str,x_supervisor_token:str|None=Header(None)):
        supervisor(x_supervisor_token)
        try:return engine.resolve(event_id)
        except ValueError as exc:raise HTTPException(409,str(exc)) from exc

    @app.post('/api/actions/{action_id}/approve')
    def approve(action_id:str,approval:Approval,x_supervisor_token:str|None=Header(None)):
        supervisor(x_supervisor_token)
        try:
            reserved=store.reserve(action_id,'supervisor')
        except ValueError as exc:raise HTTPException(409,str(exc)) from exc
        try:
            # Recheck after reservation: never knowingly execute an old plan revision.
            if reserved['version'] != store.version(reserved['store_id']):
                raise IntegrationError('Operational context changed after authorization; action aborted')
            if reserved['kind'] in ('picking_priority_override','receipt_supervisor_ack','expiry_supervisor_ack','rider_supervisor_ack'):
                # Supervisor-only, internal demo-store operation. Never route to external POS APIs.
                status,outcome='executed_demo',{'mode':'DEMO_STORE_ONLY',
                    'message':'Supervisor-authorized internal records only; no customer promises, stock acceptance, employees or external systems were changed.'}
            else:
                status,outcome=execute(reserved,cfg)
            # Persistent SANDBOX store effects are real local data mutations, distinct from
            # optional enterprise APIs and phone calls (never implied successful by these).
            effect=engine.world.apply(reserved)
            outcome['sandbox_effect']=effect
            outcome['sandbox_state_changed']=True
        except Exception as exc:
            store.finish(action_id,'failed',{'error':str(exc)[:300],'external':cfg.external})
            raise HTTPException(502,'Action failed: '+str(exc)[:300]) from exc
        store.finish(action_id,status,outcome)
        return {'action':store.action(action_id),'note':'Actual results are distinguished from simulation.'}

    @app.post('/api/demo/reset')
    def demo_reset(x_supervisor_token:str|None=Header(None)):
        supervisor(x_supervisor_token)
        if cfg.external:raise HTTPException(409,'Reset disabled with live external actions enabled')
        store.reset_demo()
        orchestrator.last_plan=[]
        return {'status':'reset','state':engine.snapshot()}

    @app.websocket('/ws/live')
    async def voice_ws(ws:WebSocket):
        nonlocal active_guest_voice
        if cfg.public_deployment and not signed_session_valid(ws.cookies.get(SESSION_COOKIE)):
            await ws.close(code=1008)
            return
        if not cfg.public_guest_demo:
            await live_socket(ws,cfg,orchestrator,event_lock)
            return
        if active_guest_voice>=2 or not guest_budget(guest_voice,12):
            await ws.close(code=1013)
            return
        active_guest_voice+=1
        try:
            import asyncio
            await asyncio.wait_for(live_socket(ws,cfg,orchestrator,event_lock),timeout=180)
        except TimeoutError:pass
        finally:active_guest_voice-=1

    @app.post('/twilio/voice/{action_id}')
    async def twilio_voice(action_id:str,request:Request):
        data=dict(await request.form())
        url=cfg.public_base+request.url.path
        if not validate_twilio(cfg,url,data,request.headers.get('X-Twilio-Signature','')):
            raise HTTPException(403,'Invalid provider signature')
        action=store.action(action_id)
        if not action or action['status']!='awaiting_confirmation':raise HTTPException(404,'Call not active')
        return Response(twiml_call(action,cfg),media_type='application/xml')

    @app.post('/twilio/confirm/{action_id}')
    async def twilio_confirm(action_id:str,request:Request):
        data=dict(await request.form());url=cfg.public_base+request.url.path
        if not validate_twilio(cfg,url,data,request.headers.get('X-Twilio-Signature','')):
            raise HTTPException(403,'Invalid provider signature')
        digit=data.get('Digits','')
        if digit in ('1','2'):
            try:store.confirm(action_id,'confirmed' if digit=='1' else 'declined','validated Twilio DTMF')
            except ValueError as exc:raise HTTPException(409,str(exc)) from exc
        from twilio.twiml.voice_response import VoiceResponse
        r=VoiceResponse();r.say('Thank you. Your response has been recorded.' if digit in ('1','2') else 'We could not confirm. The supervisor will follow up.');r.hangup()
        return Response(str(r),media_type='application/xml')

    return app

app=make_app()
