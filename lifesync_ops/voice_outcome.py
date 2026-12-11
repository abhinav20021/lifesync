"""Grounded next-step summary from verified, policy-controlled LifeSync actions."""
EVENTS={'cold_chain':'Refrigeration fault','staff_absence':'Staff absence',
'supplier_delay':'Supplier delay','demand_spike':'Demand surge',
'stock_mismatch':'Stock mismatch','courier_delay':'Courier delay',
'power_outage':'Power interruption','customer_complaint':'Quality complaint',
'safety_hazard':'Safety hazard'}
NEXT_STEP={
'cold_chain':'Qualified staff should inspect the chiller and affected dairy stock. Supervisor must review technician contact before anyone is called.',
'staff_absence':'The shift lead should check coverage and approve any staff reassignment.',
'supplier_delay':'Receiving should confirm the revised supplier ETA before changing delivery promises.',
'demand_spike':'The shift lead should review picking capacity and prioritize orders under approved policy.',
'stock_mismatch':'A worker should physically count the stock before updating inventory quantities.',
'courier_delay':'Dispatch should validate the delay before contacting customers or changing delivery promises.',
'power_outage':'Facilities should verify backup power and equipment condition.',
'customer_complaint':'The quality lead should review the affected item and order.',
'safety_hazard':'The supervisor should secure the area and arrange a qualified safety check.'}

def build_voice_outcome(event,applied):
    """Only claim actions that the orchestrator actually committed."""
    state=applied.get('state') or {}
    operations=state.get('operations') or {}
    metrics=operations.get('metrics') or {}
    completed=set(applied.get('auto_executed') or [])
    effects=[row for row in operations.get('recent_effects',[]) if row.get('action_id') in completed]
    changes=[change for row in effects for change in (row.get('changes') or [])]
    pending=[a.get('title','Supervisor review') for a in state.get('proposals',[])
             if a.get('status')=='proposed' and a.get('kind') in ('call','customer_message','stock_transfer','chat')][:4]
    kind=event.kind
    asset=getattr(event,'equipment_id',None)
    title=EVENTS.get(kind,'Store disruption')+(f' — {asset}' if asset else '')
    count=len(completed)
    headline=f'{title} recorded. {count} internal sandbox action'+('s' if count!=1 else '')+' completed.'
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
            'plan_version':applied.get('plan_version'),'synthetic':True}
