"""Grounded next-step summary from verified, policy-controlled LifeSync actions."""
EVENTS={'cold_chain':'Refrigeration fault','staff_absence':'Staff absence',
'supplier_delay':'Supplier delay','demand_spike':'Demand surge',
'stock_mismatch':'Stock mismatch','courier_delay':'Courier delay',
'power_outage':'Power interruption','customer_complaint':'Quality complaint',
'safety_hazard':'Safety hazard','receiving_shortage':'Receiving shortage'}
NEXT_STEP={
'cold_chain':'Qualified staff should inspect the chiller and affected dairy stock. Supervisor must review technician contact before anyone is called.',
'staff_absence':'The shift lead should check coverage and approve any staff reassignment.',
'supplier_delay':'Receiving should confirm the revised supplier ETA before changing delivery promises.',
'demand_spike':'The capacity-review task is open. A shift lead can authorize a limited change to picking priority in Decision Queue.',
'stock_mismatch':'A worker should physically count the stock before updating inventory quantities.',
'courier_delay':'Dispatch should validate the delay before contacting customers or changing delivery promises.',
'power_outage':'Facilities should verify backup power and equipment condition.',
'customer_complaint':'The quality lead should review the affected item and order.',
'safety_hazard':'The supervisor should secure the area and arrange a qualified safety check.',
'receiving_shortage':'Receiving variance is recorded. The receiving team must recount the shipment. The supervisor should review the acknowledgement before inventory acceptance or contacting the supplier.'}

def build_voice_outcome(event,applied):
    """Only claim actions that the orchestrator actually committed."""
    state=applied.get('state') or {}
    operations=state.get('operations') or {}
    metrics=operations.get('metrics') or {}
    completed=set(applied.get('auto_executed') or [])
    effects=[row for row in operations.get('recent_effects',[]) if row.get('action_id') in completed]
    changes=[change for row in effects for change in (row.get('changes') or [])]
    approval_kinds={'call','customer_message','stock_transfer','external_chat','supplier_contact',
                    'substitution','servicenow_ticket','picking_priority_override','receipt_supervisor_ack'}
    pending=[a.get('title','Supervisor review') for a in state.get('proposals',[])
             if a.get('status')=='proposed' and a.get('kind') in approval_kinds
             and (not (a.get('payload') or {}).get('source_event')
                  or (a.get('payload') or {}).get('source_event')==applied.get('event_id'))][:4]
    kind=event.kind
    asset=getattr(event,'equipment_id',None)
    title=EVENTS.get(kind,'Store disruption')+(f' — {asset}' if asset else '')
    count=len(completed)
    headline=f'{title} recorded. {count} internal workspace action'+('s' if count!=1 else '')+' completed.'
    if kind=='receiving_shortage':
        expected=getattr(event,'expected_quantity',None);received=getattr(event,'received_quantity',None)
        if expected is not None and received is not None:
            headline=f'Receiving shortage recorded: expected {expected}, counted {received}, difference {expected-received} {event.sku} units. Receipt check, order review and supplier follow-up draft are in workspace records.'
    if kind=='cold_chain':
        held=metrics.get('held_units',0);flagged=metrics.get('orders_need_review',0)
        headline=(f'{asset or "Chiller"} fault recorded. {held} units currently on digital inspection hold; '
                  f'{flagged} orders flagged for review. No stock has been disposed of.')
    if not completed:
        headline=f'{title} recorded. No internal actions confirmed yet; review the action log.'
    return {'event_id':applied.get('event_id'),'run_id':applied.get('run_id'),
            'kind':kind,'title':title,'headline':headline,'auto_executed':count,
            'completed_changes':changes[:8],'pending':pending,'pending_count':len(pending),
            'next_step':NEXT_STEP.get(kind,'The shift lead should review outstanding tasks and approvals.'),
            'next_destination':'decisions' if pending else 'evidence',
            'next_destination_label':'Open Decision Queue' if pending else 'View open store tasks',
            'plan_version':applied.get('plan_version'),'synthetic':True}
