"""Atomic production selection. V3 is the immutable fallback."""
import re
from selflearn.prepare import ROOT,TRAIN,STATE,load,sha
V3="mila-qwen-dcss:v003-q4_K_M-matched"
V3_ADAPTER="pilot-v003"
TAG_RE=r"mila-qwen-dcss:auto-[0-9]{8}T[0-9]{6}-[a-f0-9]{6}-q4_K_M"
JOB_RE=r"[0-9]{8}T[0-9]{6}-[a-f0-9]{6}"
def manifest_path(model):
    if model!=V3 and not re.fullmatch(TAG_RE,model):raise ValueError("unexpected model tag")
    return ROOT/"ollama/models/manifests/registry.ollama.ai/library/mila-qwen-dcss"/model.split(":")[1]
def active():
    try:
        p=load(STATE/"active.json")
        if not p:return V3,V3_ADAPTER,None
        job=p["job"]
        if not re.fullmatch(JOB_RE,job):raise ValueError("invalid active job")
        tag=f"mila-qwen-dcss:auto-{job}-q4_K_M"
        adapter=f"pilot-auto-{job}"
        if p["model"]!=tag or p["adapter"]!=adapter:raise ValueError("inconsistent active pointer")
        report_path=TRAIN/"auto-jobs"/job/"gate.json"
        if sha(report_path)!=p["gate_sha256"] or load(report_path)["accepted"] is not True:raise ValueError("missing accepted gate")
        path=manifest_path(tag)
        if sha(path)!=p["manifest_sha256"]:raise ValueError("manifest changed")
        manifest=load(path)
        for layer in manifest["layers"]+[manifest["config"]]:
            digest=layer["digest"]
            if not re.fullmatch(r"sha256:[a-f0-9]{64}",digest):raise ValueError("invalid blob digest")
            blob=ROOT/"ollama/models/blobs"/digest.replace(":","-")
            if blob.stat().st_size!=layer["size"]:raise ValueError("missing or incomplete model blob")
        if not (TRAIN/"adapters"/adapter/"complete.ok").is_file():raise ValueError("missing adapter")
        return tag,adapter,job
    except (OSError,ValueError,TypeError,KeyError):
        return V3,V3_ADAPTER,None
