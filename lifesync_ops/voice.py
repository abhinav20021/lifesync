"""Browser microphone -> Gemini Live; structured intake invokes policy-controlled agents."""
import asyncio
import base64
import logging
import struct
from fastapi import WebSocket
from .config import Config
from .engine import EventInput
from .voice_outcome import build_voice_outcome

log=logging.getLogger(__name__)

PROMPT='''You are StorePulse Ops, a voice intake operator for one synthetic grocery/quick-commerce store in Kondapur, Hyderabad.
Understand Telugu-English, Hindi-English and English. Users may be surrounded by fan, traffic and store sounds.
Do not invent numbers or claim a speech-recognition confidence score. Repeat unclear critical fields to confirm.
You may ONLY report a structured event through report_event; NEVER directly execute APIs, change stock, send messages,
call technicians, approve actions, declare food safe, or modify shift rosters.
PRIORITY workflows: receiving_shortage, pick_face_empty, near_expiry_batch,
rider_handoff_delay, peak_staff_gap. Choose the most specific matching event:
- Expected 100, physically received 70 -> receiving_shortage (not supplier_delay).
- Shelf/bin is empty despite recorded stock -> pick_face_empty (not generic stock_mismatch).
- Batch approaching expiry -> near_expiry_batch (not customer_complaint).
- Packed order waiting for a rider -> rider_handoff_delay (not general courier_delay).
- Picker absent AND additional order rush -> peak_staff_gap (not just staff_absence or demand_spike).
Legacy event types also supported: cold_chain, staff_absence, supplier_delay, demand_spike,
stock_mismatch, courier_delay, power_outage, customer_complaint, safety_hazard.
Known assets CHILL-01 and CHILL-02; supplier DAIRY-07; route ROUTE-02;
SKU MILK-1L, CURD-500, BREAD-400, EGGS-6, RICE-5KG;
zone AISLE-03, LOADING-BAY; roles cashier, picker, stock_associate.
Cold chain: confirm asset ID, and reported temperature if available.
Staff absence: confirm worker role; supplier or courier delay: confirm entity and delay minutes.
Demand spike: confirm additional order count; stock mismatch and complaint: confirm SKU;
receiving shortage: confirm supplier, product, expected quantity and physically counted quantity.
Pick face empty: confirm product SKU. Near-expiry batch: confirm batch BATCH-MILK-DEC or BATCH-CURD-DEC,
matching SKU and days until expiry (0-3). Rider handoff delay: confirm packed order ORD-0029 or
ORD-0030 and wait minutes. Peak staffing gap: confirm absent picker and additional order count.
For power outage, capture grounded report, do not infer duration.
Use information already supplied in THIS conversation. Do not ask again for a confirmed asset, temperature or role.
Treat "CHILL zero one", "CHILL 01" and "chiller one" as CHILL-01 when the context makes it clear. Otherwise ask one confirmation rather than guessing.
For refrigeration faults, equipment ID is required but temperature is optional; don't re-ask a reported temperature.
Ask exactly ONE brief clarifying question ONLY when required facts are missing. Otherwise CALL report_event immediately.
When the backend successfully records the report, say ONE concise, factual update in the worker's language: what internal actions were actually completed, what awaits approval and the next practical step.
Never just say "temperature recorded" if the tool confirms actual work was done. Never claim food is safe, a technician was called or a supplier notified unless confirmed.
Reversible INTERNAL tasks are handled by policy code; external contacts and consequential actions require separate supervisor approval.
'''

def tools():
    return [{'function_declarations':[{ 'name':'report_event',
       'description':'Report one grounded frontline event. The backend separately enforces policies; this tool cannot directly operate systems.',
       'parameters':{'type':'OBJECT',
        'properties':{
            'kind':{'type':'STRING','enum':['cold_chain','staff_absence','supplier_delay','demand_spike','stock_mismatch','courier_delay','power_outage','customer_complaint','safety_hazard','receiving_shortage','pick_face_empty','near_expiry_batch','rider_handoff_delay','peak_staff_gap']},
            'equipment_id':{'type':'STRING','description':'CHILL-01 or CHILL-02'},
            'temperature_c':{'type':'NUMBER'},
            'role':{'type':'STRING','description':'cashier, picker, stock_associate'},
            'supplier_id':{'type':'STRING','description':'DAIRY-07'},
            'delay_minutes':{'type':'INTEGER'},
            'sku':{'type':'STRING'},
            'affected_orders':{'type':'INTEGER'},
            'expected_quantity':{'type':'INTEGER','description':'Units expected on delivery note; do not infer'},
            'received_quantity':{'type':'INTEGER','description':'Units counted by worker; do not infer'},
            'batch_id':{'type':'STRING','description':'Known batch BATCH-MILK-DEC or BATCH-CURD-DEC; confirm'},
            'days_until_expiry':{'type':'INTEGER','description':'Number of days until expiry explicitly reported'},
            'wait_minutes':{'type':'INTEGER','description':'Minutes a packed order has waited for a rider; do not guess'},
            'order_id':{'type':'STRING','description':'Known packed order ORD-0029 or ORD-0030; confirm'},
            'route_id':{'type':'STRING'},
            'zone':{'type':'STRING'},
            'note':{'type':'STRING','description':'Short grounded worker report, no invented details'}
        },'required':['kind']}}]}]

async def live_socket(ws:WebSocket,cfg:Config,orchestrator=None,event_lock=None):
    await ws.accept()
    if not cfg.gemini_ready:
        await ws.send_json({'type':'error','message':'Set GEMINI_API_KEY to enable Gemini Live voice.'})
        await ws.close();return
    try:
        from google import genai
        from google.genai import types
        client=(genai.Client(vertexai=True,project=cfg.cloud_project,location=cfg.cloud_location)
                if cfg.use_google_cloud else genai.Client(api_key=cfg.gemini_key))
        live_cfg={'response_modalities':['AUDIO'], 'system_instruction':PROMPT,
                   'input_audio_transcription':{},'output_audio_transcription':{},'tools':tools()}
        async with client.aio.live.connect(model=cfg.live_model,config=live_cfg) as session:
            # The backend only acknowledges readiness after the upstream model handshake.
            await ws.send_json({'type':'ready','model':cfg.live_model})
            audio_allowed=asyncio.Event()
            audio_allowed.set()
            # Only audio levels and frame counts; never store raw speech.
            recorded_reports=0
            received_packets=0
            signal_packets=0
            highest_peak=0
            async def client_to_gemini():
                nonlocal received_packets, signal_packets, highest_peak
                while True:
                    incoming=await ws.receive()
                    if incoming['type']=='websocket.disconnect':return
                    if incoming.get('bytes') is not None:
                        # During Gemini function/tool execution, pause incoming audio to avoid
                        # Live API 1008 session disconnects caused by concurrent writes.
                        raw=incoming['bytes']
                        if audio_allowed.is_set() and 0 < len(raw) <= 8192 and len(raw)%2==0:
                            received_packets+=1
                            stride=max(2, (len(raw)//80//2)*2)
                            peak=max((abs(struct.unpack_from('<h',raw,i)[0])
                                      for i in range(0,len(raw)-1,stride)),default=0)
                            highest_peak=max(peak,highest_peak)
                            if peak>=60:signal_packets+=1
                            if received_packets%25==0:
                                await ws.send_json({'type':'transport',
                                    'received_packets':received_packets,
                                    'signal_packets':signal_packets,
                                    'peak_pct':round(100*highest_peak/32768,1)})
                            await session.send_realtime_input(audio=types.Blob(
                                data=raw,mime_type='audio/pcm;rate=16000'))
                    elif incoming.get('text'):
                        import json
                        message=json.loads(incoming['text'])
                        if message.get('type')=='audio_end' and audio_allowed.is_set():
                            await session.send_realtime_input(audio_stream_end=True)
            async def gemini_to_client():
                nonlocal recorded_reports
                while True:
                    async for r in session.receive():
                        if r.tool_call:
                            audio_allowed.clear()
                            replies=[]
                            for fc in r.tool_call.function_calls:
                                try:
                                    if fc.name!='report_event':raise ValueError('Unrecognized function')
                                    if cfg.public_guest_demo and recorded_reports>=2:raise ValueError('Guest voice report limit reached; start a new session.')
                                    args=dict(fc.args or {})
                                    args['source']='voice'
                                    validated=EventInput.model_validate(args)
                                    if not orchestrator or not event_lock:raise RuntimeError('No intake orchestrator')
                                    async with event_lock:
                                        applied=await orchestrator.process(validated)
                                        recorded_reports+=1
                                    outcome=build_voice_outcome(validated,applied)
                                    await ws.send_json({'type':'applied',**outcome})
                                    result={'status':'recorded', 'event_id':applied['event_id'],
                                        'internal_tasks_completed':len(applied['auto_executed']),
                                        'external_contacted':False,
                                        'what_was_done':outcome['headline'],
                                        'next_step':outcome['next_step'],
                                        'waiting_for_supervisor':outcome['pending'],
                                        'acknowledgement_instruction':(
                                            'Say a short natural summary of WHAT WAS DONE and the NEXT STEP '
                                            'in the worker language. Do not just say temperature recorded. '
                                            'Do not claim external contact or food-safety clearance.')}
                                except Exception as exc:
                                    result={'status':'clarification_required','error':str(exc)[:250]}
                                replies.append(types.FunctionResponse(name=fc.name,id=fc.id,response=result))
                            try:
                                await session.send_tool_response(function_responses=replies)
                            finally:
                                audio_allowed.set()
                        sc=r.server_content
                        if sc:
                            if sc.input_transcription and sc.input_transcription.text:
                                await ws.send_json({'type':'transcript','speaker':'operator',
                                    'text':sc.input_transcription.text,
                                    'finished':bool(getattr(sc.input_transcription,'finished',False))})
                            if sc.output_transcription and sc.output_transcription.text:
                                await ws.send_json({'type':'transcript','speaker':'lifesync',
                                    'text':sc.output_transcription.text,
                                    'finished':bool(getattr(sc.output_transcription,'finished',False))})
                            if getattr(sc,'interrupted',False):await ws.send_json({'type':'interrupted'})
                            if getattr(sc,'turn_complete',False):await ws.send_json({'type':'turn_end'})
                            if sc.model_turn and sc.model_turn.parts:
                                for part in sc.model_turn.parts:
                                    if part.inline_data and part.inline_data.data:
                                        await ws.send_json({'type':'audio','data':base64.b64encode(part.inline_data.data).decode()})
            tasks=[asyncio.create_task(client_to_gemini()),asyncio.create_task(gemini_to_client())]
            try:
                done,pending=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    if not task.cancelled() and task.exception():raise task.exception()
            finally:
                for task in tasks:
                    if not task.done():task.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
    except asyncio.CancelledError:pass
    except Exception as exc:
        log.exception('Gemini Live bridge failed')
        explanation=str(exc).lower()
        cause=('Gemini session expired due to inactivity; reconnect and begin your report promptly' if 'client inactivity' in explanation else
               'Model/API access rejected, or model unavailable for this key' if any(x in explanation for x in ('permission', 'not found', '404', '403', 'unsupported', 'invalid api key')) else
               'Quota or rate limit exceeded' if any(x in explanation for x in ('quota', '429', 'resource_exhausted', 'rate limit')) else
               'Upstream Gemini Live connection interrupted')
        try:await ws.send_json({'type':'error','message':cause+'; inspect the Render service logs for diagnostics.'})
        except Exception:pass
    finally:
        try:await ws.close()
        except Exception:pass
