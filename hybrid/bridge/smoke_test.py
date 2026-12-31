"""Run a real DCSS 0.35 console character in a disposable private crawl_dir.

No Ollama, bot logic, real save, or game input is involved. Run from the
project root: .venv/bin/python -m bridge.smoke_test
"""
import fcntl
import os
from pathlib import Path
import pty
import secrets
import selectors
import shutil
import signal
import struct
import subprocess
import tempfile
import termios
import time
from advisor.config import ROOT,load_config
from bridge.protocol import PREFIXES,parse_request,Publisher

EXPECTED = {"valid", "compile_only", "old_reply", "invalid_option",
            "ambiguous", "no_reply", "changed_turn"}

def main():
    conf = load_config()
    binary = Path(conf["game"]["executable"])
    version = subprocess.check_output([binary,"-version"],text=True).splitlines()[0]
    if version != "Crawl version 0.35.0":
        raise RuntimeError(f"unverified target: {version}")
    dat = binary.parent.parent / "dat"
    run = secrets.token_hex(8)
    base = ROOT / "bridge/runs"
    base.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="roundtrip-",dir=base) as temp:
        game = Path(temp)
        for directory in ("home","rc","saves","morgue","macros"):
            (game/directory).mkdir(mode=0o700)
        (game/"dat").symlink_to(dat,target_is_directory=True)
        publisher = Publisher(game,run)
        shutil.copyfile(ROOT/"bridge/client.lua",publisher.directory/"client.lua")
        rc = game/"rc/probe.rc"
        rc.write_text((ROOT/"bridge/probe.rc.in").read_text().replace("@RUN@",run))
        env = {k:v for k,v in os.environ.items() if not k.startswith("CRAWL_")}
        env.update(HOME=str(game/"home"),TERM="xterm-256color",
                   XDG_CONFIG_HOME=str(game/"home/config"),XDG_DATA_HOME=str(game/"home/data"),XDG_CACHE_HOME=str(game/"home/cache"))
        master,slave = pty.openpty()
        fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack("HHHH",45,120,0,0))
        cmd = [str(binary),"-dir",str(game),"-rcdir",str(game/"rc"),"-rc",str(rc),
               "-name","HybridProbe","-species","Minotaur","-background","Berserker",
               "-morgue",str(game/"morgue"),"-macro",str(game/"macros"),
               "-no-player-bones","-no-gdb"]
        proc = subprocess.Popen(cmd,cwd=game,env=env,stdin=slave,stdout=slave,
                                stderr=subprocess.PIPE,start_new_session=True)
        os.close(slave)
        sel = selectors.DefaultSelector()
        sel.register(master,selectors.EVENT_READ,"tty")
        sel.register(proc.stderr,selectors.EVENT_READ,"stderr")
        buf=b""
        scheduled=[]
        passed=set()
        requested=[]
        began={}
        timings={}
        done=False
        lib_ok=False
        failed=[]
        tty_tail=b""
        logfile=ROOT/"logs"/f"bridge-smoke-{run}.log"
        def inject(name,body=b"return true\n"):
            # Deliberately malformed fixtures; not used by the normal publisher.
            temp_file=publisher.directory/(".fixture-"+secrets.token_hex(4))
            temp_file.write_bytes(body)
            os.chmod(temp_file,0o600)
            os.replace(temp_file,publisher.directory/name)
        try:
            with logfile.open("w",encoding="utf-8") as log:
                def record(line):
                    print(line,flush=True)
                    log.write(line+"\n");log.flush()
                record(version+" | isolated run "+run)
                deadline=time.monotonic()+35
                while time.monotonic()<deadline and proc.poll() is None and not done:
                    now=time.monotonic()
                    for due,req,candidate in scheduled[:]:
                        if now>=due:
                            publisher.publish(req,candidate)
                            scheduled.remove((due,req,candidate))
                    for key,_ in sel.select(0.01):
                        try: data=os.read(key.fd,65536)
                        except OSError: data=b""
                        if not data:
                            sel.unregister(key.fileobj)
                            continue
                        if key.data=="tty":
                            tty_tail=(tty_tail+data)[-3000:]
                            continue
                        buf+=data
                        while b"\n" in buf:
                            raw,buf=buf.split(b"\n",1)
                            line=raw.decode("utf-8","replace").rstrip("\r")
                            record(line)
                            if line.startswith(PREFIXES):
                                req=parse_request(line)
                                if req.run!=run or req.seq!=len(requested)+1:
                                    raise RuntimeError("unexpected request identity")
                                requested.append(req)
                                began[req.seq]=time.monotonic()
                                if req.seq==1:
                                    scheduled.append((time.monotonic()+0.06,req,2))
                                elif req.seq==2:
                                    inject(f"reply_{req.seq}_{req.turn}_1.lua",
                                           b'crawl.stderr("MILA_TEST MARKER_EXECUTED")\nerror("must not execute")\n')
                                elif req.seq==3:
                                    inject(f"reply_{req.seq}_{req.turn+1}_1.lua")
                                    scheduled.append((time.monotonic()+0.06,req,3))
                                elif req.seq==4:
                                    inject(f"reply_{req.seq}_{req.turn}_99.lua")
                                    inject(f"reply_{req.seq}_{req.turn}_1.lua",b"not valid Lua !")
                                elif req.seq==5:
                                    inject(f"reply_{req.seq}_{req.turn}_1.lua")
                                    inject(f"reply_{req.seq}_{req.turn}_2.lua")
                            elif line.startswith("MILA_TEST PASS "):
                                case=line.split()[2]
                                passed.add(case)
                                if requested:
                                    timings[case]=round((time.monotonic()-began[requested[-1].seq])*1000,1)
                            elif line.startswith("MILA_TEST FAIL") or line=="MILA_TEST MARKER_EXECUTED":
                                failed.append(line)
                            elif line=="MILA_TEST LIBS nil nil nil":
                                lib_ok=True
                            elif line.startswith("MILA_TEST DONE "):
                                _,_,end,start=line.split()
                                done=end==start
                if not done or failed or not lib_ok or passed!=EXPECTED or len(requested)!=7:
                    record("FAIL terminal tail: "+repr(tty_tail[-1000:]))
                    raise RuntimeError(f"smoke test failed: {passed=} {failed=} {done=}")
                record(f"PASS all {len(passed)} live cases; wall ms (includes test delays): {timings}")
        finally:
            sel.close()
            os.close(master)
            if proc.poll() is None:
                os.killpg(proc.pid,signal.SIGTERM)
                try: proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid,signal.SIGKILL)
                    proc.wait()
            proc.stderr.close()
    print("Test process stopped; disposable game directory removed.",flush=True)
    print("Log:",logfile,flush=True)

if __name__=="__main__":
    main()
