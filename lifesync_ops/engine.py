"""Deterministic dependency engine; model may describe events, never override policy."""
from datetime import datetime
from pydantic import BaseModel, Field, model_validator
from typing import Literal
from .store import Store

STORE_ID = 'KONDAPUR-01'
CONTEXT = {
  'store_id': STORE_ID, 'store': 'Kondapur Grocery Micro-Fulfilment',
  'assets': [
      {'id':'CHILL-01','label':'Dairy chiller','category':'refrigeration','stock_units':140,'status':'operational'},
      {'id':'CHILL-02','label':'Backup chiller','category':'refrigeration','stock_units':30,'status':'verification_required'}],
  'active_orders': 28,
  'people': [
      {'id':'lead','role':'shift_supervisor','name':'Shift Lead'},
      {'id':'tech','role':'maintenance_technician','name':'On-call Technician'},
      {'id':'cashier01','role':'cashier','name':'Cashier A'},
      {'id':'picker01','role':'picker','name':'Picker B'}],
  'suppliers':[{'id':'DAIRY-07','name':'Dairy Supplier','delivers':'chilled_goods'}],
  'policies': [
    'Never infer food safety from a single reported temperature; inspect against HACCP/site procedure.',
    'No stock release, disposal, transfer or order cancellation without supervisor approval and physical checks.',
    'No automatic employee reassignment or dispatch.',
    'Unclear asset, location or temperature: ask for confirmation before committing operational changes.'
  ]
}

class EventInput(BaseModel):
    kind: Literal['cold_chain','staff_absence','supplier_delay']
    store_id: str = STORE_ID
    equipment_id: str | None = None
    temperature_c: float | None = Field(default=None, ge=-40, le=80)
    staff_id: str | None = None
    role: str | None = None
    supplier_id: str | None = None
    delay_minutes: int | None = Field(default=None, ge=0, le=1440)
    note: str = Field(default='', max_length=900)
    source: Literal['demo','voice','text','api'] = 'api'

    @model_validator(mode='after')
    def check(self):
        if self.store_id!=STORE_ID: raise ValueError('Unknown store; this MVP is scoped to KONDAPUR-01')
        if self.kind=='cold_chain' and self.equipment_id not in ('CHILL-01','CHILL-02'):
            raise ValueError('Confirm equipment ID before recording a cold-chain event')
        if self.kind=='staff_absence' and self.role not in ('cashier','picker','stock_associate'):
            raise ValueError('Confirm the absent worker role')
        if self.kind=='supplier_delay' and self.supplier_id!='DAIRY-07':
            raise ValueError('Confirm supplier ID DAIRY-07 before recording')
        if self.kind=='supplier_delay' and self.delay_minutes is None:
            raise ValueError('Confirm delay in minutes before recording')
        return self


def proposal(key, kind, title, reason, risk='medium', **payload):
    return dict(event_key=key,kind=kind,title=title,reason=reason,risk=risk,payload=payload)


def generate(events):
    """One plan across active store events; cross-event proposals are extra dependencies."""
    results=[]
    cold=[e for e in events if e['kind']=='cold_chain']
    staff=[e for e in events if e['kind']=='staff_absence']
    supplier=[e for e in events if e['kind']=='supplier_delay']
    for e in events:
        d=e['details'];eid=e['id'];kind=e['kind']
        if kind=='cold_chain':
            asset=d['equipment_id'];temp=d.get('temperature_c')
            reading=f'reported {temp}°C' if temp is not None else 'temperature not yet verified'
            results += [
              proposal(f'{eid}:ticket','ticket',f'Open maintenance incident: {asset}',
                       f'Employee-reported cooling issue; {reading}. Equipment check needed.', 'low',
                       incident_kind='cold_chain',asset=asset,temperature=temp,source_event=eid),
              proposal(f'{eid}:hold','inventory_hold',f'Flag {asset} stock for supervisor inspection',
                       'Restrict use pending site food-safety procedure and qualified review. No release/disposal.', 'high',
                       asset=asset,source_event=eid),
              proposal(f'{eid}:tech','call',f'Contact on-call technician for {asset}',
                       'Request availability and acknowledgement; never assume technician dispatched.', 'medium',
                       recipient='tech',asset=asset,source_event=eid),
              proposal(f'{eid}:orders','order_review','Queue affected orders for review',
                       f'{CONTEXT["active_orders"]} active store orders may require evaluation; do not cancel automatically.', 'high',
                       asset=asset,source_event=eid)
            ]
        elif kind=='staff_absence':
            role=d['role']
            results += [
              proposal(f'{eid}:coverage','staffing_review',f'Review {role} shift coverage',
                       'Check actual roster and skills before requesting reassignment.', 'medium',
                       role=role,source_event=eid),
              proposal(f'{eid}:notify','chat',f'Notify shift lead: {role} absence',
                       'Share minimum necessary operational information, not private medical details.','medium',
                       text=f'Shift coverage review needed: {role} worker absent at {STORE_ID}. Event {eid}.')
            ]
        elif kind=='supplier_delay':
            delay=d['delay_minutes']; sid=d['supplier_id']
            results += [
              proposal(f'{eid}:notify','chat',f'Notify operations: supplier ETA +{delay} min',
                       'Chilled-goods replenishment delayed; confirm receiving window.','medium',
                       text=f'Inbound supplier {sid} delayed {delay} min at {STORE_ID}; verify ETA.'),
              proposal(f'{eid}:replenishment','stock_review','Review replenishment and open orders',
                       'Review available stock and revised ETA; no automatic purchase, substitution or cancellation.','medium',
                       supplier_id=sid,delay_minutes=delay,source_event=eid)
            ]
    if cold and staff:
        results.append(proposal('combined:cold+staff','chat','Escalate combined equipment and staffing risk',
            'Maintenance response and order operations may be under-resourced simultaneously.', 'high',
            text='Priority escalation: refrigeration failure coincides with staff shortage at '+STORE_ID+'. Manager review required.'))
    if cold and supplier:
        results.append(proposal('combined:cold+delay','chat','Escalate cold-chain failure plus inbound delay',
            'Current chilled inventory and its replenishment are both affected; re-evaluate order fulfilment.', 'high',
            text='Priority escalation: chiller issue plus delayed chilled supplier at '+STORE_ID+'. Review handling and customer commitments.'))
    if cold and supplier and staff:
        results.append(proposal('combined:triple','cross_event_review','Initiate store-wide continuity review',
            'Equipment failure, staff shortage and delayed replenishment compound operational exposure. Prioritize approved site response.', 'high',
            related_events=[e['id'] for e in cold+supplier+staff]))
    return results


def risk_summary(events):
    kinds={e['kind'] for e in events}
    if len(kinds)==3:return 'COMPOUND DISRUPTION: refrigeration + staffing + supplier delay. Supervisor coordination is urgent.'
    if {'cold_chain','supplier_delay'}.issubset(kinds):return 'Dairy storage and replenishment are simultaneously affected.'
    if {'cold_chain','staff_absence'}.issubset(kinds):return 'Cooling incident and staffing gap may slow remediation.'
    if 'cold_chain' in kinds:return 'Chilled inventory requires site-procedure inspection; reported temperature is unverified.'
    if 'staff_absence' in kinds:return 'Coverage must be reviewed against the real shift roster.'
    if 'supplier_delay' in kinds:return 'Receiving schedule and stock availability need review.'
    return 'No active disruptions. Previously executed actions are never reversed automatically.'

class Engine:
    def __init__(self,db:Store):self.db=db
    def record(self,data:EventInput):
        details=data.model_dump(exclude={'store_id','source','kind'},exclude_none=True)
        event_id=self.db.add_event(data.store_id,data.kind,details,data.source)
        self.replan(data.store_id)
        return {'event_id':event_id,'plan':self.snapshot(data.store_id)}
    def replan(self,store_id=STORE_ID):
        ev=self.db.events(store_id,active_only=True)
        done=self.db.previous_done(store_id)
        proposals=[a for a in generate(ev) if a['event_key'] not in done]
        self.db.insert_actions(store_id,self.db.version(store_id),proposals)
        return self.snapshot(store_id)
    def snapshot(self,store_id=STORE_ID):
        ev=self.db.events(store_id,active_only=True)
        return {'store':CONTEXT,'version':self.db.version(store_id),'active_events':ev,
                'risk_summary':risk_summary(ev),'proposals':self.db.actions(store_id,current_only=True),
                'history':self.db.actions(store_id), 'audit':self.db.audit_log(30)}
    def resolve(self,event_id):
        store_id=self.db.deactivate(event_id)
        return self.replan(store_id)
