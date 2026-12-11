"""Persistent sandbox store twin. These are REAL local transactions, NEVER external retail-system writes.

Every effect is attributable to one authorized action. This module intentionally implements
safe coordination changes only: inspection holds, review queues, work orders, tasks, notifications.
It does not dispatch vehicles, transfer/dispose stock, issue refunds, or assess food safety.
"""
import json
import time
from uuid import uuid4
from .store import now


def initial_state():
    return {
        'site': 'Kondapur micro-fulfilment',
        'assets': {
            'CHILL-01': {'name':'Dairy chiller','condition':'operational','inspection':'not_requested'},
            'CHILL-02': {'name':'Backup chiller','condition':'verification_required','inspection':'not_requested'},
        },
        'inventory': {
            'MILK-1L': {'name':'Milk 1 L','on_hand':140,'held':0,'reorder_point':45,'zone':'CHILL-01'},
            'CURD-500': {'name':'Curd 500 g','on_hand':60,'held':0,'reorder_point':22,'zone':'CHILL-01'},
            'BREAD-400': {'name':'Bread 400 g','on_hand':85,'held':0,'reorder_point':25,'zone':'DRY-A'},
            'EGGS-6': {'name':'Eggs (6 pack)','on_hand':72,'held':0,'reorder_point':24,'zone':'SHELF-B'},
            'RICE-5KG': {'name':'Rice 5 kg','on_hand':55,'held':0,'reorder_point':18,'zone':'DRY-B'}
        },
        'staff': {'pickers_scheduled':3,'pickers_reported_absent':0,'cashiers_scheduled':2,'cashiers_reported_absent':0,'coverage':'normal'},
        'inbound': {'DAIRY-07':{'name':'Dairy Supplier','eta_delay_minutes':0,'eta_status':'scheduled'}},
        'nearby_sites': {'HITEC-02': {'name':'HITEC City support hub','dairy_surplus_reported':80,'verified_available':False}},
        'deliveries': {'active_routes':4,'reported_delays_minutes':0,'customer_contact_requests':0},
        'orders': [
            {'id':f'ORD-{i:04d}', 'sku':('MILK-1L' if i%4==0 else 'CURD-500' if i%6==0 else 'BREAD-400' if i%3==0 else 'EGGS-6'),
             'status':('picking' if i%5==0 else 'queued'),'attention':False,'due_in_minutes':12+(i%5)*6}
            for i in range(1,29)
        ] + [
            {'id':'ORD-0029','sku':'BREAD-400','status':'packed','attention':False,
             'due_in_minutes':14,'rider_assigned':False,'wait_minutes':0},
            {'id':'ORD-0030','sku':'MILK-1L','status':'packed','attention':False,
             'due_in_minutes':18,'rider_assigned':False,'wait_minutes':0}],
        'receiving': [],
        'pick_faces':{
            'MILK-1L':{'location':'CHILL-01/A1','face_units':14,'reserve_units':32,'status':'available'},
            'CURD-500':{'location':'CHILL-01/A2','face_units':8,'reserve_units':18,'status':'available'},
            'BREAD-400':{'location':'DRY-A/03','face_units':16,'reserve_units':34,'status':'available'},
            'EGGS-6':{'location':'SHELF-B/02','face_units':12,'reserve_units':24,'status':'available'},
            'RICE-5KG':{'location':'DRY-B/01','face_units':9,'reserve_units':18,'status':'available'}},
        'quality_batches':{
            'BATCH-MILK-DEC':{'sku':'MILK-1L','quantity':18,'days_until_expiry':2,'status':'available','held_qty':0},
            'BATCH-CURD-DEC':{'sku':'CURD-500','quantity':12,'days_until_expiry':1,'status':'available','held_qty':0}},
        'handoff_exceptions':[],'capacity_pressure':[],
        'work_orders': [],'tasks': [],'notifications': [],'observations': [],'decisions': [],
    }

def upgrade_state(s):
    """Add new scenario primitives without clearing previously recorded store activity."""
    template=initial_state()
    for key in ('pick_faces','quality_batches','handoff_exceptions','capacity_pressure'):
        s.setdefault(key,template[key])
    by_id={o.get('id') for o in s.get('orders',[])}
    for o in template['orders']:
        if o['id'] in ('ORD-0029','ORD-0030') and o['id'] not in by_id:
            s.setdefault('orders',[]).append(o)
    return s


class OperationalWorld:
    def __init__(self, store):
        self.store=store
        with store.db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS ops_world(
                  store_id TEXT PRIMARY KEY, value TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS ops_effects(
                  action_id TEXT PRIMARY KEY, happened_at TEXT NOT NULL, effect TEXT NOT NULL
                );
            ''')
            db.execute('INSERT OR IGNORE INTO ops_world(store_id,value,revision) VALUES(?,?,0)',
                       ('KONDAPUR-01',json.dumps(initial_state())))
            columns={row['name'] for row in db.execute('PRAGMA table_info(ops_effects)')}
            for col,typ in [('run_id','TEXT'),('before_state','TEXT'),('undo_expires','REAL'),('undone','INTEGER NOT NULL DEFAULT 0')]:
                if col not in columns:db.execute(f'ALTER TABLE ops_effects ADD COLUMN {col} {typ}')
            row=db.execute('SELECT value FROM ops_world WHERE store_id=?',('KONDAPUR-01',)).fetchone()
            if row:
                existing=json.loads(row['value'])
                upgraded=upgrade_state(existing)
                if upgraded!=existing or json.dumps(upgraded)!=row['value']:
                    db.execute('UPDATE ops_world SET value=? WHERE store_id=?',(json.dumps(upgraded),'KONDAPUR-01'))

    def snapshot(self):
        with self.store.db() as db:
            row=db.execute('SELECT value,revision FROM ops_world WHERE store_id=?',('KONDAPUR-01',)).fetchone()
            s=upgrade_state(json.loads(row['value']));s['revision']=row['revision']
            s['metrics']=self.metrics(s)
            s['recent_effects']=[{'action_id':r['action_id'], 'at':r['happened_at'], **json.loads(r['effect'])}
                for r in db.execute('SELECT * FROM ops_effects ORDER BY happened_at DESC LIMIT 100').fetchall()]
            return s

    @staticmethod
    def metrics(s):
        inv=s['inventory'];orders=s['orders'];staff=s['staff']
        return {
            'held_units':sum(x['held'] for x in inv.values()),
            'available_units':sum(x['on_hand']-x['held'] for x in inv.values()),
            'orders_need_review':sum(bool(o['attention']) for o in orders),
            'open_work_orders':sum(w['status']!='completed' for w in s['work_orders']),
            'open_tasks':sum(t['status']=='open' for t in s['tasks']),
            'internal_notifications':len(s['notifications']),
            'pickers_available':max(0, staff['pickers_scheduled']-staff['pickers_reported_absent']),
            'orders_total':len(orders),
            'receiving_short_units':sum(int(r.get('shortfall',0)) for r in s.get('receiving',[]) if r.get('status')!='resolved'),
            'receiving_open':sum(r.get('status')!='resolved' for r in s.get('receiving',[])),
            'empty_pick_faces':sum(x.get('status')=='reported_empty' for x in s.get('pick_faces',{}).values()),
            'batches_held':sum(x.get('status')=='inspection_hold' for x in s.get('quality_batches',{}).values()),
            'packed_handoff_exceptions':sum(bool(o.get('status')=='packed' and o.get('handoff_review',False)) for o in orders),
            'peak_pressure_reports':len(s.get('capacity_pressure',[])),
        }

    def observe(self, event_id, kind, details):
        """Log a reported event; does not mark equipment verified or perform operational action."""
        with self.store.db() as db:
            row=db.execute('SELECT value,revision FROM ops_world WHERE store_id=?',('KONDAPUR-01',)).fetchone()
            s=json.loads(row['value'])
            s['observations'].append({'event_id':event_id,'kind':kind,'details':details,'at':now(),'verification':'reported_unverified'})
            s['observations']=s['observations'][-40:]
            db.execute('UPDATE ops_world SET value=?,revision=revision+1 WHERE store_id=?',(json.dumps(s),'KONDAPUR-01'))

    def apply(self, action, *, run_id=None, undo_seconds=0):
        """Execute one approved workflow action against sandbox state and atomically log its effect."""
        kind=action['kind'];p=action['payload'];aid=action['id'];changes=[]
        with self.store.db() as db:
            if db.execute('SELECT 1 FROM ops_effects WHERE action_id=?',(aid,)).fetchone():
                raise ValueError('This approved action already changed the store twin')
            row=db.execute('SELECT value FROM ops_world WHERE store_id=?',('KONDAPUR-01',)).fetchone()
            previous_state=row['value'];s=upgrade_state(json.loads(previous_state));t=now()
            def task(label,category='operations',target='store'):
                tid='TASK-'+uuid4().hex[:7].upper()
                s['tasks'].append({'id':tid,'category':category,'target':target,'title':label,'status':'open','created_at':t,'source_action':aid})
                changes.append('Opened task '+tid+': '+label)
            def flag_orders(sku=None,zone=None):
                n=0
                for order in s['orders']:
                    belongs=(sku is None or order['sku']==sku) and (zone is None or s['inventory'][order['sku']]['zone']==zone)
                    if belongs and not order['attention']:
                        order['attention']=True;n+=1
                changes.append(f'Flagged {n} order(s) for human fulfilment review; none cancelled')
            if kind=='receipt_variance':
                expected=p['expected_quantity'];received=p['received_quantity']
                sku=p['sku'];supplier=p['supplier_id']
                if type(expected) is not int or type(received) is not int or not 1<=expected<=5000 or not 0<=received<expected:
                    raise ValueError('Invalid receiving counts')
                if sku not in s['inventory'] or supplier not in s['inbound']:
                    raise ValueError('Unknown receiving entity')
                ref='RCV-'+uuid4().hex[:7].upper()
                s.setdefault('receiving',[]).append({'id':ref,'source_event':p['source_event'],
                    'sku':sku,'supplier_id':supplier,'expected':expected,'counted':received,
                    'shortfall':expected-received,'status':'reported_pending_recount',
                    'created_at':t,'source_action':aid})
                changes.append(f'Recorded receiving variance {ref}: expected {expected}, counted {received}, shortage {expected-received} {sku} units; accepted stock unchanged')
            elif kind=='receipt_recount':
                task('Physically recount inbound '+p['sku']+' units before accepting the receipt','receiving',p['sku'])
                changes.append('Recount requested; reported received quantity remains unverified')
            elif kind=='supplier_followup_draft':
                msg={'id':'NOTE-'+uuid4().hex[:7].upper(),'channel':'internal_receiving',
                     'text':f"Prepare supplier discrepancy follow-up for {p['supplier_id']}: {p['sku']} short by {p['shortfall']} units",
                     'source_action':aid,'created_at':t,'delivery':'internal_draft_only'}
                s['notifications'].append(msg)
                changes.append('Prepared receiving follow-up draft; supplier not contacted')
                task('Receiving lead to review discrepancy and arrange supplier follow-up','replenishment',p['supplier_id'])
            elif kind=='receipt_supervisor_ack':
                receipt=next((r for r in s.get('receiving',[]) if r['source_event']==p.get('source_event')),None)
                if not receipt:raise ValueError('Receiving discrepancy missing: cannot approve without recorded count')
                receipt['status']='supervisor_acknowledged_pending_verification'
                receipt['reviewed_at']=t
                receipt['review_source_action']=aid
                changes.append('Supervisor acknowledged receiving discrepancy; no stock adjustment or supplier contact')
                task('Receiving lead to verify counted quantity and reconcile purchase order','receiving',receipt['sku'])
            elif kind=='pick_face_observation':
                sku=p['sku'];face=s['pick_faces'].get(sku)
                if not face:raise ValueError('Unknown picking face')
                face['status']='reported_empty'
                face['face_units']=0
                face['last_reported_at']=t
                face['source_event']=p.get('source_event')
                changes.append(f'Recorded {sku} pick face as reported empty at {face["location"]}; accepted stock remains unchanged')
            elif kind=='pick_face_replenishment':
                sku=p['sku'];face=s['pick_faces'][sku]
                available=max(0,int(face.get('reserve_units',0)))
                face['verification']='pending_physical_check'
                if available:
                    task(f'Verify {available} reserve units for {sku} and refill {face["location"]} after confirmation','replenishment',sku)
                    changes.append(f'Reserved-location check created for {sku}: {available} recorded reserve units, not physically transferred')
                else:
                    task(f'Escalate {sku} pick-face shortage with no recorded reserve','replenishment',sku)
                    changes.append(f'Escalated {sku}: no eligible reserve units in current store record')
            elif kind=='pick_face_order_review':
                sku=p['sku'];orders=[x for x in s['orders'] if x['sku']==sku and x['status'] in ('queued','picking')]
                for order in orders:order['attention']=True
                changes.append(f'Flagged {len(orders)} queued or picking {sku} orders for item-location review; none cancelled')
                task(f'Picker to verify location and order availability for {sku}','orders',sku)
            elif kind=='pick_face_internal_notice':
                face=s['pick_faces'][p['sku']]
                s['notifications'].append({'id':'NOTE-'+uuid4().hex[:7].upper(),'channel':'internal_replenishment',
                  'text':f'Picker reported {p["sku"]} pick face empty at {face["location"]}; check reserve and count',
                  'delivery':'internal_only','source_action':aid,'created_at':t})
                changes.append('Created internal picking-to-replenishment alert; no external notification sent')
            elif kind=='expiry_batch_hold':
                batch=s['quality_batches'].get(p['batch_id'])
                if not batch or batch['sku']!=p['sku']:raise ValueError('Batch and SKU mismatch')
                qty=int(batch['quantity'])
                inventory=s['inventory'][p['sku']]
                hold=min(qty,max(0,inventory['on_hand']-inventory['held']))
                inventory['held']+=hold
                batch['held_qty']=min(qty,int(batch.get('held_qty',0))+hold)
                batch['status']='inspection_hold';batch['reported_days_until_expiry']=p['days_until_expiry']
                batch['source_event']=p.get('source_event')
                changes.append(f'Placed batch {p["batch_id"]} under digital quality inspection hold; {hold} additional units withheld from picking')
                task(f'Qualified quality checker to inspect expiry/condition for {p["batch_id"]}','quality',p['batch_id'])
            elif kind=='expiry_order_review':
                sku=p['sku']
                potential=[x for x in s['orders'] if x['sku']==sku and x['status'] in ('queued','picking')]
                for order in potential:order['attention']=True
                changes.append(f'Flagged {len(potential)} {sku} orders for potential batch-exposure review; individual batch association unverified')
                task(f'Check pending {sku} orders against eligible batches; do not substitute automatically','orders',sku)
            elif kind=='expiry_rotation_task':
                sku=p['sku']
                task(f'Inspect FEFO rotation for {sku} and recalculate pickable stock after quality review','inventory',sku)
                changes.append('Created FEFO/availability review; no physical stock moved')
            elif kind=='expiry_supervisor_ack':
                batch=s['quality_batches'].get(p['batch_id'])
                if not batch or batch['status']!='inspection_hold':raise ValueError('Quality hold required before acknowledgement')
                batch['supervisor_review']='acknowledged_inspection_pending'
                batch['reviewed_at']=t
                changes.append('Supervisor acknowledged quality inspection ownership; stock remains held and not certified safe')
            elif kind=='rider_wait_record':
                order=next((x for x in s['orders'] if x['id']==p['order_id']),None)
                if not order or order['status']!='packed':raise ValueError('Packed order not found for handoff')
                wait=int(p['wait_minutes'])
                order['wait_minutes']=max(int(order.get('wait_minutes',0)),wait)
                order['handoff_review']=True
                s['handoff_exceptions'].append({'order_id':p['order_id'],'wait_minutes':wait,
                    'status':'reported_pending_dispatch_review','source_event':p.get('source_event'),'created_at':t})
                changes.append(f'Recorded {p["order_id"]} packed and waiting {wait} minutes; rider assignment unverified')
            elif kind=='rider_dispatch_review':
                task(f'Check rider availability and packed-order handoff for {p["order_id"]}','dispatch',p['order_id'])
                changes.append('Opened dispatch desk coordination task; no rider reassigned')
            elif kind=='rider_order_review':
                order=next((x for x in s['orders'] if x['id']==p['order_id']),None)
                if not order:raise ValueError('Order missing for handoff review')
                order['attention']=True
                changes.append(f'Flagged packed order {order["id"]} for delay review; customer ETA unchanged')
            elif kind=='rider_handoff_draft':
                s['notifications'].append({'id':'NOTE-'+uuid4().hex[:7].upper(),'channel':'dispatch_internal',
                    'text':f'Follow up rider handoff for packed {p["order_id"]}; confirm rider availability and ETA',
                    'delivery':'internal_draft_only','source_action':aid,'created_at':t})
                changes.append('Prepared dispatch internal handoff note; no driver or customer contacted')
            elif kind=='rider_supervisor_ack':
                found=next((x for x in reversed(s['handoff_exceptions']) if x['source_event']==p.get('source_event')),None)
                if not found:raise ValueError('Handoff exception must be recorded before acknowledgement')
                found['status']='supervisor_acknowledged_dispatch_pending'
                found['reviewed_at']=t
                changes.append('Supervisor acknowledged the rider handoff exception; no assignment or delivery promise changed')
            elif kind=='capacity_pressure_record':
                staff=s['staff'];available=max(0,int(staff.get('pickers_scheduled',0))-int(staff.get('pickers_reported_absent',0)))
                extra=int(p['affected_orders'])
                if extra<=0:raise ValueError('Invalid peak-demand report')
                queued=sum(o['status'] in ('queued','picking') for o in s['orders'])
                s['capacity_pressure'].append({'source_event':p.get('source_event'),
                     'reported_extra_orders':extra,'pickers_available':available,
                     'existing_open_orders':queued,'created_at':t,'status':'capacity_review_open'})
                changes.append(f'Workforce capacity report: {extra} additional orders reported, {available} available pickers, {queued} recorded open orders')
                task('Shift lead to compare reported surge with picker and packer capacity','workforce','picking')
            elif kind=='capacity_order_review':
                affected=sorted((o for o in s['orders'] if o['status'] in ('queued','picking')),
                                key=lambda x:(x.get('due_in_minutes',999),x['id']))
                n=0
                for order in affected:
                    if order.get('due_in_minutes',999)<=24 and not order['attention']:
                        order['attention']=True;n+=1
                changes.append(f'Flagged {n} time-sensitive queued/picking orders for capacity review; no delivery promises changed')
                task('Review urgent pick-and-pack queue during reported staffing shortage','orders','peak_queue')
            elif kind=='ticket':
                wid='WO-'+uuid4().hex[:7].upper()
                s['work_orders'].append({'id':wid,'title':action['title'],'status':'open','asset':p.get('asset'),
                                        'event':p.get('source_event'),'created_at':t,'source_action':aid})
                changes.append('Created internal work order '+wid)
            elif kind=='inventory_hold':
                asset=p.get('asset','CHILL-01');n=0
                for sku,entry in s['inventory'].items():
                    if entry['zone']==asset:
                        diff=entry['on_hand']-entry['held'];entry['held']=entry['on_hand'];n+=max(0,diff)
                s['assets'][asset]['inspection']='requested';
                changes.append(f'Placed {n} additional physical-stock units on digital inspection hold in workspace records')
                task('Qualified staff to check temperatures and follow site food-safety procedure','quality',asset)
            elif kind in ('order_review','order_exception','quality_review'):
                flag_orders(sku=p.get('sku'),zone=p.get('asset'))
                task(action['title'],'orders',p.get('sku') or p.get('asset') or 'orders')
            elif kind in ('staffing_review','coverage_review'):
                role=p.get('role','picker')
                if role=='picker':s['staff']['pickers_reported_absent']=min(s['staff']['pickers_scheduled'],s['staff']['pickers_reported_absent']+1)
                elif role=='cashier':s['staff']['cashiers_reported_absent']=min(s['staff']['cashiers_scheduled'],s['staff']['cashiers_reported_absent']+1)
                s['staff']['coverage']='review_required'
                changes.append('Updated shift coverage records; no employee reassigned')
                task(action['title'],'staffing',role)
            elif kind in ('stock_review','replenishment_review'):
                supplier=p.get('supplier_id')
                if supplier in s['inbound']:
                    s['inbound'][supplier]['eta_delay_minutes']=p.get('delay_minutes',0)
                    s['inbound'][supplier]['eta_status']='reported_pending_supplier_confirmation'
                    changes.append('Updated *reported* supplier ETA in workspace records; not confirmed by supplier')
                task(action['title'],'replenishment',supplier or p.get('sku','inventory'))
            elif kind=='cycle_count':
                sku=p.get('sku','MILK-1L')
                task('Count '+sku+' on shelf and reconcile with recorded inventory','inventory',sku)
                changes.append('Opened cycle-count task; book stock unchanged until count verified')
            elif kind in ('dispatch_review','route_review'):
                delay=int(p.get('delay_minutes',0))
                s['deliveries']['reported_delays_minutes']=max(s['deliveries']['reported_delays_minutes'],delay)
                changes.append('Updated reported route disruption; no driver rerouted or customer notified')
                task(action['title'],'dispatch',p.get('route_id','ROUTE-02'))
            elif kind=='workload_review':
                task(action['title'],'workforce','picking')
                changes.append('Created peak-demand triage work; no shifts changed')
            elif kind=='safety_review':
                task(action['title'],'safety',p.get('zone','AISLE-03'))
                changes.append('Safety inspection requested; no automatic clearance or equipment operation')
            elif kind=='power_review':
                task(action['title'],'facilities','power_supply')
                changes.append('Facilities check queued; power system not remotely controlled')
            elif kind in ('cross_event_review','continuity_review'):
                task(action['title'],'incident_command','store')
                changes.append('Opened cross-event continuity case for supervisor; no automatic mitigation')
            elif kind=='chat':
                msg={'id':'NOTE-'+uuid4().hex[:7].upper(),'channel':'sandbox_inbox',
                     'text':p.get('text',action['title']),'source_action':aid,'created_at':t,'delivery':'local_only'}
                s['notifications'].append(msg)
                changes.append('Added message to INTERNAL demonstration inbox (not sent to Google Chat)')
            elif kind=='picking_priority_override':
                limit=p.get('max_orders',5)
                if type(limit) is not int or not 1<=limit<=5:
                    raise ValueError('Invalid picking priority limit')
                eligible=sorted((order for order in s['orders']
                                 if order.get('status')=='queued' and not order.get('attention')
                                 and order.get('priority')!='expedite'),
                                key=lambda order:(order.get('due_in_minutes',999),order['id']))
                selected=eligible[:limit]
                for order in selected:
                    order['priority']='expedite'
                    order['priority_source']=aid
                changes.append(f'Supervisor approved expedited picking priority for {len(selected)} queued workspace orders; customer delivery promises unchanged')
                task('Shift lead to monitor the authorised priority queue','workforce','picking')
            elif kind=='internal_priority':
                task('Review internal order picking priority; do not change customer promises','picking_priority','orders')
                changes.append('Internal picking priority review opened; existing customer order promises unchanged')
            elif kind=='stock_transfer':
                task('Validate possible transfer from '+str(p.get('source_store'))+'; verify chilled transport first','transfer',p.get('source_store'))
                changes.append('Opened transfer feasibility review ONLY; no stock moved or contact sent')
            elif kind=='customer_message':
                task('Review proposed customer ETA message; confirm verified ETA before sending','customer_comms',p.get('order_id'))
                changes.append('Draft customer-message approval created; no messages sent')
            elif kind=='call':
                task('Contact technician and verify acknowledgement','contact',p.get('recipient','tech'))
                changes.append('Created contact request; no telephone call placed')
            else:
                raise ValueError('No sandbox handler for '+kind)
            effect={'kind':kind,'changes':changes,'source_action':aid,'at':t}
            db.execute('UPDATE ops_world SET value=?,revision=revision+1 WHERE store_id=?',(json.dumps(s),'KONDAPUR-01'))
            db.execute('''INSERT INTO ops_effects(action_id,happened_at,effect,run_id,before_state,undo_expires)
                          VALUES(?,?,?,?,?,?)''', (aid,t,json.dumps(effect),run_id,previous_state,
                                                    time.time()+undo_seconds if undo_seconds else None))
            self.store.audit(db,'ops.sandbox_effect',aid,'; '.join(changes)[:420])
            return effect

    def undo_run(self, run_id: str):
        """Undo newest consecutive local changes for a single intake within the visible window.

        Never undoes external actions; never overwrites later changes from another run.
        """
        with self.store.db() as db:
            rows=db.execute('SELECT * FROM ops_effects WHERE run_id=? AND undone=0 ORDER BY rowid DESC',(run_id,)).fetchall()
            if not rows:raise ValueError('No reversible internal effects for this run')
            if any(not r['before_state'] or not r['undo_expires'] or time.time()>r['undo_expires'] for r in rows):
                raise ValueError('Undo window has expired')
            active=db.execute('SELECT action_id,run_id FROM ops_effects WHERE undone=0 ORDER BY rowid DESC LIMIT ?', (len(rows),)).fetchall()
            if [a['action_id'] for a in active] != [r['action_id'] for r in rows]:
                raise ValueError('Later operations exist; manual reconciliation required')
            before=rows[-1]['before_state']
            db.execute('UPDATE ops_world SET value=?,revision=revision+1 WHERE store_id=?',(before,'KONDAPUR-01'))
            for r in rows:
                db.execute('UPDATE ops_effects SET undone=1 WHERE action_id=?',(r['action_id'],))
                db.execute('UPDATE actions SET status=?,outcome=? WHERE id=?',
                           ('undone',json.dumps({'undo':'operator correction','run_id':run_id}),r['action_id']))
                self.store.audit(db,'ops.undo',r['action_id'],'Reversible internal workspace state restored, no external effect')
        return {'run_id':run_id,'undone_actions':[r['action_id'] for r in rows]}
