"""Conservative weak preference labels from observed, checked, compared outcomes.
No inference from a single victory/death. Runs, not individual rows, are split.
Actual seeds/inventory completeness are not guaranteed: weak labels, not truth.
"""
import collections, hashlib, json, random, sqlite3
from pathlib import Path
from advisor.learning import grade, STATUS_FLAGS, RESOURCE_FLAGS
from bridge.protocol import CANDIDATES, validate_context

SAFE_IDS={1,10,11,12,13,14,15,16,17,18,27,35,36,37,38,39,40,41,42,43,44,45}
def read_rows(database):
    conn=sqlite3.connect(Path(database).resolve().as_uri()+"?mode=ro",uri=True,timeout=10)
    conn.row_factory=sqlite3.Row
    out=[]
    try:
        for r in conn.execute("SELECT * FROM cases WHERE reason='critical' AND action_status='queued' AND actual_candidate>0 AND ((next_obs IS NOT NULL AND later_obs IS NOT NULL) OR terminal='death') ORDER BY rowid"):
            g=grade(r)
            if not g or g["actual_candidate"] not in SAFE_IDS: continue
            try:
                ctx=json.loads(r["context"]); offered=tuple(json.loads(r["candidates"]))
                if not 0<r["hp"]<=r["max_hp"] or 0 not in offered or len(set(offered))!=len(offered) or any(type(c) is not int or c not in CANDIDATES for c in offered):continue
                validate_context(ctx)
                names=frozenset(str(e["name"]).casefold() for e in ctx.get("enemies",[]) if e.get("name"))
                if not names and not any(ctx.get(f) for f in STATUS_FLAGS):continue
                level=str(r["level"]).split(":");depth=int(level[-1]) if len(level)>1 else 0
                near=sum(max(abs(e.get("x",99)),abs(e.get("y",99)))<=2 for e in ctx.get("enemies",[]))
                threat=max((e.get("threat",0) or 0 for e in ctx.get("enemies",[])),default=0)
                out.append(dict(run=r["run"],seq=r["seq"],turn=r["turn"],hp=r["hp"],max_hp=r["max_hp"],level=r["level"],visible=r["visible_enemies"],context=ctx,offered=offered,
                    action=g["actual_candidate"],outcome=g["outcome"],names=names,depth=depth,branch=level[0],near=near,threat=threat,
                    flags=tuple(bool(ctx.get(f)) for f in STATUS_FLAGS),resources=tuple(bool(ctx.get(f)) for f in RESOURCE_FLAGS),
                    blocked=bool(ctx.get("blocked_shots")),fraction=r["hp"]/r["max_hp"]))
            except (ValueError,TypeError,KeyError,AttributeError):continue
    finally:conn.close()
    return out

def split_of(run):
    return "eval" if int(hashlib.sha256(("mila-selflearn-v1:"+run).encode()).hexdigest()[:8],16)%5==0 else "train"

def match(a,b):
    if a["run"]==b["run"] or a["branch"]!=b["branch"] or abs(a["depth"]-b["depth"])>2:return False
    if a["flags"]!=b["flags"] or a["blocked"]!=b["blocked"]:return False
    if abs(a["fraction"]-b["fraction"])>.18 or abs(a["near"]-b["near"])>1 or abs(a["visible"]-b["visible"])>1:return False
    if abs(a["threat"]-b["threat"])>1:return False
    if a["names"] and not a["names"]&b["names"] or not a["names"] and b["names"]:return False
    if sum(x!=y for x,y in zip(a["resources"],b["resources"]))>1:return False
    return True

def compare(anchor,pool):
    # At most one observation per candidate per other run. Prefer closest match,
    # irrespective of whether the result was favorable.
    offered=set(anchor["offered"])&SAFE_IDS
    chosen={}
    for b in pool:
        if b["action"] not in offered or not match(anchor,b):continue
        k=(b["action"],b["run"])
        rank=(len(anchor["names"]&b["names"]),-abs(anchor["fraction"]-b["fraction"]),
              -abs(anchor["near"]-b["near"]),-abs(anchor["depth"]-b["depth"]),-b["turn"])
        if k not in chosen or rank>chosen[k][0]:chosen[k]=(rank,b)
    grouped=collections.defaultdict(list)
    for (cid,_),(_,b) in chosen.items():grouped[cid].append(b)
    evidence={}
    for cid,items in grouped.items():
        n=len(items);good=sum(b["outcome"]=="safer" for b in items);bad=sum(b["outcome"]=="worse" for b in items)
        evidence[cid]=dict(runs=n,safer=good,worse=bad,mixed=n-good-bad,
            score=(good-bad)/(n+4),examples=[f'{b["run"]}:{b["seq"]}' for b in items])
    # Require repeated favorable outcomes and a competing action with
    # multiple measured unfavorable outcomes. Labels remain weak preferences.
    good=[(cid,e) for cid,e in evidence.items() if e["runs"]>=3 and e["safer"]>=3 and e["worse"]==0 and e["safer"]/e["runs"]>=.60]
    bad=[(cid,e) for cid,e in evidence.items() if e["runs"]>=3 and e["worse"]>=2 and e["score"]<0]
    if not good or not bad:return None
    good.sort(key=lambda t:(t[1]["score"],t[1]["runs"]),reverse=True)
    label=good[0][0]
    if any(cid!=label and e["score"]>=good[0][1]["score"] for cid,e in evidence.items() if e["runs"]>=3):return None
    # Actual anchor cannot contradict the label. If anchor used the winning
    # action it must have had a favorable result; a losing actual result is
    # evidence only when the chosen episode matches the observed bad alternative.
    if not (anchor["action"]==label and anchor["outcome"]=="safer" or
            anchor["outcome"]=="worse" and anchor["action"] in {c for c,_ in bad}):return None
    return label,evidence

def rule_label(a):
    """High-level tactical heuristic, never treated as measured counterfactual."""
    c=a["context"]; offered=set(a["offered"]); hp=a["fraction"]
    poison=c.get("poison_survival")
    serious_poison=c.get("poisoned") and isinstance(poison,(int,float)) and poison<=a["max_hp"]*.55
    if 13 in offered and (serious_poison or c.get("confused")):return 13,"checked cure for severe poison/confusion"
    if 12 in offered and hp<=.40:return 12,"checked healing at low HP"
    if 15 in offered and (c.get("mesmerised") or c.get("anchored")):return 15,"checked cancellation of disabling status"
    if 1 in offered and not (c.get("anchored") or c.get("mesmerised") or c.get("confused") or c.get("petrifying")):
        if a["threat"]>=2 and (hp<=.80 or a["near"]>=2 or a["threat"]>=3 and a["visible"]>=2):
            return 1,"checked retreat under strong pressure"
    if 18 in offered and hp>=.85 and (a["threat"]==0 and 1<=a["visible"]<=2 or a["threat"]<=1 and a["visible"]==1) and not any(a["flags"]) and not a["blocked"] and c.get("recent_hp_loss",0)<=max(1,a["max_hp"]*.05):
        return 18,"checked shot against exclusively weak enemies, healthy"
    return None

def candidates(rows):
    results={"train":[],"eval":[]}
    pools={s:[r for r in rows if split_of(r["run"])==s] for s in results}
    for split,pool in pools.items():
        by_name=collections.defaultdict(list)
        for r in pool:
            for n in r["names"] or {"__status__"}:by_name[n].append(r)
        episode_candidates=[]
        for a in pool:
            if len(set(a["offered"])&SAFE_IDS)<2 or a["outcome"]=="mixed":continue
            grouped={ (b["run"],b["seq"]):b for n in a["names"] or {"__status__"} for b in by_name[n] }
            c=compare(a,grouped.values())
            if c:
                label,evidence=c
                evidence={"kind":"comparative","observations":evidence}
            else:
                r=rule_label(a)
                if not r:continue
                label,rationale=r
                if not (a["action"]==label and a["outcome"]=="safer" or a["action"]!=label and a["outcome"]=="worse"):continue
                evidence={"kind":"rule_supported_observation","rationale":rationale,"actual":a["action"],"outcome":a["outcome"]}
            episode_candidates.append((a,label,evidence))
        # Prefer actual cross-run comparisons over weak rule labels when
        # overlapping episodes compete. Never relax the eligibility gate.
        last=collections.defaultdict(list)
        episode_candidates.sort(key=lambda t:(t[2]["kind"]!="comparative",t[0]["turn"]))
        for a,label,evidence in episode_candidates:
            if any(abs(a["turn"]-t)<30 for t in last[a["run"]]):continue
            last[a["run"]].append(a["turn"])
            results[split].append((a,label,evidence))
    return results

if __name__=="__main__":
    rows=read_rows(Path(__file__).resolve().parents[1]/"experience/live/independent.sqlite3")
    result=candidates(rows)
    print("observations",len(rows),"weak comparative labels",{k:len(v) for k,v in result.items()})
    for k,v in result.items():print(k,collections.Counter(label for _,label,_ in v),len({a["run"] for a,_,_ in v}),collections.Counter(e["kind"] for _,_,e in v))
