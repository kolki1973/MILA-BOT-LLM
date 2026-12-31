"""Run an offline continuation only on qualified data and exclusively owned GPU.
A model is activated atomically only after unchanged-template production checks.
"""
import argparse, collections, copy, datetime as dt, fcntl, json, os, secrets, shutil, signal, subprocess, sys, time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from selflearn.prepare import ROOT,TRAIN,STATE,atomic,load,sha,lines,inspect,write_snapshot,eligibility
from selflearn.model import active,manifest_path
from advisor.config import load_config
from advisor.local_service import temporary_service
from advisor.qwen import QwenAdvisor
from advisor import live_test,emergency_live_test
from bridge.protocol import Request

class Rejected(Exception):pass
class Busy(Exception):pass

def status(phase,**extra):
    value=dict(phase=phase,pid=os.getpid(),updated=dt.datetime.now().astimezone().isoformat(),**extra)
    atomic(STATE/"status.json",value)
    print(json.dumps(value,ensure_ascii=False),flush=True)

@contextmanager
def lock(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("a") as f:
        try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise Busy(f"occupied: {path}")
        yield

def exec_stage(cmd,log,timeout,env=None):
    with log.open("ab") as out:
        proc=subprocess.Popen([str(c) for c in cmd],cwd=TRAIN,env=env,stdin=subprocess.DEVNULL,
            stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
        try:
            if proc.wait(timeout)!=0:raise RuntimeError(f"stage exited {proc.returncode}; see {log}")
        except BaseException:
            if proc.poll() is None:
                os.killpg(proc.pid,signal.SIGTERM)
                try:proc.wait(20)
                except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
            raise

def preflight():
    if subprocess.run(["pgrep","-x","ollama|crawl"],stdout=subprocess.DEVNULL).returncode==0:
        raise Busy("game or Ollama already running; do not interrupt it")
    free=int(subprocess.check_output(["nvidia-smi","--query-gpu=memory.free","--format=csv,noheader,nounits"],text=True).splitlines()[0])
    if free<10240:raise Busy(f"GPU free {free} MiB < 10240 MiB")
    disk=shutil.disk_usage(TRAIN).free//2**30
    if disk<44:raise Busy(f"disk free {disk} GiB < 44 GiB")

def group_scores(results):
    groups=collections.defaultdict(list)
    for r in results:
        source=r["source"]
        group=source.split(":")[0]
        if group=="autolearn":
            # Each represented action separately, not just majority accuracy.
            group+=":"+str(r["expected"])
        groups[group].append(r)
    return {k:dict(n=len(v),correct=sum(x["actual"]==x["expected"] for x in v)) for k,v in groups.items()}

def quality(old,new,regression_count,timeout,rows=None):
    issues=[]
    if old["n"]!=new["n"] or old["valid"]!=old["n"] or new["valid"]!=new["n"]:issues.append("invalid model output or incomplete comparison")
    o=old["results"][:regression_count];n=new["results"][:regression_count]
    if len(o)!=regression_count or len(n)!=regression_count:issues.append("incomplete regression")
    count=lambda rows:sum(x["actual"]==x["expected"] for x in rows)
    if count(n)<max(count(o),int(.90*regression_count)):issues.append("regression accuracy deteriorated")
    if new["multi_correct"]<old["multi_correct"]:issues.append("multi-action accuracy deteriorated")
    if rows is not None:
        indices=[i for i,r in enumerate(rows[:regression_count]) if sum(c!=0 for c in r["meta"]["candidates"])>=2]
        if count([n[i] for i in indices])<count([o[i] for i in indices]):issues.append("regression multi-action accuracy deteriorated")
    o2=old["results"][regression_count:];n2=new["results"][regression_count:]
    for name,left,right in (("regression",o,n),("fresh action",o2,n2)):
        og,ng=group_scores(left),group_scores(right)
        if any(ng.get(k,{}).get("n")!=v["n"] or ng[k]["correct"]<v["correct"] for k,v in og.items()):
            issues.append(f"at least one {name} group deteriorated")
    if len(n2)<12 or count(n2)<max(count(o2)+1,(3*len(n2)+4)//5):
        issues.append("no demonstrated improvement on fresh held-out episodes")
    if new["median_s"]>max(1.0,2*old["median_s"]) or new["max_s"]>=timeout:
        issues.append("inference latency exceeds threshold")
    return issues

def deployment(job,tag,parent,gguf,directory,manifest,conf,env):
    # Reuse the previously verified native Ollama evaluator, not PyTorch likelihood.
    sys.path.insert(0,str(TRAIN/"scripts"))
    from deploy_v2_gguf import api,evaluate
    before=sha(manifest_path(parent))
    expected=sha(gguf)
    if sha(directory/"gate.jsonl")!=manifest["gate_sha256"]:raise RuntimeError("gate data changed")
    if sha(TRAIN/"data-v003/eval.jsonl")!=load(TRAIN/"data-v003/manifest.json")["sha256"]["eval.jsonl"]:
        raise RuntimeError("V3 regression file changed")
    rows=lines(directory/"gate.jsonl");fixed=lines(TRAIN/"data-v003/eval.jsonl")
    regression_count=manifest["regression_count"]
    if len(fixed)!=200 or rows[:200]!=fixed or len(rows)!=manifest["gate"] or regression_count<200:raise RuntimeError("incorrect gate dataset")
    conf["advisor"]["model"]=parent
    with temporary_service(conf):
        source=api("/api/show",{"model":parent})
        assert source["details"]["quantization_level"]=="Q4_K_M"
        modelfile=job/"Modelfile"
        with modelfile.open("x") as f:
            f.write("FROM "+str(gguf)+'\nTEMPLATE """'+source["template"]+'"""\n')
            for line in source["parameters"].splitlines():
                if line.strip():f.write("PARAMETER "+line.strip()+"\n")
        env2={k:v for k,v in env.items() if not k.startswith("OLLAMA_")}
        env2.update(OLLAMA_HOST=conf["ollama"]["host"],OLLAMA_NO_CLOUD="1")
        exec_stage([conf["ollama"]["binary"],"create",tag,"-f",modelfile],job/"import.log",300,env2)
        created=api("/api/show",{"model":tag})
        assert created["template"]==source["template"] and created["details"]["quantization_level"]=="Q4_K_M"
        def layers(model):
            return {x["mediaType"]:x["digest"] for x in load(manifest_path(model))["layers"]}
        a,b=layers(parent),layers(tag);a.pop("application/vnd.ollama.image.model")
        assert b.pop("application/vnd.ollama.image.model")=="sha256:"+expected and a==b
        assert sha(manifest_path(parent))==before
        results={}
        for model in (parent,tag):
            warm=copy.deepcopy(conf);warm["advisor"]["model"]=model;warm["advisor"]["timeout_seconds"]=90
            if QwenAdvisor(warm).choose(Request(secrets.token_hex(8),1,0,18,18,"probe",(0,))).status!="ok":
                raise RuntimeError("model warmup failed")
            results[model]=evaluate(model,rows)
            atomic(job/"comparison.json",results)
            if model==parent:api("/api/generate",{"model":model,"keep_alive":0})
        old,new=results[parent],results[tag]
        issues=quality(old,new,regression_count,conf["advisor"]["timeout_seconds"],rows)
        report=dict(accepted=False,parent=parent,candidate=tag,issues=issues,
            regression_count=regression_count,old=group_scores(old["results"]),new=group_scores(new["results"]),
            gguf_sha256=expected,manifest_sha256=sha(manifest_path(tag)))
        if not issues:
            conf["advisor"]["model"]=tag
            live_test.run_test(conf);emergency_live_test.run_test(conf)
            report["accepted"]=True
        atomic(job/"gate.json",report)
    assert sha(manifest_path(parent))==before
    if not report["accepted"]:raise Rejected("; ".join(issues))

def run():
    info,selected,replay,regression=inspect()
    if not info["eligible"]:
        status("collecting",**info);return False
    parent,previous,parent_job=active()
    with ExitStack() as stack:
        stack.enter_context(lock(TRAIN/"logs/pilot.lock"))
        for game in ("runtime","runtime-independent","runtime-independent-web"):
            stack.enter_context(lock(ROOT/game/".starter.lock"))
        preflight()
        # Snapshot again under lock: only one training process can claim a batch.
        info,selected,replay,regression=inspect()
        if not info["eligible"]:status("collecting",**info);return False
        stamp=dt.datetime.now().strftime("%Y%m%dT%H%M%S")+"-"+secrets.token_hex(3)
        job=TRAIN/"auto-jobs"/stamp;job.mkdir(parents=True,exist_ok=False)
        # Only pass intact prompts within the training context budget. Reject
        # entire overlength episodes, never truncate enemies or options.
        atomic(job/"selected.json",selected)
        env_check=dict(os.environ,HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1")
        exec_stage([TRAIN/".venv/bin/python",TRAIN/"scripts/check_autolearn_tokens.py",job/"selected.json",job/"checked.json"],job/"token-check.log",120,env_check)
        checked=load(job/"checked.json")
        keep=set(checked["accepted"])
        selected={k:[r for r in v if r["meta"]["anchor"] in keep] for k,v in selected.items()}
        issues,details=eligibility(selected["train"],selected["eval"])
        if issues:
            status("collecting",**dict(info,eligible=False,blockers=issues,**details),retry_after=time.time()+1800)
            return False
        directory,manifest=write_snapshot("data-auto-"+stamp,selected,replay,regression)
        tag=f"mila-qwen-dcss:auto-{stamp}-q4_K_M";adapter=f"pilot-auto-{stamp}"
        common=dict(job=stamp,model=tag,parent=parent,train=manifest["train"],eval=manifest["eval"],
            fresh_train=manifest["fresh_train"],fresh_eval=manifest["fresh_eval"],log=str(job))
        conf=load_config()
        env=os.environ.copy()
        env.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1",
            PYTHONDONTWRITEBYTECODE="1",PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True",TMPDIR=str(TRAIN/"tmp"))
        py=TRAIN/".venv/bin/python"
        train=[py,"-u",TRAIN/"scripts/train_next.py","--data-dir",directory.name,"--output",adapter,
            "--parent",previous,"--max-length","1536","--learning-rate","1e-5"]
        try:
            status("validating",**common)
            exec_stage(train+["--check-data"],job/"training.log",120,env)
            # Attempts, including rejected models, are not repeated on the same batch.
            old=load(STATE/"attempted.json",[]) or []
            atomic(STATE/"attempted.json",sorted(set(old)|set(manifest["anchors"])))
            status("training",**common)
            exec_stage(train,job/"training.log",3*3600,env)
            if not (TRAIN/"adapters"/adapter/"complete.ok").is_file():raise RuntimeError("incomplete trained adapter")
            status("merging",**common)
            merged=job/"merged"
            exec_stage([py,"-u",TRAIN/"scripts/export_continuation.py","--adapter",adapter,"--output",merged],job/"merge.log",1200,env)
            bf=job/"model-bf16.gguf";gguf=job/"model-q4_K_M.gguf"
            status("converting",**common)
            convert_env=dict(env,PYTHONPATH=str(TRAIN/"tools/llama.cpp/gguf-py"))
            exec_stage([py,"-u",TRAIN/"tools/llama.cpp/convert_hf_to_gguf.py",merged,"--outfile",bf,"--outtype","bf16"],job/"convert.log",1200,convert_env)
            lib=TRAIN/"tools/llama.cpp/build/bin"
            if not (lib/"llama-quantize").is_file():raise RuntimeError("llama.cpp quantizer missing; run install.sh")
            exec_stage([lib/"llama-quantize",bf,gguf,"Q4_K_M","6"],job/"quantize.log",1200,dict(env,LD_LIBRARY_PATH=str(lib)))
            with gguf.open("rb") as f:
                if f.read(4)!=b"GGUF" or gguf.stat().st_size<4*2**30:raise RuntimeError("invalid quantized model")
            atomic(job/"gguf.json",dict(sha256=sha(gguf),bytes=gguf.stat().st_size))
            # Only temporary artifacts created by THIS job, never existing adapters/saves/models.
            shutil.rmtree(merged);bf.unlink()
            status("comparing",**common)
            def overtime(sig,frame):raise TimeoutError("production comparison exceeded one hour")
            previous_alarm=signal.signal(signal.SIGALRM,overtime)
            signal.alarm(3600)
            try:deployment(job,tag,parent,gguf,directory,manifest,conf,env)
            finally:signal.alarm(0);signal.signal(signal.SIGALRM,previous_alarm)
            atomic(STATE/"active.json",dict(job=stamp,model=tag,adapter=adapter,previous_model=parent,
                gate_sha256=sha(job/"gate.json"),manifest_sha256=sha(manifest_path(tag))))
            status("accepted",**common);return True
        except Rejected as e:status("rejected",reason=str(e),**common);return False
        except KeyboardInterrupt:status("cancelled",**common);raise
        except Exception as e:status("failed",reason=str(e),retry_after=time.time()+1800,**common);return False

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",action="store_true",help="Train only when qualified. No live game is interrupted.")
    args=parser.parse_args()
    if args.run:
        try:run()
        except Busy as e:status("deferred",reason=str(e),retry_after=time.time()+1800)
    else:
        info,*_=inspect();model,adapter,job=active()
        print(json.dumps(dict(**info,active_model=model,active_adapter=adapter,last_job=load(STATE/"status.json")),indent=2,ensure_ascii=False))
if __name__=="__main__":
    def interrupted(signum,frame):raise KeyboardInterrupt
    for sig in (signal.SIGTERM,signal.SIGHUP):signal.signal(sig,interrupted)
    try:main()
    except KeyboardInterrupt:sys.exit(130)
