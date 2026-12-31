"""One real DCSS 0.35 -> Qwen -> DCSS roundtrip; no game actions."""
from pathlib import Path
import pty,fcntl,termios,struct,selectors,subprocess,tempfile,time,signal,os,secrets,shutil,copy
from advisor.config import ROOT,load_config
from advisor.local_service import temporary_service
from advisor.qwen import QwenAdvisor
from advisor.worker import AdvisorWorker
from bridge.protocol import Publisher,parse_request,PREFIXES,Request

RC = """
name = HybridQwenProbe
name_bypasses_menu = true
species = Minotaur
background = Hunter
default_autopickup = false
show_more = false
read_persist_options = false
<
local run = "@RUN@"
local mod = assert(loadfile("mila_bridge_" .. run .. "/client.lua"))()
local client = mod.new(run, 200)
local once = false
function ready()
    if once then return end
    once = true
    local turn=you.turns()
    local hp,maxhp=you.hp()
    client:request(turn,hp,maxhp,"emergency",{0,8,9},
        {level=you.where(),xl=you.xl(),enemies=0,danger=true,escape={
        stair_here=false,route_direction="n",route_distance=3,route_risk=0,
        alternate_direction="e",alternate_risk=10}})
    for n=1,50 do
        local value,status=client:poll(turn)
        if status~="pending" then
            crawl.stderr("MILA_QWEN_RESULT "..status.." "..tostring(value).." "..you.turns())
            return
        end
        -- Test fixture only. Production Lua polls once per ready() without sleep.
        crawl.delay(100)
    end
end
>
"""
def run_test(conf):
    binary=Path(conf["game"]["executable"])
    run=secrets.token_hex(8)
    with tempfile.TemporaryDirectory(prefix="qwen-probe-",dir=ROOT/"bridge/runs") as temp:
        game=Path(temp)
        for directory in ("home","rc","saves","morgue","macros"):(game/directory).mkdir(mode=0o700)
        (game/"dat").symlink_to(binary.parent.parent/"dat",target_is_directory=True)
        publisher=Publisher(game,run)
        shutil.copyfile(ROOT/"bridge/client.lua",publisher.directory/"client.lua")
        rc=game/"rc/probe.rc";rc.write_text(RC.replace("@RUN@",run))
        worker=AdvisorWorker(QwenAdvisor(conf),publisher,minimum_turn_interval=0,minimum_wall_interval=0,deadline=conf["advisor"]["timeout_seconds"])
        master,slave=pty.openpty()
        fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack("HHHH",45,120,0,0))
        env={k:v for k,v in os.environ.items() if not k.startswith("CRAWL_")}
        env.update(HOME=str(game/"home"),TERM="xterm-256color",XDG_CONFIG_HOME=str(game/"home/config"),XDG_DATA_HOME=str(game/"home/data"),XDG_CACHE_HOME=str(game/"home/cache"))
        cmd=[str(binary),"-dir",str(game),"-rcdir",str(game/"rc"),"-rc",str(rc),
             "-name","HybridQwenProbe","-species","Minotaur","-background","Hunter",
             "-morgue",str(game/"morgue"),"-macro",str(game/"macros"),"-no-player-bones","-no-gdb"]
        p=subprocess.Popen(cmd,cwd=game,env=env,stdin=slave,stdout=slave,stderr=subprocess.PIPE,start_new_session=True)
        os.close(slave)
        sel=selectors.DefaultSelector()
        sel.register(master,selectors.EVENT_READ,"tty")
        sel.register(p.stderr,selectors.EVENT_READ,"stderr")
        buf=b""; request=None; response=None; end=None
        log=ROOT/"logs"/f"qwen-roundtrip-{run}.log"
        try:
            with log.open("w") as out:
                def record(line):print(line,flush=True);out.write(line+"\n");out.flush()
                record("Qwen roundtrip "+run)
                deadline=time.monotonic()+45
                while time.monotonic()<deadline and p.poll() is None and end is None:
                    result=worker.poll(request.turn if request else None)
                    if result:
                        req,advice,status=result
                        response=(advice,status)
                        record(f"PYTHON {status} {advice}")
                    for key,_ in sel.select(0.02):
                        try:data=os.read(key.fd,65536)
                        except OSError:data=b""
                        if not data:sel.unregister(key.fileobj);continue
                        if key.data=="tty":continue
                        buf+=data
                        while b"\n" in buf:
                            raw,buf=buf.split(b"\n",1)
                            line=raw.decode(errors="replace").rstrip("\r")
                            record(line)
                            if line.startswith(PREFIXES):
                                request=parse_request(line)
                                if worker.submit(request)!="submitted":raise RuntimeError("request refused")
                            elif line.startswith("MILA_QWEN_RESULT "):end=line.split()
                if not (request and response and response[1]=="published" and end and end[1]=="received"
                        and int(end[2])==response[0].candidate and int(end[2]) in (8,9) and int(end[3])==request.turn):
                    raise RuntimeError(f"roundtrip failed {request=} {response=} {end=}")
                record("PASS actual Qwen candidate accepted in Lua; no game move.")
        finally:
            sel.close();os.close(master)
            if p.poll() is None:
                os.killpg(p.pid,signal.SIGTERM)
                try:p.wait(timeout=2)
                except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
            p.stderr.close();worker.close()
        print("Log:",log,flush=True)

if __name__=="__main__":
    conf=load_config()
    with temporary_service(conf) as log:
        print("Temporary local Ollama:",log,flush=True)
        warm=copy.deepcopy(conf)
        warm["advisor"]["timeout_seconds"]=conf["advisor"]["warmup_timeout_seconds"]
        preflight=QwenAdvisor(warm).choose(Request(secrets.token_hex(8),1,0,18,18,"probe",(0,)))
        print("Cold model preflight:",preflight,flush=True)
        if preflight.status!="ok":raise RuntimeError("cold model preflight failed")
        run_test(conf)
    print("Ollama and isolated game stopped.",flush=True)
