"""Read-only live audit and immutable versioned training snapshots."""
import collections, hashlib, json, os, random, re
from pathlib import Path
from selflearn.dataset import read_rows, candidates, SAFE_IDS
from bridge.protocol import CANDIDATES

ROOT=Path(__file__).resolve().parents[1]
TRAIN=ROOT/"training"
STATE=ROOT/"experience/selflearn"
DATABASE=ROOT/"experience/live/independent.sqlite3"
REPLAY=TRAIN/"data-v003"
MIN_TRAIN=100
MIN_EVAL=12
MIN_COMPARE=8
def sha(path):
    with Path(path).open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def load(path,default=None):
    if not Path(path).is_file():return default
    return json.loads(Path(path).read_text())
def atomic(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    t=path.with_name(path.name+f".{os.getpid()}.tmp")
    with t.open("x") as f:
        json.dump(data,f,indent=2,ensure_ascii=False);f.write("\n");f.flush();os.fsync(f.fileno())
    os.replace(t,path)
def lines(path):
    return [json.loads(l) for l in Path(path).read_text().splitlines() if l.strip()]
def source(a):return f'{a["run"]}:{a["seq"]}'
def identity(row):
    u=json.loads(row["messages"][1]["content"]);u.pop("turn",None)
    return json.dumps(u,sort_keys=True)
def row_for(a,label,evidence,split,system):
    choices=[i for i in a["offered"] if i==0 or i in SAFE_IDS]
    assert label in choices and len(choices)>=3
    ctx=a["context"]
    obs=dict(game="Dungeon Crawl Stone Soup 0.35.0",turn=a["turn"],hp=a["hp"],max_hp=a["max_hp"],
        reason="critical",options={str(k):CANDIDATES[k] for k in choices},level=a["level"],
        visible_enemies=a["visible"],danger=True,live=ctx)
    # No later HP, death or reward in the prompt. XL was not stored: do not invent it.
    return {"messages":[{"role":"system","content":system},{"role":"user","content":json.dumps(obs,separators=(",",":"))},
        {"role":"assistant","content":json.dumps({"candidate":label},separators=(",",":"))}],
        "meta":{"split":split,"source":"autolearn:"+source(a),"family":"observed_"+CANDIDATES[label],
        "group":"observed_weak","label":label,"candidates":choices,"run":a["run"],"anchor":source(a),
        "origin":"weak observed preference, not verified counterfactual","evidence":evidence}}
def balanced(items,seen,system,split,used_identities):
    # First use one episode per run; cap at four, so longer runs do not dominate.
    per=collections.defaultdict(list)
    for a,l,e in items:
        if source(a) not in seen:per[a["run"]].append((a,l,e))
    labels=collections.Counter(l for seq in per.values() for _,l,_ in seq)
    for seq in per.values():
        seq.sort(key=lambda t:(t[2]["kind"]!="comparative",labels[t[1]],t[0]["turn"]))
    out=[]
    for i in range(4):
        for run,seq in sorted(per.items()):
            if len(seq)<=i:continue
            a,l,e=seq[i]
            row=row_for(a,l,e,split,system);key=identity(row)
            if key in used_identities:continue
            out.append(row);used_identities.add(key)
    return out
def eligibility(train,eval_rows):
    issues=[]
    counts=collections.Counter(r["meta"]["label"] for r in train)
    ev=collections.Counter(r["meta"]["label"] for r in eval_rows)
    comp=sum(r["meta"]["evidence"]["kind"]=="comparative" for r in train)
    if len(train)<MIN_TRAIN:issues.append(f"{len(train)}/{MIN_TRAIN} new train episodes")
    if len(eval_rows)<MIN_EVAL:issues.append(f"{len(eval_rows)}/{MIN_EVAL} independent held-out episodes")
    if sum(v>=15 for v in counts.values())<2:issues.append("less than two adequately represented distinct actions (15 each)")
    if train and max(counts.values())/len(train)>.85:issues.append("one action exceeds 85% of training labels")
    if sum(v>=3 for v in ev.values())<2:issues.append("held-out set lacks at least two actions (3 each)")
    if comp<MIN_COMPARE:issues.append(f"{comp}/{MIN_COMPARE} matched comparative observations; avoid rule-only training")
    if len({r["meta"]["run"] for r in eval_rows})<6:issues.append("less than six held-out run IDs")
    return issues,dict(train_actions=dict(counts),eval_actions=dict(ev),comparative_train=comp)
def inspect():
    previous=load(STATE/"attempted.json",[]) or []
    base=load(REPLAY/"manifest.json")
    for filename,digest in base["sha256"].items():
        if sha(REPLAY/filename)!=digest:raise ValueError("fixed V3 data hash mismatch")
    old_train=lines(REPLAY/"train.jsonl");old_eval=lines(REPLAY/"eval.jsonl")
    system=old_train[0]["messages"][0]["content"]
    # Retain previously accepted real experience when continuing from its
    # adapter. Follow the verified acceptance chain, never a rejected job.
    from selflearn.model import active
    _,_,accepted_job=active()
    seen_jobs=set()
    prior_train=[]
    prior_eval=[]
    while accepted_job and accepted_job not in seen_jobs:
        seen_jobs.add(accepted_job)
        d=TRAIN/("data-auto-"+accepted_job)
        m=load(d/"manifest.json")
        gate=load(TRAIN/"auto-jobs"/accepted_job/"gate.json")
        if not gate or not gate.get("accepted") or not m:raise ValueError("accepted training lineage missing")
        for f,digest in m["sha256"].items():
            if sha(d/f)!=digest:raise ValueError("accepted replay hash mismatch")
        if sha(d/"gate.jsonl")!=m["gate_sha256"]:raise ValueError("accepted gate hash mismatch")
        prior_train.extend(r for r in lines(d/"train.jsonl") if r["meta"]["source"].startswith("autolearn:"))
        prior_eval.extend(r for r in lines(d/"gate.jsonl") if r["meta"]["source"].startswith("autolearn:"))
        parent=gate["parent"]
        match=re.fullmatch(r"mila-qwen-dcss:auto-([0-9]{8}T[0-9]{6}-[a-f0-9]{6})-q4_K_M",parent)
        accepted_job=match.group(1) if match else None
    def unique(rows):
        distinct={}
        for r in rows:distinct.setdefault(identity(r),r)
        return list(distinct.values())
    old_train=unique(old_train+prior_train)
    # Keep the original V3 bank first, followed by earlier accepted held-out cases.
    old_eval=unique(old_eval+prior_eval)
    identities={identity(r) for r in old_train+old_eval}
    rows=read_rows(DATABASE)
    old_runs={r["meta"]["group"] for r in old_train+old_eval if re.fullmatch(r"[a-f0-9]{16}",str(r["meta"].get("group","")))}
    # V3 real runs are completely excluded, including comparison evidence.
    grouped=candidates([r for r in rows if r["run"] not in old_runs])
    selected={k:balanced(grouped[k],set(previous),system,k,identities) for k in ("train","eval")}
    issues,details=eligibility(selected["train"],selected["eval"])
    status=dict(eligible=not issues,measured=len(rows),run_ids=len({r["run"] for r in rows}),
        multi_offered=sum(len(set(r["offered"])&SAFE_IDS)>=2 for r in rows),
        total_labels={k:len(v) for k,v in grouped.items()},
        fresh_train=len(selected["train"]),fresh_eval=len(selected["eval"]),attempted=len(previous),
        blockers=issues,**details)
    return status,selected,old_train,old_eval
def write_snapshot(name,selected,old_train,old_eval):
    if not re.fullmatch(r"data-auto-[A-Za-z0-9-]+",name):raise ValueError("invalid version")
    directory=TRAIN/name
    directory.mkdir()
    rng=random.Random(3542)
    fresh=selected["train"];heldout=selected["eval"]
    # Preserve earlier knowledge using fixed V3 examples. Entire V3 evaluation
    # bank remains separate from training and is also used for production gating.
    fixed=[r for r in old_train if not r["meta"]["source"].startswith("autolearn:")]
    learned=[r for r in old_train if r["meta"]["source"].startswith("autolearn:")]
    train=fresh+rng.sample(fixed,min(len(fixed),max(120,min(400,3*len(fresh)))))+rng.sample(learned,min(200,len(learned)))
    rng.shuffle(train)
    eval_rows=heldout+rng.sample(old_eval,min(60,len(old_eval)))
    gate=old_eval+heldout
    for name,rows in [("train",train),("eval",eval_rows),("gate",gate)]:
        with (directory/f"{name}.jsonl").open("x") as f:
            for row in rows:f.write(json.dumps(row,ensure_ascii=False,separators=(",",":"))+"\n")
    manifest={"train":len(train),"eval":len(eval_rows),"fresh_train":len(fresh),"fresh_eval":len(heldout),
        "historical_audit":len(fresh)+len(heldout),"gate":len(gate),"regression_count":len(old_eval),"gate_sha256":sha(directory/"gate.jsonl"),
        "anchors":[r["meta"]["anchor"] for r in fresh+heldout],
        "sha256":{k:sha(directory/k) for k in ("train.jsonl","eval.jsonl")},
        "note":"Run-ID split, not verified seed independence. Weak observations, not causal rewards. Fixed V3 replay; qualify on held-out real data and full V3 regression."}
    atomic(directory/"manifest.json",manifest)
    return directory,manifest
if __name__=="__main__":
    result,*_=inspect();print(json.dumps(result,indent=2,ensure_ascii=False))
