"""Grounded next-step summary from verified, policy-controlled LifeSync actions."""
EVENTS={'cold_chain':'Refrigeration fault','staff_absence':'Staff absence',
'supplier_delay':'Supplier delay','demand_spike':'Demand surge',
'stock_mismatch':'Stock mismatch','courier_delay':'Courier delay',
'power_outage':'Power interruption','customer_complaint':'Quality complaint',
'safety_hazard':'Safety hazard','receiving_shortage':'Receiving shortage',
'pick_face_empty':'Empty picking shelf','near_expiry_batch':'Near-expiry batch',
'rider_handoff_delay':'Rider handoff delay','peak_staff_gap':'Staffing shortage during peak demand'}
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
'receiving_shortage':'Receiving variance is recorded. The receiving team must recount the shipment. The supervisor should review the acknowledgement before inventory acceptance or contacting the supplier.',
'pick_face_empty':'Picker should verify the reserve bin and the reported shelf count before stock is moved; flagged orders need review.',
'near_expiry_batch':'Quality must inspect the batch and verify dates. Do not release or dispose of held stock without qualified sign-off.',
'rider_handoff_delay':'Dispatch must check rider availability and complete the packed-order handoff. Customer promises remain unchanged.',
'peak_staff_gap':'Shift lead should review workload and eligible queued orders, then authorize any change to picking priority.'}

def build_voice_outcome(event,applied):
    """Only claim actions that the orchestrator actually committed."""
    state=applied.get('state') or {}
    operations=state.get('operations') or {}
    metrics=operations.get('metrics') or {}
    completed=set(applied.get('auto_executed') or [])
    effects=[row for row in operations.get('recent_effects',[]) if row.get('action_id') in completed]
    changes=[change for row in effects for change in (row.get('changes') or [])]
    approval_kinds={'call','customer_message','stock_transfer','external_chat','supplier_contact',
                    'substitution','servicenow_ticket','picking_priority_override','receipt_supervisor_ack',
                    'expiry_supervisor_ack','rider_supervisor_ack'}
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
    if kind=='pick_face_empty':
        face=(operations.get('pick_faces') or {}).get(getattr(event,'sku',None),{})
        headline=f'Empty picking shelf reported for {event.sku}. The shelf location is flagged, {face.get("reserve_units",0)} reserve units are listed for verification, and dependent orders have been queued for review.'
    if kind=='near_expiry_batch':
        batch=(operations.get('quality_batches') or {}).get(getattr(event,'batch_id',None),{})
        headline=f'Batch {event.batch_id} was flagged for quality inspection. {batch.get("held_qty",0)} units are on a recorded digital batch hold; physical inspection and release remain with qualified staff.'
    if kind=='rider_handoff_delay':
        headline=f'Packed order {event.order_id} has a reported rider wait of {event.wait_minutes} minutes. Dispatch review and a handoff follow-up were recorded. No rider was assigned or customer contacted.'
    if kind=='peak_staff_gap':
        staff=operations.get('staff') or {}
        available=max(0,staff.get('pickers_scheduled',0)-staff.get('pickers_reported_absent',0))
        headline=f'{event.affected_orders} additional orders reported while a picker is unavailable; {available} pickers remain on the recorded shift roster. Order and staffing reviews were opened.'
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
