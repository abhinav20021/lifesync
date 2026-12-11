"""Context-based consequence planner. The LLM interprets events; policy and actions are deterministic."""
from pydantic import BaseModel, Field, model_validator
from typing import Literal
from .store import Store
from .operations import OperationalWorld

STORE_ID='KONDAPUR-01'
CONTEXT={
  'store_id':STORE_ID,'store':'Kondapur Grocery Micro-Fulfilment',
  'assets':[{'id':'CHILL-01','label':'Dairy chiller','category':'refrigeration','stock_units':140},
            {'id':'CHILL-02','label':'Backup chiller','category':'refrigeration','stock_units':30}],
  'people':[{'id':'lead','role':'shift_supervisor','name':'Shift Lead'},
            {'id':'tech','role':'maintenance_technician','name':'On-call Technician'},
            {'id':'picker01','role':'picker','name':'Picker A'}],
  'suppliers':[{'id':'DAIRY-07','name':'Dairy Supplier','delivers':'chilled_goods'}],
  'policies':['Reported evidence is unverified until checked by qualified staff.',
             'No disposal, transfers, stock release, refunds, rerouting or personnel reassignment without appropriate authorization.',
             'Every operational state change is supervisor-gated and audit logged.',
             'Supplier/courier ETA changes are reports, not confirmed commitments.',
             'Never infer food safety from a single temperature reading.']}
EVENT_LABELS={
 'cold_chain':'Refrigeration fault','staff_absence':'Shift coverage gap','supplier_delay':'Supplier late',
 'demand_spike':'Peak demand surge','stock_mismatch':'Pick / stock mismatch',
 'courier_delay':'Last-mile disruption','power_outage':'Power disruption',
 'customer_complaint':'Quality complaint','safety_hazard':'Store safety hazard',
 'receiving_shortage':'Inbound shipment shortage'
}
VALID_SKUS={'MILK-1L','CURD-500','BREAD-400','EGGS-6','RICE-5KG'}

class EventInput(BaseModel):
    kind:Literal['cold_chain','staff_absence','supplier_delay','demand_spike','stock_mismatch','courier_delay','power_outage','customer_complaint','safety_hazard','receiving_shortage']
    store_id:str=STORE_ID
    equipment_id:str|None=None
    temperature_c:float|None=Field(default=None,ge=-40,le=80)
    staff_id:str|None=None
    role:str|None=None
    supplier_id:str|None=None
    delay_minutes:int|None=Field(default=None,ge=0,le=1440)
    sku:str|None=None
    order_id:str|None=None
    affected_orders:int|None=Field(default=None,ge=0,le=2500)
    expected_quantity:int|None=Field(default=None,ge=1,le=5000)
    received_quantity:int|None=Field(default=None,ge=0,le=5000)
    route_id:str|None=None
    zone:str|None=None
    note:str=Field(default='',max_length=900)
    source:Literal['demo','voice','text','api','vision','telemetry']='api'

    @model_validator(mode='after')
    def check(self):
        if self.store_id!=STORE_ID:raise ValueError('Unknown store: confirm KONDAPUR-01')
        if self.kind=='cold_chain' and self.equipment_id not in ('CHILL-01','CHILL-02'):
            raise ValueError('Confirm equipment ID (CHILL-01 or CHILL-02)')
        if self.kind=='staff_absence' and self.role not in ('cashier','picker','stock_associate'):
            raise ValueError('Confirm absent worker role')
        if self.kind=='supplier_delay' and (self.supplier_id!='DAIRY-07' or self.delay_minutes is None):
            raise ValueError('Confirm supplier DAIRY-07 and delay in minutes')
        if self.kind=='stock_mismatch' and self.sku not in VALID_SKUS:
            raise ValueError('Confirm affected SKU before flagging stock mismatch')
        if self.kind=='courier_delay' and (self.route_id!='ROUTE-02' or self.delay_minutes is None):
            raise ValueError('Confirm route ROUTE-02 and delay in minutes')
        if self.kind=='customer_complaint' and self.sku not in VALID_SKUS:
            raise ValueError('Confirm affected product SKU before creating quality review')
        if self.kind=='receiving_shortage':
            if self.supplier_id!='DAIRY-07' or self.sku not in VALID_SKUS:
                raise ValueError('Confirm supplier DAIRY-07 and received product SKU')
            if self.expected_quantity is None or self.received_quantity is None:
                raise ValueError('Confirm expected and counted received quantities')
            if self.received_quantity>=self.expected_quantity:
                raise ValueError('Reported shortage requires received quantity below expected')
        if self.kind=='safety_hazard' and self.zone not in ('AISLE-03','LOADING-BAY'):
            raise ValueError('Confirm affected zone AISLE-03 or LOADING-BAY')
        if self.kind=='demand_spike' and self.affected_orders is None:
            raise ValueError('Confirm approximate additional orders/queue volume')
        return self


def proposal(key,kind,title,reason,risk='medium',**payload):
    return dict(event_key=key,kind=kind,title=title,reason=reason,risk=risk,payload=payload)


def generate(events):
    """One plan across the active situation, not one action list per button."""
    out=[];kinds={e['kind'] for e in events}
    for e in events:
        d=e['details'];eid=e['id'];k=e['kind']
        if k=='cold_chain':
            asset=d['equipment_id'];temp=d.get('temperature_c');reading=f'reported {temp}°C' if temp is not None else 'temperature not verified'
            out += [
                proposal(f'{eid}:ticket','ticket',f'Open maintenance incident: {asset}',f'Employee-reported issue, {reading}; inspection required.','low',asset=asset,temperature=temp,source_event=eid),
                proposal(f'{eid}:hold','inventory_hold',f'Flag {asset} stock for inspection','Place a reversible digital hold in the test-store inventory; do not dispose, transfer or release without physical inspection.','high',asset=asset,source_event=eid),
                proposal(f'{eid}:tech','call',f'Contact on-call technician for {asset}','Request availability and acknowledgement, not automatic dispatch.','medium',recipient='tech',asset=asset,source_event=eid),
                proposal(f'{eid}:orders','order_review','Queue affected dairy orders for review','Flag customer orders dependent on this chiller; no automatic cancellations.','high',asset=asset,source_event=eid)]
        elif k=='staff_absence':
            role=d['role'];out += [
                proposal(f'{eid}:coverage','staffing_review',f'Review {role} shift coverage','Assess actual roster and skill constraints before assigning any substitute.','medium',role=role,source_event=eid),
                proposal(f'{eid}:notify','chat',f'Notify shift lead: {role} absence','Minimum necessary information, excluding private health details.','medium',text=f'Coverage review needed: {role} absent at {STORE_ID}. Event {eid}.')]
        elif k=='supplier_delay':
            sid=d['supplier_id'];delay=d['delay_minutes'];out += [
                proposal(f'{eid}:notify','chat',f'Notify receiving: {sid} delayed {delay} min','Unconfirmed supplier ETA; request confirmation.','medium',text=f'Supplier {sid} reported delayed by {delay} min at {STORE_ID}.'),
                proposal(f'{eid}:replenishment','stock_review','Update reported replenishment ETA and review stock','Compare current stock with demand; do not place a purchase order automatically.','medium',supplier_id=sid,delay_minutes=delay,source_event=eid)]
        elif k=='demand_spike':
            volume=d['affected_orders'];out += [
                proposal(f'{eid}:workload','workload_review',f'Review picking capacity for +{volume} orders','Validate workload against available staff before recommending overtime or redeployment.','medium',source_event=eid),
                proposal(f'{eid}:lead','chat','Escalate peak-demand service risk','Make potential queue increase visible to the shift lead.','medium',text=f'Peak-demand report at {STORE_ID}: +{volume} orders. Confirm capacity response.'),
                proposal(f'{eid}:priority','picking_priority_override','Approve limited picking-queue prioritisation','Shift lead to confirm capacity and authorise reprioritising up to five queued sample-store orders by their due times. No staff changes, customer messages, or promise changes.','medium',max_orders=5,source_event=eid)]
        elif k=='receiving_shortage':
            sku=d['sku'];supplier=d['supplier_id'];expected=d['expected_quantity'];received=d['received_quantity']
            shortfall=expected-received
            out += [
                proposal(f'{eid}:receipt','receipt_variance',f'Record receiving variance: {shortfall} {sku} units',
                         'Create a traceable receipt discrepancy. No automatic change to accepted stock.','low',
                         source_event=eid,supplier_id=supplier,sku=sku,expected_quantity=expected,received_quantity=received),
                proposal(f'{eid}:recount','receipt_recount',f'Verify {sku} shipment count',
                         'Assign a physical recount before inventory acceptance.','medium',
                         source_event=eid,sku=sku,supplier_id=supplier),
                proposal(f'{eid}:orders','order_review',f'Check open orders dependent on {sku}',
                         'Identify potential fulfilment exposure; do not assume existing stock is exhausted.','medium',
                         source_event=eid,sku=sku),
                proposal(f'{eid}:supplier','supplier_followup_draft',f'Prepare shortage follow-up for {supplier}',
                         'Draft internal receiving follow-up; external supplier communication is not sent.','medium',
                         source_event=eid,supplier_id=supplier,sku=sku,shortfall=shortfall),
                proposal(f'{eid}:approval','receipt_supervisor_ack',f'Acknowledge {shortfall}-unit discrepancy for {sku}',
                         'Supervisor acknowledges the discrepancy and assigns physical verification; no quantity adjustment or supplier contact.','high',
                         source_event=eid,sku=sku,supplier_id=supplier)]
        elif k=='stock_mismatch':
            sku=d['sku'];out += [
                proposal(f'{eid}:count','cycle_count',f'Start verified cycle count for {sku}','Shelf count does not match system record; create count task, do not blindly alter stock.','medium',sku=sku,source_event=eid),
                proposal(f'{eid}:orders','order_review',f'Flag affected {sku} orders','Review picks and substitutions with customer approval as needed; do not alter paid orders.','high',sku=sku,source_event=eid)]
        elif k=='courier_delay':
            mins=d['delay_minutes'];out += [
                proposal(f'{eid}:dispatch','dispatch_review',f'Review ROUTE-02 delay (+{mins} min)','Request dispatch reallocation review without auto-reassigning riders.','medium',route_id='ROUTE-02',delay_minutes=mins,source_event=eid),
                proposal(f'{eid}:lead','chat','Notify dispatch supervisor of route delay','Notify internal dispatch channel; no consumer messages are sent automatically.','medium',text=f'ROUTE-02 delayed {mins} min; assess affected deliveries.')]
        elif k=='power_outage':
            out += [
                proposal(f'{eid}:facility','power_review','Open power restoration and backup-check task','Qualified facilities review; the agent must not operate generators or electrical equipment.','high',source_event=eid),
                proposal(f'{eid}:maintenance','ticket','Create site power incident','Reported loss of power. Check asset monitoring before taking stock actions.','low',asset='POWER-SUPPLY',source_event=eid)]
        elif k=='customer_complaint':
            sku=d['sku'];out += [
                proposal(f'{eid}:quality','quality_review',f'Investigate quality complaint for {sku}','Queue order trace/quality investigation; no refunds, recalls or disposal without review.','high',sku=sku,source_event=eid),
                proposal(f'{eid}:quality_lead','chat','Notify quality supervisor','Send de-identified complaint alert to internal coordination inbox.','medium',text=f'Product quality review needed for {sku}; event {eid}.')]
        elif k=='safety_hazard':
            zone=d['zone'];out += [
                proposal(f'{eid}:safety','safety_review',f'Arrange immediate site safety inspection: {zone}','Warn workers through established procedures; this task does not certify the area safe.','high',zone=zone,source_event=eid),
                proposal(f'{eid}:lead','chat',f'Escalate safety hazard at {zone}','Contact on-duty supervisor without replacing emergency procedures.','high',text=f'Reported hazard in {zone}, {STORE_ID}. Supervisor must respond under site safety procedure.')]
    # Interactions matter: new events can change priorities and invalidate unapproved actions.
    if {'cold_chain','staff_absence'}.issubset(kinds):
        out.append(proposal('combined:cold+staff','chat','Escalate equipment + staffing constraint','Refrigeration response competes with reduced picking/maintenance capacity.','high',text=f'Equipment and staffing risks overlap at {STORE_ID}; supervisor review.'))
    if {'cold_chain','supplier_delay'}.issubset(kinds):
        out.append(proposal('combined:cold+delay','chat','Escalate dairy storage + inbound delay','Existing stock handling and replacement stock supply both disrupted.','high',text=f'Cold-chain failure overlaps supplier delay at {STORE_ID}; review customer commitments.'))
    if {'cold_chain','supplier_delay'}.issubset(kinds):
        out.append(proposal('combined:transfer','stock_transfer','Request inter-store chilled-stock feasibility review',
             'HITEC-02 has 80 reported surplus units, but availability, cold-chain transport and quantity are NOT verified. Supervisor must authorize any contact or transfer.','high',
             source_store='HITEC-02',target_store=STORE_ID,sku='MILK-1L',quantity=40))
    if 'courier_delay' in kinds:
        out.append(proposal('combined:customer_message','customer_message','Preview affected-order delivery update',
             'A proposed Telugu/English customer update requires verified ETA and supervisor approval. Nothing is sent automatically.','high',
             locale='te-IN',preview='Mee delivery delay avvachu. Updated ETA confirm chesi meeku cheptamu.',order_id='ORD-0005'))
    if {'cold_chain','supplier_delay','staff_absence'}.issubset(kinds):
        out.append(proposal('combined:triple','cross_event_review','Initiate store-wide continuity review','Equipment, staffing and inbound supply disruptions compound service exposure.','high',related_events=[e['id'] for e in events]))
    if {'demand_spike','staff_absence'}.issubset(kinds):
        out.append(proposal('combined:demand+staff','continuity_review','Prioritize orders with demand surge and reduced staffing','Peak picking work and reduced available capacity coincide; review before changing customer SLAs.','high'))
    if {'demand_spike','staff_absence'}.issubset(kinds):
        out.append(proposal('combined:internal_priority','internal_priority','Review internal picking task priority',
             'Internal only and reversible. No shift reassignment or customer promise change.','medium'))
    if {'power_outage','cold_chain'}.issubset(kinds):
        out.append(proposal('combined:power+cold','continuity_review','Escalate combined electrical and cold-chain faults','Do not assume backup cooling; coordinate qualified assessment.','high'))
    if {'courier_delay','demand_spike'}.issubset(kinds):
        out.append(proposal('combined:courier+demand','continuity_review','Review dispatch SLA exposure under demand surge','High order load and slow last-mile capacity increase late-delivery risk.','high'))
    if {'receiving_shortage','demand_spike'}.issubset(kinds):
        out.append(proposal('combined:receiving+demand','continuity_review','Review incoming milk shortage against demand surge',
             'Supplier variance and demand increase can affect the same SKU; evaluate available stock and order commitments.','high'))
    if {'receiving_shortage','staff_absence'}.issubset(kinds):
        out.append(proposal('combined:receiving+staff','continuity_review','Coordinate receiving recount with reduced workforce',
             'Physical stock verification and picking activity compete for available staff.','high'))
    if {'stock_mismatch','supplier_delay'}.issubset(kinds):
        out.append(proposal('combined:stock+supplier','continuity_review','Escalate replenishment uncertainty','Recorded stock accuracy and delivery ETA are both uncertain.','high'))
    return out


def risk_summary(events):
    kinds={e['kind'] for e in events}
    if {'receiving_shortage','demand_spike','staff_absence'}.issubset(kinds):
        return 'COMPOUND STORE EVENT: short inbound delivery, demand surge and reduced picking capacity require coordinated review.'
    if {'cold_chain','staff_absence','supplier_delay'}.issubset(kinds):
        return 'COMPOUND DISRUPTION: refrigeration + staffing + supplier delay. Supervisor coordination is urgent.'
    if {'power_outage','cold_chain'}.issubset(kinds):return 'Power and cold-storage reports overlap. Qualified equipment and food-safety checks required.'
    if {'demand_spike','staff_absence'}.issubset(kinds):return 'Peak order demand and staff gap coincide; reassess fulfilment capacity.'
    if {'courier_delay','demand_spike'}.issubset(kinds):return 'Dispatch delay plus demand surge threatens delivery commitments.'
    if {'cold_chain','supplier_delay'}.issubset(kinds):return 'Dairy storage and replenishment are simultaneously affected.'
    if {'cold_chain','staff_absence'}.issubset(kinds):return 'Cooling incident and staffing gap may slow remediation.'
    if len(kinds)>=3:return 'MULTIPLE LINKED DISRUPTIONS: prioritise shared resources and review conflicting plans.'
    if 'cold_chain' in kinds:return 'Chilled inventory requires inspection; reported temperatures remain unverified.'
    if 'staff_absence' in kinds:return 'Coverage must be reviewed against the actual shift roster.'
    if 'supplier_delay' in kinds:return 'Receiving schedule and stock availability need review.'
    if 'receiving_shortage' in kinds:return 'Inbound quantity discrepancy recorded. Recount, order review and supplier follow-up required before stock acceptance.'
    if not kinds:return 'No active disruptions. Executed actions are never automatically reversed.'
    return 'Operational change reported. Confirm details, assess dependencies, and approve appropriate actions.'

class Engine:
    def __init__(self,db:Store):self.db=db;self.world=OperationalWorld(db)
    def record(self,data:EventInput):
        details=data.model_dump(exclude={'store_id','source','kind'},exclude_none=True)
        event_id=self.db.add_event(data.store_id,data.kind,details,data.source)
        self.world.observe(event_id,data.kind,details)
        self.replan(data.store_id)
        return {'event_id':event_id,'plan':self.snapshot(data.store_id)}
    def replan(self,store_id=STORE_ID):
        ev=self.db.events(store_id,active_only=True);done=self.db.previous_done(store_id)
        proposals=[a for a in generate(ev) if a['event_key'] not in done]
        self.db.insert_actions(store_id,self.db.version(store_id),proposals)
        return self.snapshot(store_id)
    def snapshot(self,store_id=STORE_ID):
        ev=self.db.events(store_id,active_only=True)
        return {'store':CONTEXT,'event_types':EVENT_LABELS,'version':self.db.version(store_id),'active_events':ev,
                'risk_summary':risk_summary(ev),'proposals':self.db.actions(store_id,current_only=True),
                'history':self.db.actions(store_id),'audit':self.db.audit_log(35),
                'operations':self.world.snapshot()}
    def resolve(self,event_id):
        store_id=self.db.deactivate(event_id)
        return self.replan(store_id)
