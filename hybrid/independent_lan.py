"""Read-only spectator relay plus bounded, authorized cockpit controls."""
import asyncio
import importlib.util
import json
import os
import secrets
import time
from independent_control import backup_latest, highest_backup, queue_command
from pathlib import Path
import sys
from tornado import web,httpserver

ROOT=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location("mila_readonly_relay",ROOT/"independent_relay.py")
relay=importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)
relay.PORT=8085
relay.UPSTREAM="127.0.0.1:8083"
relay.PLAYER="MilaNext"
GAME=ROOT/"runtime-independent-web"
CONTROL_KEY=secrets.token_urlsafe(24)

def authorized(request):
    if not relay.permitted(request): return False
    if request.remote_ip==relay.ADDR: return True
    token=request.headers.get("Authorization","")
    return secrets.compare_digest(token.encode(),("Bearer "+CONTROL_KEY).encode())

def read_status():
    try:
        obj=json.loads((ROOT/"logs/independent/status.json").read_text())
        return obj if isinstance(obj,dict) else {}
    except (OSError,ValueError): return {}

def live_data():
    logs=ROOT/"logs/independent"
    status=read_status()
    files=list(logs.glob("launcher-*.log"))
    run=status.get("run","")
    filename=logs/f"launcher-{run}.log" if isinstance(run,str) and len(run)==16 and all(c in "0123456789abcdef" for c in run) else None
    if filename is None or not filename.is_file():
        filename=max(files,key=lambda x:x.stat().st_mtime) if files else None
    data=""
    if filename is not None:
        try:
            with filename.open("rb") as f:
                f.seek(max(0,filename.stat().st_size-32768))
                data=f.read(32768).decode(errors="replace")
        except OSError: pass
    neural={}
    for key,name in (("job","status.json"),("readiness","readiness.json")):
        try:
            obj=json.loads((ROOT/"experience/selflearn"/name).read_text())
            if isinstance(obj,dict):neural[key]=obj
        except (OSError,ValueError):pass
    job=neural.get("job",{})
    # The game is absent during training. Never pretend that gameplay is live.
    if job.get("phase") in ("validating","training","merging","converting","comparing") and status.get("state") in ("dead","stopped","saved"):
        try:os.kill(int(job["pid"]),0)
        except (OSError,ValueError,TypeError,KeyError):pass
        else:status=dict(status,state="learning",updated=time.time(),control_enabled=False)
    return {"status":status,"log":data,"neural":neural}

class Live(web.RequestHandler):
    def get(self):
        if not relay.permitted(self.request): raise web.HTTPError(403)
        self.set_header("Cache-Control","no-store")
        self.set_header("X-Content-Type-Options","nosniff")
        if self.request.path=="/live":
            self.set_header("Content-Type","text/html; charset=utf-8")
            self.finish((ROOT/"independent_dashboard.html").read_text())
        elif self.request.path=="/status.json":
            self.set_header("Content-Type","application/json; charset=utf-8")
            data=live_data()
            data["control"]={"authorized":authorized(self.request),
                             "enabled":bool(data["status"].get("control_enabled")),
                             "last_backup":highest_backup(ROOT),
                             "has_save":any(p.is_file() and not p.is_symlink() for p in GAME.glob("*.cs"))}
            self.finish(json.dumps(data,ensure_ascii=True))
        else:
            self.set_header("Content-Type","text/plain; charset=utf-8")
            self.finish(live_data()["log"])
class Control(web.RequestHandler):
    def post(self):
        # No cross-site requests, no arbitrary key input, no arbitrary paths.
        self.set_header("Cache-Control","no-store")
        self.set_header("Content-Type","application/json; charset=utf-8")
        if (not authorized(self.request) or self.request.headers.get("Origin")!="http://"+relay.HOST
                or self.request.headers.get("Content-Type","").split(";",1)[0].strip()!="application/json"):
            self.set_status(403); self.finish({"message":"Steuerung nicht autorisiert."}); return
        try:
            obj=json.loads(self.request.body)
            if not isinstance(obj,dict): raise ValueError("Ungültiger Befehl.")
            action=obj.get("action"); run=obj.get("run")
            if not isinstance(action,str) or action not in ("pause","resume","stop","backup"):
                raise ValueError("Ungültiger Befehl.")
            status=read_status()
            if not isinstance(run,str) or run!=status.get("run"):
                raise ValueError("Spiel wurde gewechselt. Bitte erneut versuchen.")
            if action=="backup":
                result=backup_latest(ROOT,GAME,lambda:read_status().get("run")==run)
                self.finish({**result,"message":result["backup"]+" erfolgreich erstellt."});return
            if not status.get("control_enabled") or status.get("state") not in ("playing","paused","starting"):
                raise ValueError("Spiel ist momentan nicht steuerbar.")
            if status.get("control_pending") and action!="stop":
                raise ValueError("Vorheriger Befehl noch nicht bestätigt.")
            request=queue_command(GAME,run,action)
            self.set_status(202)
            self.finish({"id":request["id"],"message":"Befehl angenommen; warte auf Spielbestätigung."})
        except FileExistsError:
            self.set_status(409);self.finish({"message":"Ein Befehl wartet bereits."})
        except ValueError as exc:
            self.set_status(409);self.finish({"message":str(exc)})
        except OSError:
            self.set_status(409);self.finish({"message":"Spielstand oder Steuerung momentan nicht verfügbar."})

async def main():
    relay.configure()
    app=web.Application([(r"/(?:live(?:-log)?|status\.json)",Live),(r"/control",Control),(r"/socket",relay.Spectator),(r"/.*",relay.Page)],websocket_max_message_size=1024,debug=False)
    server=httpserver.HTTPServer(app,xheaders=False,max_body_size=1024)
    server.listen(relay.PORT,address=relay.ADDR)
    print(f"http://{relay.HOST}/#watch-MilaNext | http://{relay.HOST}/live",flush=True)
    print(f"Cockpit-Steuerungslink für andere LAN-Geräte (privat halten): http://{relay.HOST}/live#control={CONTROL_KEY}",flush=True)
    await asyncio.Event().wait()
if __name__=="__main__": asyncio.run(main())
