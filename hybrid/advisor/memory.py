"""Persistent observational experience, not model-weight training or causal labels."""
import json,sqlite3,re,hashlib
from contextlib import contextmanager
from pathlib import Path
from advisor.learning import grade, feedback, action_evidence

class ExperienceStore:
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as c:
            # One small local writer, short reads: rollback journal avoids
            # foreign-owner WAL/SHM sidecars created by diagnostic readers.
            c.execute("PRAGMA journal_mode=DELETE")
            c.execute("""CREATE TABLE IF NOT EXISTS cases (
                run TEXT, seq INTEGER, turn INTEGER, reason TEXT, level TEXT,
                hp INTEGER, max_hp INTEGER, context TEXT, recommendation TEXT,
                reply_status TEXT, action TEXT, next_obs TEXT, later_obs TEXT,
                terminal TEXT, PRIMARY KEY(run,seq))""")
            cols={r[1] for r in c.execute("PRAGMA table_info(cases)")}
            if "lua_status" not in cols: c.execute("ALTER TABLE cases ADD COLUMN lua_status TEXT")
            if "request_status" not in cols: c.execute("ALTER TABLE cases ADD COLUMN request_status TEXT")
            for name,kind in (("candidates","TEXT"),("actual_candidate","INTEGER"),
                              ("action_source","TEXT"),("action_status","TEXT"),
                              ("visible_enemies","INTEGER"),("outcome_turn","INTEGER"),("recommendation_source","TEXT")):
                if name not in cols: c.execute(f"ALTER TABLE cases ADD COLUMN {name} {kind}")
            c.execute("CREATE INDEX IF NOT EXISTS cases_learning ON cases(reason,action_status,turn)")
            c.execute("CREATE TABLE IF NOT EXISTS audit_offsets (filename TEXT PRIMARY KEY, offset INTEGER NOT NULL)")
            c.execute("CREATE TABLE IF NOT EXISTS deaths (id TEXT PRIMARY KEY, level TEXT, killer TEXT, data TEXT)")
            c.execute("CREATE TABLE IF NOT EXISTS preparation (run TEXT, turn INTEGER, kind TEXT, result TEXT, before INTEGER, after INTEGER, PRIMARY KEY(run,turn,kind))")
    def import_deaths(self, path):
        path=Path(path)
        if not path.is_file(): return 0
        # Local native xlog only; no invented counterfactual or model label.
        with path.open("rb") as f:
            if path.stat().st_size>8_000_000: return 0
            lines=f.read().splitlines()
        count=0
        with self.connect() as c:
            for raw in lines:
                fields=dict(part.split("=",1) for part in re.split(r"(?<!:):(?!:)",raw.decode(errors="replace")) if "=" in part)
                try:
                    if fields.get("v")!="0.35.0" or int(fields.get("hp","1"))>0 or not fields.get("end") or fields.get("ktyp") in ("quit","leav","win",None):continue
                except ValueError:continue
                data={k:fields[k].replace("::",":")[:160] for k in ("place","xl","hp","mhp","ac","ev","sh","status","turn","killer","ikiller","ktyp","dam","tdam") if k in fields}
                cur=c.execute("INSERT OR IGNORE INTO deaths VALUES (?,?,?,?)",(hashlib.sha256(raw).hexdigest(),data.get("place"),data.get("killer"),json.dumps(data)))
                count+=cur.rowcount
        return count
    def relevant_deaths(self,request,limit=2):
        names={e.get("name","").casefold() for e in request.context.get("enemies",[]) if isinstance(e,dict)} if request.context else set()
        if not names:return []
        with self.connect() as c:
            rows=c.execute("SELECT data FROM deaths ORDER BY rowid DESC LIMIT 500").fetchall()
        found=[]
        for (raw,) in rows:
            data=json.loads(raw)
            text=(data.get("killer","")+" "+data.get("ikiller","")).casefold()
            if any(name and name in text for name in names):found.append(data)
            if len(found)>=limit:break
        return found
    @contextmanager
    def connect(self):
        c=sqlite3.connect(self.path,timeout=2)
        try:
            with c: yield c
        finally: c.close()
    def record(self,event,run,fields):
        with self.connect() as c:
            self._record(c,event,run,fields)
    def import_audits(self,logdir):
        """Reconcile append-only native audit logs; idempotent, including interrupted DB writes."""
        imported=0
        for path in sorted(Path(logdir).glob("advice-*.jsonl")):
            if not path.is_file() or path.is_symlink() or path.stat().st_size>20_000_000: continue
            with self.connect() as c, path.open("rb") as f:
                row=c.execute("SELECT offset FROM audit_offsets WHERE filename=?",(path.name,)).fetchone()
                offset=row[0] if row and row[0]<=path.stat().st_size else 0
                f.seek(offset)
                while True:
                    line=f.readline()
                    if not line or not line.endswith(b"\n"):break
                    try:
                        entry=json.loads(line)
                        event=entry.get("event")
                        run=entry.get("run")
                        if event in ("request","reply","lua_status","action","observation","outcome","preparation") and isinstance(run,str) and re.fullmatch(r"[a-f0-9]{16}",run):
                            self._record(c,event,run,entry);imported+=1
                    except (ValueError,TypeError,KeyError,AttributeError): pass
                    offset=f.tell()
                c.execute("INSERT INTO audit_offsets VALUES (?,?) ON CONFLICT(filename) DO UPDATE SET offset=excluded.offset",(path.name,offset))
        return imported
    @staticmethod
    def _record(c,event,run,fields):
        seq=fields.get("seq")
        if event=="request":
            c.execute("INSERT OR IGNORE INTO cases(run,seq,turn,reason,level,hp,max_hp,context,request_status) VALUES (?,?,?,?,?,?,?,?,?)",
                (run,seq,fields["turn"],fields["reason"],fields.get("level"),fields["hp"],fields["max_hp"],json.dumps(fields.get("context") or {}),fields.get("status")))
            c.execute("UPDATE cases SET candidates=COALESCE(candidates,?),visible_enemies=COALESCE(visible_enemies,?) WHERE run=? AND seq=?",
                      (json.dumps(fields.get("candidates") or []),fields.get("visible_enemies"),run,seq))
        elif event=="reply":
            c.execute("UPDATE cases SET recommendation=?,reply_status=?,recommendation_source=? WHERE run=? AND seq=?",(fields.get("recommendation"),fields.get("status"),(fields.get("advice") or {}).get("decision_source","qwen"),run,seq))
        elif event=="lua_status":
            c.execute("UPDATE cases SET lua_status=? WHERE run=? AND seq=?",(fields.get("status"),run,seq))
        elif event=="action":
            if fields.get("action_status") in ("queued","rejected"):
                c.execute("UPDATE cases SET action=?,actual_candidate=?,action_source=?,action_status=? WHERE run=? AND seq=? AND turn=?",
                          (fields["plan"],fields.get("actual_candidate"),fields.get("action_source"),fields["action_status"],run,seq,fields["turn"]))
            else:
                c.execute("UPDATE cases SET action=COALESCE(action,?) WHERE run=? AND seq=?",(fields["plan"],run,seq))
        elif event=="observation":
            col="later_obs" if fields["phase"]=="later" else "next_obs"
            c.execute(f"UPDATE cases SET {col}=? WHERE run=? AND seq=?",(json.dumps(fields),run,seq))
        elif event=="preparation":
            turn,kind,result,before,after=(fields.get(k) for k in ("turn","kind","result","before","after"))
            if type(turn) is int and turn>=0 and kind in ("discover","discover_potion","read") and result in ("queued","rejected") and all(type(n) is int and 0<=n<=4 for n in (before,after)):
                c.execute("INSERT OR REPLACE INTO preparation VALUES (?,?,?,?,?,?)",(run,turn,kind,result,before,after))
        elif event=="outcome":
            c.execute("UPDATE cases SET terminal=?,outcome_turn=? WHERE run=? AND turn BETWEEN ? AND ?",
                (fields["outcome"],fields["turn"],run,max(0,fields["turn"]-12),fields["turn"]))
    def relevant(self,request,limit=3):
        names={e.get("name","").casefold() for e in request.context.get("enemies",[]) if isinstance(e,dict)} if request.context else set()
        with self.connect() as c:
            rows=c.execute("SELECT reason,level,hp,max_hp,context,recommendation,action,next_obs,later_obs,terminal,lua_status,reply_status FROM cases WHERE action_status IS NULL AND action IS NOT NULL AND (next_obs IS NOT NULL OR terminal='death') ORDER BY rowid DESC LIMIT 800").fetchall()
        found=[]
        for reason,level,hp,maximum,context,advice,action,nxt,later,end,lua_status,reply_status in rows:
            ctx=json.loads(context);prev={e.get("name","").casefold() for e in ctx.get("enemies",[]) if isinstance(e,dict)}
            overlap=names & prev
            if reason!=request.reason and not overlap:continue
            score=len(overlap)*4+(reason==request.reason)*2+(str(level).split(":")[0]==str(request.level).split(":")[0])-abs(hp/maximum-request.hp/request.max_hp)
            found.append((score,dict(enemy_overlap=sorted(overlap),reason=reason,initial_hp=hp,max_hp=maximum,recommended=advice,actual=action,lua_status=lua_status,reply_status=reply_status,next=json.loads(nxt) if nxt else None,later=json.loads(later) if later else None,terminal=end)))
        found.sort(key=lambda i:i[0],reverse=True)
        return [case for _,case in found[:limit]]

    def _learning_rows(self,reason=None,limit=None):
        with self.connect() as c:
            c.row_factory=sqlite3.Row
            query="SELECT * FROM cases WHERE action_status='queued' AND actual_candidate>0 AND ((next_obs IS NOT NULL AND later_obs IS NOT NULL) OR terminal='death')"
            args=[]
            if reason is not None:
                query+=" AND reason=?";args.append(reason)
            query+=" ORDER BY rowid DESC"
            if limit is not None: query+=" LIMIT ?";args.append(limit)
            return c.execute(query,args).fetchall()
    def learning_stats(self):
        counts={"measured":0,"safer":0,"worse":0,"mixed":0}
        for row in self._learning_rows():
            evidence=grade(row)
            if evidence:
                counts["measured"]+=1
                counts[evidence["outcome"]]+=1
        with self.connect() as c:
            counts["historical"]=c.execute("SELECT COUNT(*) FROM cases WHERE action_status IS NULL").fetchone()[0]
            counts["preparation"]=c.execute("SELECT COUNT(*) FROM preparation WHERE result='queued'").fetchone()[0]
            counts["preparation_gains"]=c.execute("SELECT COUNT(*) FROM preparation WHERE result='queued' AND after>before").fetchone()[0]
        return counts
    def learned_feedback(self,request):
        return feedback(request,self._learning_rows(request.reason,1200))

    def action_evidence(self,request):
        return action_evidence(request,self._learning_rows(request.reason,3000))
