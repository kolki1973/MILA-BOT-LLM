"""Build the exact released adapter on its pinned Qwen base and import Q4_K_M."""
import os,sys,subprocess,shutil,signal,time,urllib.request,json,socket,hashlib
from pathlib import Path
from advisor.config import load_config,ROOT
from selflearn.model import V3
from selflearn.prepare import TRAIN
def run(args,env=None):
    subprocess.run([str(x) for x in args],check=True,cwd=ROOT,env=env)
def main(mode):
    conf=load_config()
    binary=conf["ollama"]["binary"];host=conf["ollama"]["host"]
    env={k:v for k,v in os.environ.items() if not k.startswith("OLLAMA_")}
    env.update(OLLAMA_HOST=host,OLLAMA_MODELS=conf["ollama"]["models"],OLLAMA_NO_CLOUD="1",
        HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1")
    if mode=="full":
        modeldir=TRAIN/"auto-jobs/bootstrap";modeldir.mkdir(parents=True,exist_ok=True)
        gguf=modeldir/"mila-v3-q4_K_M.gguf"
        if not gguf.exists():
            merged=modeldir/"merged";bf=modeldir/"model-bf16.gguf"
            py=TRAIN/".venv/bin/python";llama=TRAIN/"tools/llama.cpp"
            if not (merged/"mila-merge.json").exists():run([py,TRAIN/"scripts/export_continuation.py","--adapter","pilot-v003","--output",merged],env)
            if not bf.exists():
                run([py,llama/"convert_hf_to_gguf.py",merged,"--outfile",bf.with_suffix(".partial"),"--outtype","bf16"],env)
                bf.with_suffix(".partial").rename(bf)
            part=gguf.with_suffix(".partial")
            run([llama/"build/bin/llama-quantize",bf,part,"Q4_K_M","6"],env)
            with part.open("rb") as f:assert f.read(4)==b"GGUF"
            part.rename(gguf)
            shutil.rmtree(merged);bf.unlink()
        mf=modeldir/"Modelfile"
        params=json.loads((ROOT/"seed/params").read_text())
        with mf.open("w") as f:
            f.write("FROM "+str(gguf)+'\nTEMPLATE """'+(ROOT/"seed/template").read_text()+'"""\n')
            for k,v in params.items():
                for x in (v if isinstance(v,list) else [v]):f.write("PARAMETER "+k+" "+json.dumps(x,ensure_ascii=False)+"\n")
    with socket.socket() as sock:
        if sock.connect_ex(("127.0.0.1",11435))==0:raise RuntimeError("Port 11435 already in use; close the bot before installing")
    log=ROOT/"logs/install-ollama.log"
    with log.open("ab") as out:
        proc=subprocess.Popen([binary,"serve"],env=env,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
        try:
            for i in range(90):
                if proc.poll() is not None:raise RuntimeError("Ollama startup failed")
                try:
                    with urllib.request.urlopen("http://"+host+"/api/tags",timeout=1) as r:tags={x["name"] for x in json.load(r)["models"]}
                    break
                except OSError:time.sleep(1)
            else:raise RuntimeError("Ollama did not start")
            if mode=="full":
                if V3 not in tags:run([binary,"create",V3,"-f",mf],env)
                d=json.loads((Path(conf["ollama"]["models"])/"manifests/registry.ollama.ai/library/mila-qwen-dcss"/V3.split(":")[1]).read_text())
                with gguf.open("rb") as f:expected="sha256:"+hashlib.file_digest(f,"sha256").hexdigest()
                assert [l["digest"] for l in d["layers"] if l["mediaType"]=="application/vnd.ollama.image.model"]==[expected],"import digest mismatch"
            else:
                run([binary,"pull","qwen3:8b-q4_K_M"],env)
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid,signal.SIGTERM)
                try:proc.wait(10)
                except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
if __name__=="__main__":main(sys.argv[1])
