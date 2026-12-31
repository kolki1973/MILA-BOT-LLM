"""One-command native DCSS 0.35 hybrid launcher. No system services."""
from __future__ import annotations

import argparse
import copy
from dataclasses import asdict
from enum import Enum
import json
from contextlib import nullcontext, contextmanager
import fcntl
import os
import pty
import struct
import termios
from pathlib import Path
import re
import secrets
import select
import selectors
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from advisor.config import ROOT, load_config
from independent_control import take_command
from independent_menu import ShopRecovery
from advisor.local_service import temporary_service
from advisor.qwen import QwenAdvisor
from advisor.memory import ExperienceStore
import sqlite3
from advisor.worker import AdvisorWorker
from bridge.protocol import CANDIDATES, PREFIXES, Publisher, Request, parse_request

WEB_EXEC = ROOT/'native-web/crawl-ref/source/crawl'
EXEC = TEST_EXEC = WEB_EXEC
DATA = TEST_DATA = WEB_EXEC.parent/'dat'
WEB_PY = ROOT/'.venv/bin/python'
STOP = False
TURN_RE = re.compile(r"MILA_HYBRID TURN (\d+)")
SAVE_RE = re.compile(r"MILA_HYBRID SAVE_REQUEST turn=(\d+)")
SHADOW_RE = re.compile(r"MILA_HYBRID ADVICE (shadow|emergency) (\w+) (nil|\d+) turn=(\d+) seq=(\d+)")

def say(message):
    print(message, flush=True)

def request_stop(signum, frame):
    global STOP
    STOP = True

def ensure_dir(path):
    if path.is_symlink():
        raise RuntimeError(f"Unexpected symlink: {path}")
    path.mkdir(mode=0o700, exist_ok=True)
    if not path.is_dir() or path.stat().st_uid != os.getuid():
        raise RuntimeError(f"Directory is not owned by current launcher user: {path}")

def prepare(game, saves, data):
    ensure_dir(game)
    for name in ("home", "rc", "morgue", "macros"):
        ensure_dir(game / name)
    saves.mkdir(mode=0o770, exist_ok=True)
    if saves.is_symlink() or not saves.is_dir():
        raise RuntimeError("Unexpected saves directory")
    for link, target in ((game/"dat", data), (game/"saves", saves)):
        if link == target or (link==game/"saves" and target==game):
            continue
        if not link.exists() and not link.is_symlink():
            link.symlink_to(target, target_is_directory=True)
        if not link.is_symlink() or link.resolve() != target.resolve():
            raise RuntimeError(f"Unexpected game path: {link}")

def atomically(path, content):
    fd, temp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(content)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)

def rc_for(game, run, args, advisor, *, paused=False, probe=False):
    if getattr(args, "independent", False):
        source=ROOT/"lua/independent"
        boot=[f': MILA_HYBRID_CONTROL_RUN = "{run}"',
              ": MILA_NEXT_AUTO = "+("false" if paused else "true"),
              ": MILA_NEXT_FAST = "+("true" if args.self_test else "false")]
        if getattr(args,"web",False): boot.append(": MILA_NEXT_TELEMETRY = true")
        if advisor: boot.append(f': MILA_HYBRID_RUN = "{run}"')
        if advisor and probe: boot.append(": MILA_NEXT_PROBE = true")
        atomically(game/"rc/mila_policy.lua", (source/"policy.lua").read_text())
        atomically(game/"rc/mila_game.lua", (source/"game.lua").read_text())
        atomically(game/"rc/mila_telemetry.lua", (source/"telemetry.lua").read_text())
        content=(source/"next.rc").read_text()
        atomically(game/"rc/mb.rc", "\n".join(boot)+"\n"+content)
        return game/"rc/mb.rc"
    raise RuntimeError("This release contains only the independent WebTiles bot")

def environment(game, self_test):
    env = {k:v for k,v in os.environ.items() if not k.startswith("CRAWL_")}
    original_home = Path.home()
    if not env.get("XAUTHORITY") and (original_home/".Xauthority").is_file():
        env["XAUTHORITY"] = str(original_home/".Xauthority")
    env.update(HOME=str(game/"home"), XDG_CONFIG_HOME=str(game/"home/config"),
               XDG_DATA_HOME=str(game/"home/data"), XDG_CACHE_HOME=str(game/"home/cache"))
    if self_test:
        env.update(TERM="xterm-256color")
    return env

def savefiles(saves):
    paths=saves.glob("*.cs") if (saves/"web").is_dir() else saves.rglob("*.cs")
    return [p for p in paths if p.is_file()]

def score_cursor(path):
    """Snapshot the native append-only logfile, not the high-score ranking."""
    try:
        st = path.stat()
        return (st.st_dev, st.st_ino, st.st_size)
    except FileNotFoundError:
        return None

def death_since(path, cursor, character):
    """Require a newly appended DCSS death for this character; fail closed."""
    try:
        with path.open("rb") as handle:
            st = os.fstat(handle.fileno())
            offset = 0 if cursor is None else cursor[2]
            if cursor is not None and (st.st_dev, st.st_ino) != cursor[:2]:
                return False
            if st.st_size <= offset or st.st_size-offset > 262144:
                return False
            if offset:
                handle.seek(offset-1)
                if handle.read(1) != b"\n":
                    return False
            data = handle.read(262145)
        if not data.endswith(b"\n"):
            return False
        for line in data.decode("utf-8", errors="replace").splitlines():
            # Xlog escapes literal colons as double colons.
            fields = {}
            for part in re.split(r"(?<!:):(?!:)", line):
                key, sep, value = part.partition("=")
                if sep:
                    fields[key] = value
            if fields.get("name") != character or not fields.get("end"):
                continue
            if fields.get("ktyp", "").lower() in ("", "quit", "leav", "leave", "left", "win", "winning"):
                continue
            if int(fields.get("hp", "1")) <= 0:
                return True
    except (OSError, ValueError):
        return False
    return False

def acknowledge_dead_web(game, saves, xlog, cursor, character):
    """Only acknowledge end screens after fresh native death evidence.
    Never send keys to a living character or to a restored save."""
    if savefiles(saves) or not death_since(xlog, cursor, character):
        return False
    endpoint=game/"web/socket"/(character+":independent.sock")
    try:
        if not endpoint.is_socket():
            return False
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as sock:
            sock.settimeout(.2)
            sock.sendto(b'{"msg":"key","keycode":27}',str(endpoint))
        return True
    except OSError:
        return False

class RestartChoice(Enum):
    STOP = "stop"
    ONCE = "once"
    PERMANENT = "permanent"


def ask_restart():
    # A noninteractive invocation must not wait forever holding VRAM.
    if not sys.stdin.isatty():
        say("Kein interaktives Terminal; beende den Starter.")
        return RestartChoice.STOP
    while not STOP:
        print("Charakter gestorben. Neues Spiel starten? [J/n/p] (P = permanent) ", end="", flush=True)
        while not STOP:
            readable, _, _ = select.select([sys.stdin], [], [], 0.25)
            if not readable:
                continue
            line = sys.stdin.readline()
            if STOP or not line:  # EOF / Ctrl+C / SIGTERM
                return RestartChoice.STOP
            answer = line.strip().lower()
            if answer in ("", "j", "ja", "y", "yes"):
                return RestartChoice.ONCE
            if answer in ("n", "nein", "no"):
                return RestartChoice.STOP
            if answer in ("p", "permanent", "immer", "dauerhaft", "ständig"):
                return RestartChoice.PERMANENT
            say("Bitte J (einmal), N (beenden) oder P (permanent) eingeben.")
            break
    return RestartChoice.STOP


def play_session(args, conf, game, saves, advisor_enabled, *, lockfd):
    """Same locked runtime, same Ollama owner, new native game and audit per run."""
    permanent = getattr(args, "permanent", False)
    first = True
    restarted = False
    if permanent:
        say("Dauerbetrieb aktiv: automatische Neustarts nach bestätigtem Tod. Strg+C speichert und beendet.")
    while not STOP:
        # Keep the user's initial pause setting. Permanent restarts themselves
        # are unpaused so an unattended session never waits for F6.
        # Check again at the actual restart boundary, not just at the prompt.
        if restarted and savefiles(saves):
            say("Ein Spielstand ist inzwischen vorhanden. Kein Neustart; bitte Starter erneut aufrufen.")
            return 0
        if STOP:
            return 0
        result = run_game(args, conf, game, saves, advisor_enabled,
                          paused=args.paused if first or not permanent else False, lockfd=lockfd)
        first = False
        code = result["code"] if result["code"] >= 0 else 1
        # Never restart after a save, shutdown, error, crash or unconfirmed death.
        if (STOP or result["error"] or code != 0 or result["has_save"]
                or result["saved"] is not None or not result["death"]):
            return code
        if not permanent:
            choice = ask_restart()
            if choice is RestartChoice.STOP or STOP:
                return 0
            if choice is RestartChoice.PERMANENT:
                permanent = True
                say("Dauerbetrieb aktiv: automatische Neustarts nach bestätigtem Tod. Strg+C speichert und beendet.")
        if STOP:
            return 0
        # Recheck after the prompt, also after automatic deaths: never
        # overwrite or resume a save someone restored between native games.
        if savefiles(saves):
            say("Ein Spielstand ist inzwischen vorhanden. Kein Neustart; bitte Starter erneut aufrufen.")
            return 0
        # Automatic training is allowed only after a confirmed death, with
        # no save and no stop command. Return after unwinding the Ollama
        # context and releasing the native game lock.
        if permanent and getattr(args,"self_learn_handoff",False) and not STOP:
            try:
                from selflearn.prepare import inspect, atomic, STATE, load
                learning,*_=inspect()
                atomic(STATE/"readiness.json",learning)
                prior=load(STATE/"status.json",{}) or {}
                if not STOP and learning["eligible"] and prior.get("retry_after",0)<=time.time():
                    say("Neuronales Lernfenster erreicht – Qwen wird zum Modellvergleich freigegeben.")
                    return 75
            except Exception as e:
                say(f"Lernaudit fehlgeschlagen; spiele mit aktuellem Modell weiter: {e}")
        if STOP:return 0
        say(("Automatischer Neustart – " if permanent else "Neues Spiel – ")
            + ("Qwen bleibt geladen." if advisor_enabled else "Lua ohne Qwen."))
        restarted = True
    return 0


def run_game(args, conf, game, saves, advisor_enabled, *, paused=False, goal=None, probe=False, lockfd=None):
    global STOP
    existing = savefiles(saves)
    if len(existing)>1:
        raise RuntimeError("Mehrere Spielstände vorhanden; bitte nur den gewünschten Spielstand im Hybrid-Saveordner lassen.")
    character = existing[0].stem if existing else ("MilaNext" if getattr(args,"independent",False) else "MilaHybrid")
    # Fixed-seed isolated games use the native seeded score qualifier.
    xlog = saves/("logfile-seeded" if args.self_test else "logfile")
    cursor = score_cursor(xlog)
    run = secrets.token_hex(8)
    publisher = Publisher(game, run)
    worker = None
    proc = None
    logs = ROOT/"logs"/("independent-tests" if args.self_test else "independent") if getattr(args,"independent",False) else ROOT/"logs"
    logs.mkdir(exist_ok=True)
    logfile = logs/f"launcher-{run}.log"
    advicefile = logs/f"advice-{run}.jsonl"
    dashboard = logs/"status.json" if getattr(args,"independent",False) and getattr(args,"web",False) else None
    status_data={"run":run,"character":character,"state":"starting","advisor_enabled":advisor_enabled,
                 "started":time.time(),"actions":0,"requests":0,"replies":0,"last_action":None,
                 "advisor_model":conf.get("advisor",{}).get("model")}
    bot_active=not paused
    control_enabled=bool(getattr(args,"independent",False) and getattr(args,"web",False)
                         and getattr(args,"lan",False) and not args.self_test)
    status_data["control_enabled"]=control_enabled
    pending_control=None
    last_status_write=0.0
    def report_status(force=False):
        nonlocal last_status_write
        if dashboard is None: return
        now=time.time()
        if not force and now-last_status_write<0.7: return
        status_data["updated"]=now
        try:
            atomically(dashboard,json.dumps(status_data,ensure_ascii=True,separators=(",",":")))
            last_status_write=now
        except OSError: pass
    report_status(True)
    memory=None
    if advisor_enabled:
        try:
            store=(game/"test-experience.sqlite3" if args.self_test and getattr(args,"independent",False) else ROOT/"experience/live"/("independent.sqlite3" if getattr(args,"independent",False) else "tactics.sqlite3"))
            memory=ExperienceStore(store)
            memory.import_deaths(xlog)
            memory.import_audits(logs)
            if getattr(args,"independent",False):
                status_data["learning"]=memory.learning_stats()
        except (OSError,sqlite3.Error) as exc: say("Erfahrungsspeicher nicht verfügbar: "+str(exc))
    memory_warning=False
    last_learning_stats=0.0
    def audit(event, **fields):
        nonlocal memory_warning,last_learning_stats
        if not advisor_enabled: return
        try:
            with advicefile.open("a", encoding="utf-8") as out:
                out.write(json.dumps({"event":event,"run":run,"time":time.time(),**fields},
                                     ensure_ascii=True,separators=(",",":"))+"\n")
        except OSError as exc:
            say(f"Beratungsprotokoll nicht schreibbar: {type(exc).__name__}")
        if memory and event in ("request","reply","lua_status","action","observation","outcome","preparation"):
            try:
                memory.record(event,run,fields)
                if getattr(args,"independent",False) and (event in ("outcome","preparation") or event=="observation" and fields.get("phase")=="later" and time.monotonic()-last_learning_stats>=5):
                    status_data["learning"]=memory.learning_stats()
                    last_learning_stats=time.monotonic()
            except (OSError,sqlite3.Error,ValueError) as exc:
                if not memory_warning:
                    say("Erfahrung vorerst nur im JSONL; wird beim nächsten Start nachgetragen: "+str(exc))
                    memory_warning=True
    audit("session_start",model=conf["advisor"]["model"],mode="active_checked")
    initial = None
    maxturn = -1
    save_turn = None
    replies = 0
    sent = False
    manual_hint = False
    error = False
    if advisor_enabled:
        shutil.copyfile(ROOT/"bridge/client.lua", publisher.directory/"client.lua")
        ac=conf["advisor"]
        worker=AdvisorWorker(QwenAdvisor(conf,experience=memory),publisher,ac["minimum_turn_interval"],
                             ac["minimum_wall_seconds"],ac["timeout_seconds"])
    rc = rc_for(game, run, args, conf["advisor"] if advisor_enabled else None,
                paused=paused, probe=probe)
    env = environment(game, args.self_test or getattr(args,"web",False))
    say(f"Charakter: {character}")
    command = [str(WEB_EXEC if getattr(args,"web",False) else TEST_EXEC if args.self_test else EXEC), "-dir", str(game), "-rcdir", str(game/"rc"), "-rc", str(rc),
               "-name", character, "-morgue", str(game/"morgue"), "-macro", str(game/"macros"),
               "-no-player-bones", "-no-gdb", "-lua-max-memory", "128"]
    if not savefiles(saves):
        command += ["-species", "Minotaur", "-background", "Hunter"]
        if args.self_test:
            command += ["-seed", "478325"]
    if getattr(args,"web",False):
        command[command.index("-macro")+1]=str(game/"macros/macro.txt")
        command += ["-webtiles-socket",str(game/"web/socket"/(character+":independent.sock"))]
    version = subprocess.check_output(command+["-version"], env=env, cwd=game, text=True).splitlines()[0]
    if version != "Crawl version 0.35.0":
        raise RuntimeError(f"Unexpected version: {version}")
    say(f"{version} | Log: {logfile}")
    say("Web: p + Enter = Start/Pause, i + Enter = Status, Strg+C = Speichern." if getattr(args,"web",False) else "F6 Start/Pause, F7 Status. Strg+C im Starter fordert Speichern an.")
    try:
        with logfile.open("w", buffering=1) as log:
            master = slave = None
            if args.self_test or getattr(args,"web",False):
                master, slave = pty.openpty()
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH",45,120,0,0))
            try:
                proc = subprocess.Popen(command, cwd=game, env=env,
                    stdin=slave if slave is not None else subprocess.DEVNULL,
                    stdout=slave if slave is not None else log, stderr=subprocess.PIPE, start_new_session=True,
                    pass_fds=(lockfd,) if lockfd is not None else ())
            finally:
                if slave is not None: os.close(slave)
            sel = selectors.DefaultSelector()
            sel.register(proc.stderr, selectors.EVENT_READ,"stderr")
            if master is not None:
                sel.register(master,selectors.EVENT_READ,"tty")
            if getattr(args,"web",False) and not args.self_test and sys.stdin.isatty():
                sel.register(sys.stdin,selectors.EVENT_READ,"operator")
            buf=b""; tty_tail=b""
            deadline=time.monotonic()+getattr(args,"self_test_timeout",35 if getattr(args,"independent",False) else 120) if args.self_test else float("inf")
            stop_at=None
            wake_sent=False
            test_key_sent=False
            death_check_at=0.0
            death_ack_count=0
            dead_confirmed=False
            last_game_activity=time.monotonic()
            menu_recovery=(ShopRecovery(game,character,18083 if args.self_test else 8083,ROOT,WEB_PY)
                           if getattr(args,"independent",False) and getattr(args,"web",False) else None)
            try:
                while True:
                    if control_enabled and not STOP and not sent:
                        command=take_command(publisher.directory,run)
                        if command:
                            action=command["action"]
                            if action=="stop":
                                STOP=True
                                status_data["state"]="stopping"
                                status_data["control_message"]="Speichern und beenden angefordert."
                                report_status(True)
                            elif pending_control is None and not dead_confirmed and proc.poll() is None:
                                desired=action=="resume"
                                pending_control=(command["id"],desired,time.monotonic())
                                status_data["control_pending"]=action
                                status_data["control_message"]="Warte auf Bestätigung vom Spiel …"
                                atomically(publisher.directory/"ui-active.lua",f'return "{command["id"]}", {str(desired).lower()}\n')
                                # F7 only wakes the existing Lua status/ready hook; no gameplay key.
                                if master is not None: os.write(master,b"\x1b[18~")
                                report_status(True)
                        if pending_control and time.monotonic()-pending_control[2]>15:
                            status_data["control_message"]="Noch keine Bestätigung – ggf. Spielmenü schließen."
                            report_status()
                    if (STOP or (goal is not None and goal>=0 and maxturn>=goal)) and not sent and proc.poll() is None:
                        atomically(publisher.directory/"stop.lua", "return true\n")
                        sent=True; stop_at=time.monotonic()
                        say("Speichern angefordert. Bitte warten...")
                    if sent and not dead_confirmed and master is not None and getattr(args,"web",False) and not wake_sent and time.monotonic()-stop_at>2 and proc.poll() is None:
                        # Wake a paused ready hook without making a game move.
                        os.write(master,b"\x1b[18~")
                        wake_sent=True
                    if sent and not manual_hint and time.monotonic()-stop_at>12 and proc.poll() is None:
                        manual_hint=True
                        say("Noch kein Speicherabschluss. Falls pausiert / Menü offen: im Spielfenster Esc, S, Y (Speichern). Warte weiter; kein erzwungener Abbruch.")
                    # Native Crawl writes its death record before displaying
                    # inventory and high scores. The spectator cannot dismiss
                    # those screens. Only the private game socket may do so.
                    now=time.monotonic()
                    if getattr(args,"web",False) and proc.poll() is None and now>=death_check_at:
                        death_check_at=now+.65
                        if death_since(xlog,cursor,character) and not savefiles(saves):
                            if not dead_confirmed:
                                dead_confirmed=True
                                status_data["state"]="dead"
                                if "player" in status_data:
                                    status_data["player"]["hp"]=0
                                report_status(True)
                                say("Charaktertod bestätigt; schließe ausschließlich Todesbildschirme.")
                            if death_ack_count<5 and acknowledge_dead_web(game,saves,xlog,cursor,character):
                                death_ack_count+=1
                            elif death_ack_count==5:
                                death_ack_count+=1
                                say("Todesbildschirm reagiert nicht; kein erzwungener Abbruch.")
                    if worker and not sent and not dead_confirmed:
                        result=worker.poll(maxturn if maxturn>=0 else None)
                        if result:
                            req, advice, status=result
                            line=f"MILA_QWEN {status} turn={req.turn} {advice}"
                            log.write(line+"\n"); say(line)
                            audit("reply",seq=req.seq,request_turn=req.turn,observed_turn=maxturn,
                                  reason=req.reason,status=status,advice=asdict(advice) if advice else None,
                                  recommendation=CANDIDATES.get(advice.candidate) if advice else None)
                            if advice is not None and advice.status=="ok": replies+=1
                            status_data["replies"]=replies
                            status_data["advisor_last"]=str(advice) if advice else status
                            report_status(True)
                    for key,_ in sel.select(0.1):
                        if key.data=="operator":
                            value=sys.stdin.readline()
                            if not value: sel.unregister(key.fileobj)
                            elif not sent and master is not None:
                                if value.strip()=="p": os.write(master,b"\x1b[17~")
                                elif value.strip()=="i": os.write(master,b"\x1b[18~")
                            continue
                        try: data=os.read(key.fd,65536)
                        except OSError: data=b""
                        if not data:
                            sel.unregister(key.fileobj); continue
                        if key.data=="tty":
                            tty_tail=(tty_tail+data)[-3000:]
                            if args.self_test and paused and not test_key_sent and b"Welcome" in tty_tail:
                                os.write(master,b"\x1b[17~")
                                test_key_sent=True
                            continue
                        buf+=data
                        while b"\n" in buf:
                            raw,buf=buf.split(b"\n",1)
                            line=raw.decode(errors="replace").rstrip("\r")
                            if line.startswith(("MILA_NEXT SNAPSHOT ","MILA_NEXT ACTION ","MILA_HYBRID TURN ")):
                                last_game_activity=time.monotonic()
                            if line.startswith("MILA_NEXT SNAPSHOT "):
                                try:
                                    state=json.loads(line[len("MILA_NEXT SNAPSHOT "):])
                                    if isinstance(state,dict) and not dead_confirmed:
                                        status_data["player"]=state
                                        if not sent: status_data["state"]="playing" if bot_active else "paused"
                                        report_status()
                                except ValueError: pass
                                continue
                            log.write(line+"\n")
                            if line.startswith("MILA_NEXT ACTION "):
                                status_data["actions"]+=1
                                status_data["last_action"]=line[len("MILA_NEXT ACTION "):]
                                report_status()
                            if line.startswith("MILA_NEXT PAUSE "):
                                bot_active=False
                                if not sent: status_data["state"]="paused"
                                status_data["pause_reason"]=line[len("MILA_NEXT PAUSE "):]
                                report_status(True)
                            if line in ("MILA_NEXT TOGGLE true","MILA_NEXT TOGGLE false"):
                                bot_active=line.endswith("true")
                                if not sent: status_data["state"]="playing" if bot_active else "paused"
                                if bot_active: status_data.pop("pause_reason",None)
                                report_status(True)
                            ack=re.fullmatch(r"MILA_NEXT CONTROL ([0-9a-f]{16}) (true|false)",line)
                            if ack and pending_control and ack[1]==pending_control[0]:
                                bot_active=ack[2]=="true"
                                if not sent: status_data["state"]="playing" if bot_active else "paused"
                                status_data.pop("control_pending",None)
                                if bot_active: status_data.pop("pause_reason",None)
                                status_data["control_message"]="Spiel läuft weiter." if bot_active else "Spiel pausiert."
                                (publisher.directory/"ui-active.lua").unlink(missing_ok=True)
                                pending_control=None
                                report_status(True)
                            if getattr(args,"web",False) and line.startswith("MILA_NEXT"): say(line)
                            m=TURN_RE.match(line)
                            if m:
                                turn=int(m[1])
                                if initial is None:
                                    initial=turn
                                    if args.self_test and goal is not None and goal<0: goal=turn-goal
                                maxturn=max(maxturn,turn)
                            shadow=SHADOW_RE.fullmatch(line)
                            if shadow:
                                mode,status,value,observed,seq=shadow.groups()
                                maxturn=max(maxturn,int(observed))
                                audit("lua_status",seq=int(seq),observed_turn=int(observed),
                                      mode=mode,status=status,candidate=None if value=="nil" else int(value))
                            action=re.fullmatch(r"MILA_HYBRID ACTION seq=(\d+) turn=(\d+) plan=([a-zA-Z0-9_]+)(?: candidate=(-?\d+) source=(qwen|lua) result=(queued|rejected))?",line)
                            if action:
                                seq,turn,plan,candidate,source,result=action.groups()
                                fields=dict(seq=int(seq),turn=int(turn),plan=plan)
                                if candidate is not None:
                                    fields.update(actual_candidate=int(candidate),action_source=source,action_status=result)
                                audit("action",**fields)
                            prep=re.fullmatch(r"MILA_HYBRID PREP turn=(\d+) kind=(discover|discover_potion|read) result=(queued|rejected) before=([0-4]) after=([0-4])",line)
                            if prep:
                                turn,kind,result,before,after=prep.groups()
                                audit("preparation",turn=int(turn),kind=kind,result=result,before=int(before),after=int(after))
                            obs=re.fullmatch(r"MILA_HYBRID OBS seq=(\d+) turn=(\d+) hp=(\d+) max=(\d+) level=([A-Za-z0-9_:]+) visible=(\d+) danger=([01]) phase=(next|later)",line)
                            if obs:
                                seq,turn,hp,maximum,level,visible,danger,phase=obs.groups()
                                audit("observation",seq=int(seq),turn=int(turn),hp=int(hp),max_hp=int(maximum),level=level,visible=int(visible),danger=danger=="1",phase=phase)
                            m=SAVE_RE.match(line)
                            if m:
                                save_turn=int(m[1]); say(line)
                            if "MILA_HYBRID ERROR" in line:
                                error=True; say(line)
                            if "MILA_HYBRID ADVISOR disabled" in line:
                                say(line)
                            if worker and not sent and line.startswith("MILA_LEARN/5 REQUEST "):
                                try:
                                    req=parse_request(line.replace("MILA_LEARN/5 REQUEST ","MILA_BRIDGE/5 REQUEST ",1))
                                    if req.run==run and req.reason=="critical":
                                        audit("request",**asdict(req),status="lua_observation")
                                except (ValueError,TypeError):
                                    pass
                            if worker and not sent and line.startswith(PREFIXES):
                                try:
                                    req=parse_request(line)
                                    maxturn=max(maxturn, req.turn)
                                    status=worker.submit(req)
                                    status_data["requests"]+=1;status_data["advisor_last"]=req.reason
                                    report_status(True)
                                    log.write(f"MILA_QWEN submit {status} seq={req.seq} reason={req.reason}\n")
                                    audit("request",**asdict(req),status=status)
                                    if status in ("submitted","emergency_queued"): say(f"Qwen-Beratung: {req.reason} | {req.level or '?'} | Zug {req.turn}")
                                except ValueError as exc:
                                    log.write(f"MILA_QWEN invalid request: {exc}\n")
                    if menu_recovery and menu_recovery.tick(time.monotonic(),last_game_activity,
                            (bot_active or sent) and not dead_confirmed and proc.poll() is None,
                            status_data["last_action"],stopping=sent):
                        message="MILA_MENU_RECOVERY confirmed shop closed; resume checked Lua shop policy"
                        log.write(message+"\n"); say(message)
                    if proc.poll() is not None and not any(k.data!="operator" for k in sel.get_map().values()): break
                    if time.monotonic()>deadline:
                        raise RuntimeError("Isolated test exceeded its deadline; TTY: "+repr(tty_tail[-1000:]))
            finally:
                if menu_recovery: menu_recovery.close()
                sel.close()
                if master is not None: os.close(master)
                proc.stderr.close()
    finally:
        if proc is not None and proc.poll() is None:
            if args.self_test:
                # Only a disposable child, never a user's playable save.
                os.killpg(proc.pid, signal.SIGTERM)
                try: proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL); proc.wait()
            else:
                # Never kill a live Crawl process after a launcher-side exception.
                atomically(publisher.directory/"stop.lua", "return true\n")
                say("Starterfehler: Crawl nicht abgewürgt. Falls nötig im Spielfenster S, Y speichern.")
                proc.wait()
        if worker:
            if worker.pending:
                pending=worker.pending[0]
                audit("pending_at_shutdown",seq=pending.seq,request_turn=pending.turn)
            worker.close()
        # A stop requested just as death closes the native process still
        # disarms permanent restart. Do not lose it with the old mailbox.
        if control_enabled:
            trailing=take_command(publisher.directory,run)
            if trailing and trailing["action"]=="stop": STOP=True
        audit("session_end",last_observed_turn=maxturn,saved_turn=save_turn)
        shutil.rmtree(publisher.directory)
    files=savefiles(saves)
    death = (proc.returncode==0 and not files
             and save_turn is None and death_since(xlog,cursor,character))
    audit("outcome",turn=maxturn,outcome="death" if death else "saved" if files else "unknown")
    status_data["state"]="dead" if death else "saved" if files else "stopped"
    status_data["control_enabled"]=False
    status_data.pop("control_pending",None)
    status_data["saved_turn"]=save_turn
    report_status(True)
    if death and memory:
        try: memory.import_deaths(xlog)
        except (OSError,sqlite3.Error,ValueError) as exc: say("Todesdaten nicht gespeichert: "+str(exc))
    say(f"Crawl beendet (Code {proc.returncode}), erster Zug={initial}, letzter beobachteter Zug={maxturn}")
    if proc.returncode==0 and files:
        say("Spielstand vorhanden: "+", ".join(p.name for p in files))
    elif death:
        say("Charaktertod bestätigt. Berichte unter "+str(game/"morgue"))
    elif proc.returncode==0:
        say("Kein aktiver Spielstand; kein eindeutiger Charaktertod bestätigt.")
    else:
        say("Kein sauberer Programmabschluss bestätigt. Bestehende Daten bleiben unberührt.")
    return dict(code=proc.returncode, initial=initial, turn=maxturn, saved=save_turn,
                has_save=bool(files), replies=replies, error=error, death=death)

@contextmanager
def web_service(game,args):
    if not getattr(args,"web",False):
        yield
        return
    if not WEB_EXEC.is_file() or not WEB_PY.is_file():
        raise RuntimeError("Nativer 0.35 WebTiles-Build oder Python-Umgebung fehlt")
    port=18083 if args.self_test else 8083
    logs=ROOT/"logs"
    children=[]
    webenv=dict(os.environ,PYTHONPATH=str(ROOT/"native-web/python"),PYTHONDONTWRITEBYTECODE="1")
    with (logs/("independent-web-test.log" if args.self_test else "independent-web.log")).open("w") as log:
        try:
            proc=subprocess.Popen([str(WEB_PY),str(ROOT/"independent_web.py"),str(game),str(port)],stdout=log,stderr=subprocess.STDOUT,start_new_session=True,env=webenv)
            children.append(proc)
            for _ in range(100):
                if proc.poll() is not None: raise RuntimeError("WebTiles konnte nicht starten; siehe "+log.name)
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/",timeout=.4) as reply:
                        if reply.status==200: break
                except OSError: time.sleep(.1)
            else: raise RuntimeError("WebTiles nicht erreichbar")
            say(f"WebTiles: http://127.0.0.1:{port}/#watch-MilaNext")
            if getattr(args,"lan",False):
                relay=subprocess.Popen([str(WEB_PY),str(ROOT/"independent_lan.py")],start_new_session=True,env=webenv)
                children.append(relay)
                time.sleep(.4)
                if relay.poll() is not None: raise RuntimeError("LAN-Zuschauerrelay konnte nicht starten")
            yield
        finally:
            for proc in reversed(children):
                if proc.poll() is None: proc.terminate()
            for proc in children:
                try: proc.wait(timeout=6)
                except subprocess.TimeoutExpired: proc.kill();proc.wait()

def archive_saves(game,saves):
    """Only explicit fresh starts; preserve the saves, logs, and Lua persistence."""
    active=savefiles(saves)
    if not active: return
    archive=game/"archive"/("saves-"+time.strftime("%Y%m%d-%H%M%S")+"-"+secrets.token_hex(3))
    archive.mkdir(parents=True,mode=0o700)
    # Back up before removing any active save; existing archive is never overwritten.
    if saves==game:
        (archive/"saves").mkdir()
        for p in active: shutil.copy2(p,archive/"saves"/p.name)
    else: shutil.copytree(saves,archive/"saves")
    for p in (game/"rc").glob("*.persist"):
        shutil.copy2(p,archive/p.name)
    for p in active: p.unlink()
    for p in (game/"rc").glob("*.persist"): p.unlink()
    say(f"Alte Spielstände gesichert: {archive}")

def main():
    parser=argparse.ArgumentParser(description="MILA-MB-HYBRID – DCSS 0.35 / Lua + lokaler Qwen-Berater")
    parser.add_argument("--no-advisor", action="store_true", help="Nur schnelle Lua-Steuerung, ohne Ollama")
    model_choice=parser.add_mutually_exclusive_group()
    model_choice.add_argument("--base-model", action="store_true", help="Untrainiertes Qwen3-Basismodell")
    model_choice.add_argument("--v2-model", action="store_true", help="Getestetes MILA V2 als Reserve")
    model_choice.add_argument("--v3-model", action="store_true", help="Festes, getestetes V3-Modell (ohne automatische Modellwahl)")
    parser.add_argument("--self-learn-handoff", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--paused", action="store_true", help="Im Spielfenster manuell mit F6 starten")
    parser.add_argument("--permanent", action="store_true", help="Nach bestätigtem Tod automatisch neu starten; Strg+C speichert und beendet")
    parser.add_argument("--self-test", action="store_true", help="Isolierter Konsolen-Speicher-/Wiederaufnahme-Test")
    parser.add_argument("--independent", action="store_true", help="Experimenteller neuer Bot, getrennte Spielstände")
    parser.add_argument("--web",action="store_true",help="Nativer WebTiles-Zuschauerbetrieb (unabhängiger Bot)")
    parser.add_argument("--lan",action="store_true",help="Zusätzlich lesender LAN-Zugriff über Port 8085")
    parser.add_argument("--fresh",action="store_true",help="Alten unabhängigen Spielstand archivieren und neu anfangen")
    args=parser.parse_args()
    args.independent=True
    args.web=True
    if args.v2_model:parser.error("V2 is not distributed in this release")
    if (args.web or args.fresh or args.lan) and not args.independent: parser.error("Web/LAN/Neustart nur mit --independent")
    if args.lan and (not args.web or args.self_test): parser.error("--lan benötigt --web ohne Selbsttest")
    if args.fresh and args.self_test: parser.error("--fresh nicht im Selbsttest")
    if args.permanent and args.self_test: parser.error("--permanent nicht im Selbsttest")
    if (args.base_model or args.v2_model or args.v3_model) and args.no_advisor:
        parser.error("Modellauswahl und --no-advisor schließen sich aus.")
    if not args.self_test and not args.web and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        parser.error("Bitte im grafischen Gentoo-Terminal starten (DISPLAY fehlt).")
    for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):
        signal.signal(sig,request_stop)
    os.umask(0o007)
    conf=load_config()
    if args.base_model:
        conf["advisor"]["model"]=conf["advisor"]["base_model"]
    elif args.v2_model:
        conf["advisor"]["model"]=conf["advisor"]["v2_model"]
    elif args.v3_model:
        from selflearn.model import V3
        conf["advisor"]["model"]=V3
    elif args.independent and not args.no_advisor:
        from selflearn.model import active
        conf["advisor"]["model"]=active()[0]
    if not WEB_EXEC.is_file() or not DATA.is_dir():
        raise RuntimeError("DCSS 0.35 native Tiles fehlt")
    if not args.no_advisor:
        # Keep the model resident only while this project owns Ollama.
        conf["advisor"]["keep_alive"]=-1
    ctx = temporary_service(conf) if not args.no_advisor else nullcontext()
    with tempfile.TemporaryDirectory(prefix="starter-",dir=ROOT/"bridge/runs") if args.self_test else nullcontext(str(ROOT/("runtime-independent-web" if args.web else "runtime-independent" if args.independent else "runtime"))) as location:
        game=Path(location)/"game" if args.self_test else Path(location)
        saves=game if args.web else (Path(location)/"saves" if args.self_test or args.independent else ROOT/"saves")
        prepare(game,saves, WEB_EXEC.parent/"dat" if args.web else TEST_DATA if args.self_test else DATA)
        if args.web: ensure_dir(game/"web")
        with (game/".starter.lock").open("a") as lock:
            try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError: raise RuntimeError("Hybrid läuft bereits; kein zweiter Zugriff auf denselben Spielstand")
            if args.fresh: archive_saves(game,saves)
            with ctx, web_service(game,args):
                if not args.no_advisor:
                    say(f"Ollama localhost:11435 gestartet. Lade {conf['advisor']['model']} (erster Start kann eine Minute dauern)...")
                    warm=copy.deepcopy(conf)
                    warm["advisor"]["timeout_seconds"]=conf["advisor"]["warmup_timeout_seconds"]
                    reply=QwenAdvisor(warm).choose(Request(secrets.token_hex(8),1,0,18,18,"probe",(0,)))
                    if reply.status!="ok":
                        raise RuntimeError(f"Qwen-Vorbereitung fehlgeschlagen: {reply.status}; alternativ ./start.sh --no-advisor")
                    say(f"Qwen bereit ({reply.elapsed_ms/1000:.1f} s).")
                if STOP: return 130
                if args.self_test:
                    target=35 if args.independent else 125
                    result=run_game(args,conf,game,saves,not args.no_advisor,goal=target,paused=args.web,probe=True,lockfd=lock.fileno())
                    say(str(result))
                    persist=game/"rc/mb.rc.persist"
                    if not persist.is_file() or persist.stat().st_size==0:
                        raise RuntimeError("Crawl Lua-Persistenz fehlt")
                    say(f"Lua-Persistenz vorhanden: {persist.stat().st_size} Bytes")
                    if result["code"] or not result["has_save"] or result["saved"] is None or result["saved"]<target or result["error"]:
                        raise RuntimeError("Speichertest fehlgeschlagen")
                    # Resume and verify the first observed turn equals the saved turn.
                    result2=run_game(args,conf,game,saves,False,goal=result["saved"]+(15 if args.independent else 25),lockfd=lock.fileno())
                    say(str(result2))
                    if (result2["code"] or not result2["has_save"] or result2["saved"] is None
                            or result2["initial"]!=result["saved"] or result2["error"]):
                        raise RuntimeError("Wiederaufnahmetest fehlgeschlagen")
                    if not args.no_advisor and not result["replies"]:
                        raise RuntimeError("Keine Qwen-Antwort im Starttest")
                    say("PASS: Tatsächlich gespeichert und am selben Zug wieder aufgenommen; Testdaten isoliert.")
                    return 0
                # Keep the service context and runtime lock across the prompt
                # and all new games; only exit unloads the model.
                return play_session(args,conf,game,saves,not args.no_advisor,lockfd=lock.fileno())

if __name__=="__main__":
    try: sys.exit(main())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        say(f"MILA-MB-HYBRID: {exc}")
        sys.exit(1)
