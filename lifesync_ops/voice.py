"""Browser microphone PCM -> Gemini native Live audio; tools propose event drafts ONLY."""
import asyncio
import base64
import logging
from fastapi import WebSocket
from .config import Config
from .engine import EventInput

log=logging.getLogger(__name__)

PROMPT='''You are the voice intake for LifeSync Ops at Kondapur grocery store.
Listen to frontline workers in English, Telugu-English or Hindi-English even with background noise.
Speak briefly in the worker's language or mixed language, naturally and respectfully.
Your job is ONLY to capture a proposed operational event, never execute any tools that create incidents,
call staff, move stock, approve actions, or make safety judgments.
Valid event types: cold_chain, staff_absence, supplier_delay.
Known assets CHILL-01 (dairy chiller), CHILL-02 (backup). Known supplier DAIRY-07.
For cold_chain, CONFIRM exact equipment ID and capture any reported Celsius temperature.
For staff_absence confirm role (cashier, picker, stock_associate).
For supplier_delay confirm supplier DAIRY-07 and delay minutes.
Never guess uncertain names, numbers, dates, asset IDs, severity or staff identities; ask a short question.
When sufficient information is available, call propose_event with the specific typed fields.
After the draft is created, tell the worker to confirm the incident on screen.
External actions always require a separate supervisor approval and can never be executed by voice.
'''

def tools():
    return [{'function_declarations':[{ 'name':'propose_event',
       'description':'Prepare an operational event for worker confirmation. Does NOT create tickets or contact anyone.',
       'parameters':{'type':'OBJECT',
        'properties':{
            'kind':{'type':'STRING','enum':['cold_chain','staff_absence','supplier_delay']},
            'equipment_id':{'type':'STRING','description':'CHILL-01 or CHILL-02'},
            'temperature_c':{'type':'NUMBER'},
            'role':{'type':'STRING','description':'cashier, picker, stock_associate'},
            'supplier_id':{'type':'STRING','description':'DAIRY-07'},
            'delay_minutes':{'type':'INTEGER'},
            'note':{'type':'STRING','description':'Short grounded worker report, no invented details'}
        },'required':['kind']}}]}]

async def live_socket(ws:WebSocket,cfg:Config):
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
            await ws.send_json({'type':'ready','model':cfg.live_model})
            async def client_to_gemini():
                while True:
                    incoming=await ws.receive()
                    if incoming['type']=='websocket.disconnect':return
                    if incoming.get('bytes') is not None:
                        await session.send_realtime_input(audio=types.Blob(
                            data=incoming['bytes'],mime_type='audio/pcm;rate=16000'))
                    elif incoming.get('text'):
                        import json
                        message=json.loads(incoming['text'])
                        if message.get('type')=='audio_end':
                            await session.send_realtime_input(audio_stream_end=True)
            async def gemini_to_client():
                while True:
                    async for r in session.receive():
                        if r.tool_call:
                            replies=[]
                            for fc in r.tool_call.function_calls:
                                try:
                                    if fc.name!='propose_event':raise ValueError('Unrecognized function')
                                    args=dict(fc.args or {})
                                    args['source']='voice'
                                    validated=EventInput.model_validate(args)
                                    await ws.send_json({'type':'draft','event':validated.model_dump()})
                                    result={'status':'draft_ready','action':'worker_must_confirm_on_screen'}
                                except Exception as exc:
                                    result={'status':'clarification_required','error':str(exc)[:250]}
                                replies.append(types.FunctionResponse(name=fc.name,id=fc.id,response=result))
                            await session.send_tool_response(function_responses=replies)
                        sc=r.server_content
                        if sc:
                            if sc.input_transcription and sc.input_transcription.text:
                                await ws.send_json({'type':'transcript','speaker':'operator','text':sc.input_transcription.text})
                            if sc.output_transcription and sc.output_transcription.text:
                                await ws.send_json({'type':'transcript','speaker':'lifesync','text':sc.output_transcription.text})
                            if getattr(sc,'interrupted',False):await ws.send_json({'type':'interrupted'})
                            if sc.model_turn and sc.model_turn.parts:
                                for part in sc.model_turn.parts:
                                    if part.inline_data and part.inline_data.data:
                                        await ws.send_json({'type':'audio','data':base64.b64encode(part.inline_data.data).decode()})
            tasks=[asyncio.create_task(client_to_gemini()),asyncio.create_task(gemini_to_client())]
            done,pending=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            for task in pending:task.cancel()
            for task in done:
                if not task.cancelled() and task.exception():raise task.exception()
    except asyncio.CancelledError:pass
    except Exception as exc:
        log.exception('Gemini Live bridge failed')
        try:await ws.send_json({'type':'error','message':'Gemini Live session failed: '+str(exc)[:220]})
        except Exception:pass
    finally:
        try:await ws.close()
        except Exception:pass
