"""Permanent games yield only after confirmed death; train and restart."""
import os,signal,subprocess,sys,time
from selflearn.runner import run,Busy,status
from selflearn.prepare import ROOT

def main(args):
    # Only the independent web bot supports the persisted neural learning cycle.
    if not {"--web","--independent"}.issubset(args):
        raise SystemExit("--self-learn requires --independent --web")
    if set(args)&{"--no-advisor","--base-model","--v2-model","--v3-model","--self-test","--self-learn-handoff","--fresh"}:
        raise SystemExit("Self-learning not allowed with a fixed model, fresh archive or test mode")
    pending=list(args)
    try:
        from selflearn.prepare import inspect, atomic, STATE
        readiness,*_=inspect();atomic(STATE/"readiness.json",readiness)
    except Exception as e:print("Lernaudit verschoben:",e,flush=True)
    while True:
        proc=subprocess.Popen([sys.executable,"-m","launcher",*pending,"--self-learn-handoff"])
        try:code=proc.wait()
        except KeyboardInterrupt:
            # Child shares the terminal signal; explicitly request clean save
            # if interruption came from an external signal to the supervisor.
            if proc.poll() is None:proc.send_signal(signal.SIGINT)
            proc.wait()
            return 130
        if code!=75:return code if code>=0 else 1
        print("MILA Lernzyklus: Training nur bei erfüllten Daten- und Hardwarebedingungen.",flush=True)
        relay=None
        try:
            if "--lan" in pending:
                # The game no longer owns 8085. Keep the read-only cockpit
                # available during training (WebTiles itself is offline).
                from launcher import WEB_PY
                env=dict(os.environ,PYTHONPATH=str(ROOT/"native-web/python"),PYTHONDONTWRITEBYTECODE="1")
                relay=subprocess.Popen([str(WEB_PY),str(ROOT/"independent_lan.py")],env=env,
                    start_new_session=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            run()
        except Busy as e:status("deferred",reason=str(e),retry_after=time.time()+1800)
        except KeyboardInterrupt:return 130
        except Exception as e:status("failed",reason=str(e),retry_after=time.time()+1800)
        finally:
            if relay is not None and relay.poll() is None:
                relay.terminate()
                try:relay.wait(5)
                except subprocess.TimeoutExpired:relay.kill();relay.wait()
        # Re-enter permanent play. Launcher independently checks/load saves.
        pending=[a for a in pending if a!="--paused"]
        if "--permanent" not in pending:pending.append("--permanent")

if __name__=="__main__":
    def interrupt(sig,frame):raise KeyboardInterrupt
    for sig in (signal.SIGTERM,signal.SIGHUP):signal.signal(sig,interrupt)
    raise SystemExit(main(sys.argv[1:]))
