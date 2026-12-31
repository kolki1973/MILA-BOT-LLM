"""Own only the temporary Ollama service started by this test."""
from contextlib import contextmanager
import http.client
import os
from pathlib import Path
import signal
import socket
import subprocess
import tempfile
import time
from advisor.config import ROOT

@contextmanager
def temporary_service(config):
    conf=config["ollama"]
    if conf["host"]!="127.0.0.1:11435" or conf["cloud_enabled"]:
        raise ValueError("refusing non-local Ollama configuration")
    with socket.socket() as sock:
        sock.settimeout(0.5)
        if sock.connect_ex(("127.0.0.1",11435))==0:
            raise RuntimeError("port already in use; leave existing service alone")
    with tempfile.TemporaryDirectory(prefix="ollama-",dir=ROOT/"bridge/runs") as home:
        env={k:v for k,v in os.environ.items() if not k.startswith("OLLAMA_")}
        env.update(HOME=home,OLLAMA_HOST=conf["host"],OLLAMA_NO_CLOUD="1",
                   OLLAMA_MODELS=conf["models"],OLLAMA_NUM_PARALLEL="1",
                   OLLAMA_MAX_LOADED_MODELS="1",OLLAMA_NOPRUNE="1")
        log=ROOT/"logs"/f"ollama-advisor-{int(time.time())}.log"
        with log.open("wb") as out:
            proc=subprocess.Popen([conf["binary"],"serve"],env=env,cwd=home,
                                  stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
            try:
                deadline=time.monotonic()+45
                while time.monotonic()<deadline and proc.poll() is None:
                    conn=http.client.HTTPConnection("127.0.0.1",11435,timeout=0.5)
                    try:
                        conn.request("GET","/api/tags")
                        resp=conn.getresponse()
                        if resp.status==200:
                            import json
                            tags=json.loads(resp.read(262144))
                            if not any(m.get("name")==config["advisor"]["model"] for m in tags["models"]):
                                raise RuntimeError("configured local model not present")
                            break
                    except OSError:pass
                    finally:conn.close()
                    time.sleep(0.15)
                else:raise RuntimeError("Ollama service did not start")
                yield log
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid,signal.SIGTERM)
                    try:proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
