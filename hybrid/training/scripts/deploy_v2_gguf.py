"""Create local, separately named production candidate and compare via Ollama."""
import copy, http.client, json, os, signal, statistics, subprocess, sys, time
from pathlib import Path
from advisor.config import load_config
from advisor.local_service import temporary_service
from advisor.qwen import QwenAdvisor, decode_candidate
from bridge.protocol import Request
from advisor import emergency_live_test, live_test
ROOT=Path(__file__).resolve().parents[1]
MODEL="mila-qwen-dcss:v002-q4_K_M"
BASE="qwen3:8b-q4_K_M"
OUT=ROOT/"models/Qwen3-8B-MILA-v002-merged"
def api(path,payload=None,timeout=90):
    conn=http.client.HTTPConnection("127.0.0.1",11435,timeout=timeout)
    try:
        conn.request("GET" if payload is None else "POST",path,None if payload is None else json.dumps(payload).encode(),{"Content-Type":"application/json"})
        r=conn.getresponse(); data=r.read()
        if r.status!=200:raise RuntimeError(f"HTTP {r.status} {data[:500]}")
        return json.loads(data)
    finally:conn.close()
def evaluate(model,rows):
    correct=valid=multi=multi_correct=0; times=[]; results=[]
    for i,row in enumerate(rows):
        meta=row["meta"]; candidates=meta["candidates"]
        payload={"model":model,"stream":False,"think":False,"keep_alive":-1,
                 "format":{"type":"object","properties":{"candidate":{"type":"integer","enum":candidates}},"required":["candidate"],"additionalProperties":False},
                 "options":{"temperature":0,"num_ctx":4096,"num_predict":32},"messages":row["messages"][:2]}
        start=time.monotonic(); value=None; err=None
        try:
            r=api("/api/chat",payload)
            if r.get("done") is not True:raise ValueError("incomplete")
            value=decode_candidate(r["message"]["content"],candidates);valid+=1
        except (OSError,ValueError,RuntimeError,KeyError) as e:err=str(e)
        elapsed=time.monotonic()-start;times.append(elapsed)
        ok=value==meta["label"];correct+=int(ok)
        if sum(x!=0 for x in candidates)>=2:multi+=1;multi_correct+=int(ok)
        results.append({"source":meta["source"],"family":meta["family"],"expected":meta["label"],"actual":value,"seconds":elapsed,"error":err})
        if (i+1)%10==0 or err:print("EVAL",model,i+1,"correct",correct,"valid",valid,"sec",round(elapsed,2),flush=True)
    return {"n":len(rows),"valid":valid,"correct":correct,"multi_n":multi,"multi_correct":multi_correct,"median_s":statistics.median(times),"max_s":max(times),"results":results}
