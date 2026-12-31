"""Non-causal, measured feedback from checked commands.

A short follow-up verifies progress; a later follow-up supplies the label.
The observation includes other actions and enemy RNG. It is not a reward
for the initial action in isolation and never changes the offered candidates.
"""
import json
from bridge.protocol import CANDIDATES

STATUS_FLAGS=("poisoned","confused","petrifying","invisible_suspected","mesmerised","anchored")
RESOURCE_FLAGS=("heal_wounds","curing","teleportation","haste","retreat_committed","blinking","cancellation","fear","butterflies","fog")

def _obs(raw,turn,minimum,maximum):
    if not raw:return None
    d=json.loads(raw)
    if not isinstance(d,dict):return None
    t,h,m,v=d.get("turn"),d.get("hp"),d.get("max_hp"),d.get("visible")
    if any(type(x) is not int for x in (t,h,m,v)):return None
    if not (minimum<=t-turn<=maximum and 0<h<=m and v>=0 and type(d.get("danger")) is bool):return None
    return d

def grade(row):
    """Require a checked, offered action and actual turn advancement."""
    try:
        candidate=row["actual_candidate"]
        if row["action_status"]!="queued" or candidate not in CANDIDATES or candidate<=0:return None
        if candidate not in json.loads(row["candidates"] or "[]"):return None
        turn=row["turn"]
        first=_obs(row["next_obs"],turn,1,3)
        if not 0<row["hp"]<=row["max_hp"]:return None
        # The final native command can kill us before another observation.
        # Only an exact confirmed terminal event qualifies; no invented HP.
        if not first:
            if row["next_obs"] or row["later_obs"] or row["terminal"]!="death" or row["outcome_turn"]!=turn:
                return None
            return dict(outcome="worse",actual_candidate=candidate,actual=CANDIDATES[candidate],
                        source=row["action_source"],hp_before=[row["hp"],row["max_hp"]],
                        hp_after=None,visible_after=None,danger_after=None,turns=0,
                        death_nearby=True,level=row["level"],level_after=None,terminal_without_followup=True)
        last=_obs(row["later_obs"],turn,8,20)
        death=row["terminal"]=="death" and type(row["outcome_turn"]) is int and first["turn"]<=row["outcome_turn"]<=turn+12
        if not death and not last:return None
        old=row["hp"]/row["max_hp"]
        final=(last or first)
        delta=final["hp"]/final["max_hp"]-old
        if death or delta<=-.20 or final["hp"]/final["max_hp"]<=.20:
            outcome="worse"
        elif not final["danger"] and delta>=-.10:
            outcome="safer"
        elif delta>=.15 and final["visible"]<=(row["visible_enemies"] or 0) and final["hp"]/final["max_hp"]>.35:
            outcome="safer"
        else:
            outcome="mixed"
        return dict(outcome=outcome,actual_candidate=candidate,
                    actual=CANDIDATES[candidate],source=row["action_source"],
                    hp_before=[row["hp"],row["max_hp"]],hp_after=[final["hp"],final["max_hp"]],
                    visible_after=final["visible"],danger_after=final["danger"],
                    turns=(row["outcome_turn"] if death else final["turn"])-turn,
                    death_nearby=bool(death),level=row["level"],level_after=final.get("level"))
    except (ValueError,TypeError,KeyError,IndexError,ZeroDivisionError):
        return None

def _enemies(context):
    return {str(e["name"]).casefold():e for e in context.get("enemies",[])
            if isinstance(e,dict) and e.get("name")}

def _branch(level):
    return str(level or "").partition(":")[0]

def _depth(level):
    try:return int(str(level).split(":")[1])
    except (ValueError,IndexError):return 0

def feedback(request,rows,limit=4):
    ctx=request.context or {}
    enemies=_enemies(ctx)
    scored=[]
    for row in rows:
        try:
            if row["actual_candidate"] not in request.candidates:continue
            case=grade(row)
            if not case:continue
            prior=json.loads(row["context"] or "{}")
            other=_enemies(prior)
            overlap=set(enemies)&set(other)
            # No unrelated monster examples; same danger signature when
            # no enemy is visible in an invisible/poisoned encounter.
            if enemies and not overlap:continue
            if not enemies and other:continue
            if not enemies and not any(ctx.get(f) and prior.get(f) for f in STATUS_FLAGS):continue
            hp_gap=abs(request.hp/request.max_hp-row["hp"]/row["max_hp"])
            if hp_gap>.30:continue
            status_diff=sum(bool(ctx.get(f))!=bool(prior.get(f)) for f in STATUS_FLAGS)
            if status_diff>1 or any(bool(ctx.get(f))!=bool(prior.get(f)) for f in ("mesmerised","anchored")):continue
            resource_diff=sum(bool(ctx.get(f))!=bool(prior.get(f)) for f in RESOURCE_FLAGS)
            count_gap=abs((request.visible_enemies or 0)-(row["visible_enemies"] or 0))
            score=(4*len(overlap)+2*(_branch(request.level)==_branch(row["level"]))
                   - .2*abs(_depth(request.level)-_depth(row["level"]))
                   - 5*hp_gap - status_diff*2 - .35*resource_diff - .5*count_gap)
            case["enemy_overlap"]=sorted(overlap)[:5]
            case["visible_before"]=row["visible_enemies"]
            scored.append((score,row["run"],row["turn"],case))
        except (ValueError,TypeError,KeyError,AttributeError):continue
    scored.sort(key=lambda i:i[0],reverse=True)
    found=[];episodes={}
    for score,run,turn,case in scored:
        if any(abs(turn-t)<30 for t in episodes.get(run,[])):continue
        episodes.setdefault(run,[]).append(turn)
        found.append(case)
        if len(found)>=limit:break
    return found


# Only well-matched, independent runs can influence the optional no-advice
# fallback. A favorable observation is not proof of optimal play.
FALLBACK_IDS={1,10,11,12,13,14,15,42,43,44,45}

def action_evidence(request,rows,limit=6):
    ctx=request.context or {}
    enemies=_enemies(ctx); groups={}; ranks={}
    for row in rows:
        try:
            cid=row["actual_candidate"]
            if cid not in request.candidates:continue
            case=grade(row)
            if not case:continue
            prior=json.loads(row["context"] or "{}")
            other=_enemies(prior)
            if _branch(request.level)!=_branch(row["level"]):continue
            if abs(_depth(request.level)-_depth(row["level"]))>3:continue
            if enemies and not set(enemies)&set(other):continue
            if not enemies and (other or not any(ctx.get(f) and prior.get(f) for f in STATUS_FLAGS)):continue
            if any(bool(ctx.get(f))!=bool(prior.get(f)) for f in STATUS_FLAGS):continue
            if abs((request.visible_enemies or 0)-(row["visible_enemies"] or 0))>1:continue
            gap=abs(request.hp/request.max_hp-row["hp"]/row["max_hp"])
            if gap>.20:continue
            resource_diff=sum(bool(ctx.get(f))!=bool(prior.get(f)) for f in RESOURCE_FLAGS)
            if resource_diff>2:continue
            if cid in (18,45) and bool(ctx.get("blocked_shots"))!=bool(prior.get("blocked_shots")):continue
            if cid==45 and not prior.get("blocked_shots"):continue
            if cid==42 and not any(e.get("fearable") for e in other.values()):continue
            # One best-matching sample per run and candidate, not many
            # correlated actions of the same character.
            k=(cid,row["run"])
            rank=(len(set(enemies)&set(other)), -gap,-resource_diff,-abs(_depth(request.level)-_depth(row["level"])))
            if k not in ranks or rank>ranks[k]:
                ranks[k]=rank;groups[k]=case["outcome"]
        except (ValueError,TypeError,KeyError,AttributeError,ZeroDivisionError):continue
    totals={}
    for (cid,run),outcome in groups.items():
        counts=totals.setdefault(cid,dict(candidate=cid,runs=0,safer=0,worse=0,mixed=0))
        counts["runs"]+=1;counts[outcome]+=1
    for counts in totals.values():
        counts["score"]=round((counts["safer"]-counts["worse"])/(counts["runs"]+4),3)
    evidence=sorted(totals.values(),key=lambda x:(x["runs"]>=3,abs(x["score"]),x["runs"]),reverse=True)
    return evidence[:limit]

def experience_preference(evidence):
    # No weight mutation; never invent or unlock an action. This fallback
    # requires multiple distinct runs on BOTH sides of the comparison.
    good=[e for e in evidence if e["candidate"] in FALLBACK_IDS and e["runs"]>=3
          and e["safer"]>=3 and e["worse"]==0 and e["safer"]/e["runs"]>=.75]
    bad=[e for e in evidence if e["runs"]>=3 and e["worse"]>=2 and e["score"]<0]
    if not good or not bad:return None
    return max(good,key=lambda e:(e["score"],e["runs"]))["candidate"]
