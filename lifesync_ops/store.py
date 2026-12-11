"""SQLite event ledger. All mutations use a transaction; executed actions remain auditable."""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

class Store:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.init()

    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    def init(self):
        with self.db() as c:
            c.executescript('''
                CREATE TABLE IF NOT EXISTS events (
                  id TEXT PRIMARY KEY, store_id TEXT NOT NULL, kind TEXT NOT NULL,
                  details TEXT NOT NULL, source TEXT NOT NULL, recorded_at TEXT NOT NULL,
                  active INTEGER DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS actions (
                  id TEXT PRIMARY KEY, store_id TEXT NOT NULL, version INTEGER NOT NULL,
                  event_key TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
                  reason TEXT NOT NULL, risk TEXT NOT NULL, payload TEXT NOT NULL,
                  status TEXT NOT NULL, outcome TEXT, approved_at TEXT, approved_by TEXT,
                  created_at TEXT NOT NULL, UNIQUE(store_id,version,event_key)
                );
                CREATE TABLE IF NOT EXISTS metadata (store_id TEXT PRIMARY KEY, version INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS audit (
                  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,
                  event TEXT NOT NULL, subject TEXT NOT NULL, detail TEXT NOT NULL
                );
                INSERT OR IGNORE INTO metadata(store_id,version) VALUES ('KONDAPUR-01',0);
            ''')

    def audit(self, c, event, subject, detail):
        c.execute("INSERT INTO audit(at,event,subject,detail) VALUES(?,?,?,?)", (now(), event, subject, detail))

    def version(self, store_id="KONDAPUR-01"):
        with self.db() as c:
            row = c.execute("SELECT version FROM metadata WHERE store_id=?", (store_id,)).fetchone()
            if row is None: raise ValueError("Unknown store")
            return row["version"]

    def events(self, store_id="KONDAPUR-01", active_only=False):
        sql = "SELECT * FROM events WHERE store_id=?" + (" AND active=1" if active_only else "") + " ORDER BY recorded_at,id"
        with self.db() as c:
            return [dict(row) | {"details": json.loads(row["details"])} for row in c.execute(sql, (store_id,)).fetchall()]

    def add_event(self, store_id, kind, details, source):
        event_id = "evt_" + uuid4().hex[:12]
        with self.db() as c:
            c.execute("INSERT INTO events(id,store_id,kind,details,source,recorded_at) VALUES(?,?,?,?,?,?)",
                      (event_id,store_id,kind,json.dumps(details),source,now()))
            c.execute("UPDATE metadata SET version=version+1 WHERE store_id=?", (store_id,))
            v = c.execute("SELECT version FROM metadata WHERE store_id=?", (store_id,)).fetchone()[0]
            c.execute("UPDATE actions SET status='superseded', outcome='New operational context: action must be replanned' WHERE store_id=? AND status='proposed'", (store_id,))
            self.audit(c,"event.recorded",event_id,f"{kind} ({source}); version {v}")
        return event_id

    def deactivate(self, event_id):
        with self.db() as c:
            row = c.execute("SELECT store_id,active FROM events WHERE id=?", (event_id,)).fetchone()
            if row is None: raise ValueError("Event not found")
            if not row["active"]: raise ValueError("Event already resolved")
            c.execute("UPDATE events SET active=0 WHERE id=?", (event_id,))
            c.execute("UPDATE metadata SET version=version+1 WHERE store_id=?", (row["store_id"],))
            c.execute("UPDATE actions SET status='superseded', outcome='Event resolved: reapproval required' WHERE store_id=? AND status='proposed'", (row["store_id"],))
            self.audit(c,"event.resolved",event_id,"Supervisor resolved event; previously executed operations are NOT reversed automatically")
        return row["store_id"]

    def insert_actions(self, store_id, version, actions):
        with self.db() as c:
            for a in actions:
                c.execute("""INSERT OR IGNORE INTO actions
                   (id,store_id,version,event_key,kind,title,reason,risk,payload,status,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                   ("act_"+uuid4().hex[:12],store_id,version,a["event_key"],a["kind"],a["title"],a["reason"],a["risk"],json.dumps(a["payload"]),"proposed",now()))
            self.audit(c,"plan.created",store_id,f"version={version}, proposals={len(actions)}")

    def actions(self, store_id="KONDAPUR-01", current_only=False):
        sql = "SELECT * FROM actions WHERE store_id=?"
        args = [store_id]
        if current_only:
            sql += " AND version=?";args.append(self.version(store_id))
        sql += " ORDER BY created_at,id"
        with self.db() as c:
            return [self._parse(row) for row in c.execute(sql,args).fetchall()]

    @staticmethod
    def _parse(row):
        if row is None:return None
        d = dict(row)
        d["payload"] = json.loads(d["payload"])
        d["outcome"] = json.loads(d["outcome"]) if d["outcome"] and d["outcome"].startswith("{") else d["outcome"]
        return d

    def action(self, id):
        with self.db() as c:return self._parse(c.execute("SELECT * FROM actions WHERE id=?",(id,)).fetchone())

    def previous_done(self, store_id):
        with self.db() as c:
            return set(row[0] for row in c.execute("SELECT event_key FROM actions WHERE store_id=? AND status IN ('executed_demo','executed_real','awaiting_confirmation','confirmed','declined')", (store_id,)).fetchall())

    def reserve(self, id, by):
        """Exactly-once reservation prevents repeated external calls on double click."""
        with self.db() as c:
            action = c.execute("SELECT * FROM actions WHERE id=?",(id,)).fetchone()
            if not action: raise ValueError("Unknown action")
            v = c.execute("SELECT version FROM metadata WHERE store_id=?",(action["store_id"],)).fetchone()[0]
            if action["version"] != v: raise ValueError("Stale plan: re-evaluate before approving")
            if action["status"]!="proposed":raise ValueError("This action has already been handled")
            updated = c.execute("UPDATE actions SET status='executing',approved_by=?,approved_at=? WHERE id=? AND status='proposed'", (by,now(),id)).rowcount
            if not updated: raise ValueError("Already reserved")
            self.audit(c,"action.approved",id,f"by={by}, version={v}")
        return self.action(id)

    def reserve_system(self, id, tier):
        """Only reversible local tier-0/1 actions may bypass a human approval token."""
        if tier not in (0,1): raise ValueError('System is not authorized for this tier')
        from .agents import PolicyGuardian
        guardian=PolicyGuardian()
        with self.db() as c:
            row=c.execute('SELECT * FROM actions WHERE id=?',(id,)).fetchone()
            if not row: raise ValueError('Unknown action')
            from .operations import initial_state
            base=initial_state()
            context={'assets':base['assets'],'inventory':base['inventory'],'inbound':base['inbound'],
                     'pick_faces':base['pick_faces'],'quality_batches':base['quality_batches'],'orders':base['orders']}
            obj=self._parse(row)
            if guardian.check(obj,context,external=False)!=tier:
                raise ValueError('Policy rejected system action')
            current=c.execute('SELECT version FROM metadata WHERE store_id=?',(row['store_id'],)).fetchone()[0]
            if current!=row['version'] or row['status']!='proposed':
                raise ValueError('Stale or already handled action')
            c.execute('UPDATE actions SET status=?,approved_by=?,approved_at=? WHERE id=? AND status=?',
                      ('executing','Policy Guardian',now(),id,'proposed'))
            self.audit(c,'action.system_approved',id,f'tier={tier}, internal sandbox only')
        return self.action(id)

    def finish(self, id, status, outcome):
        if status not in {'executed_real','executed_demo','failed','awaiting_confirmation'}:
            raise ValueError("Unexpected status")
        with self.db() as c:
            row = c.execute("SELECT status FROM actions WHERE id=?",(id,)).fetchone()
            if not row or row["status"] != 'executing':raise ValueError("Action is not executing")
            c.execute("UPDATE actions SET status=?,outcome=? WHERE id=?",(status,json.dumps(outcome),id))
            self.audit(c,"action."+status,id,json.dumps(outcome)[:300])

    def confirm(self,id,status,source):
        if status not in ('confirmed','declined'):
            raise ValueError("Unknown confirmation")
        with self.db() as c:
            row = c.execute("SELECT status FROM actions WHERE id=?",(id,)).fetchone()
            if not row or row[0] not in ('awaiting_confirmation',):raise ValueError("Action is not awaiting confirmation")
            c.execute("UPDATE actions SET status=?,outcome=? WHERE id=?",(status,json.dumps({"confirmation":status,"source":source}),id))
            self.audit(c,"action."+status,id,source)

    def audit_log(self,limit=100):
        with self.db() as c:
            return [dict(row) for row in c.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?",(limit,)).fetchall()]

    def dismiss_event_after_undo(self, event_id):
        """Correct a recent machine-interpreted report without claiming a supervisor resolved it."""
        with self.db() as c:
            row=c.execute('SELECT store_id,active FROM events WHERE id=?',(event_id,)).fetchone()
            if not row or not row['active']:raise ValueError('Event no longer active')
            c.execute('UPDATE events SET active=0 WHERE id=?',(event_id,))
            c.execute('UPDATE metadata SET version=version+1 WHERE store_id=?',(row['store_id'],))
            c.execute('UPDATE actions SET status=? WHERE store_id=? AND status=?',('superseded',row['store_id'],'proposed'))
            self.audit(c,'event.corrected',event_id,'Operator corrected report within undo window')
        return row['store_id']

    def reset_demo(self):
        """Explicit supervisor action: clear synthetic store pilot state, never real integrations."""
        from .operations import initial_state
        with self.db() as c:
            c.execute('DELETE FROM events')
            c.execute('DELETE FROM actions')
            c.execute('DELETE FROM audit')
            c.execute('DELETE FROM ops_effects')
            c.execute('DELETE FROM agent_trace')
            c.execute('UPDATE metadata SET version=0 WHERE store_id=?',('KONDAPUR-01',))
            c.execute('UPDATE ops_world SET value=?, revision=0 WHERE store_id=?',
                      (json.dumps(initial_state()),'KONDAPUR-01'))
            self.audit(c,'demo.reset','KONDAPUR-01','Supervisor reset the SYNTHETIC store scenario')
