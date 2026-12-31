from pathlib import Path
import json
import logging
from functools import lru_cache

@lru_cache(maxsize=1)
def database():
    try:
        data=json.loads((Path(__file__).resolve().parents[1]/"knowledge/monsters-0.35.json").read_text())["monsters"]
        if not isinstance(data,dict):raise ValueError("invalid monster index")
        return data
    except (OSError,ValueError,TypeError,KeyError) as exc:
        logging.getLogger(__name__).warning("Monster index unavailable; using live observations only: %s",exc)
        return {}

SPECIAL={
 "amaemon":"Poison plus summoned scorpions; avoid sustained exposure, prioritize curing, early disengagement.",
 "orange demon":"Reach and poison/weakness; do not assume one empty tile prevents attack.",
 "sixfirhy":"Burst-fast electric pursuer; plain repeated walking is often poor, consider checked blink/disable or a safe stair.",
 "kobold demonologist":"Summons can overwhelm; kill or disable summoner if clear, break line of sight early.",
 "smoke demon":"Smite and fire/steam at range; break line of sight, avoid prolonged retreat in open space.",
 "unseen horror":"If available and safe, equip identified see-invisible ring; otherwise checked retreat.",
 "basilisk":"Petrification is urgent, break line of sight or disable before immobilized.",
 "catoblepas":"Avoid petrifying dust; move to safe tile, do not linger.",
 "vault warden":"Can seal doors and stairs; stay outside and focus if safe.",
 "mara":"Dangerous illusions and fire; avoid fighting multiple copies.",
}
def profiles(context):
    db=database();result={}
    for enemy in context.get("enemies",[]) if isinstance(context.get("enemies"),list) else []:
        if len(result)>=8:break
        name=enemy.get("name","").casefold()
        rows=db.get(name)
        if not rows or name in result:continue
        row=rows[0]
        result[name]={k:row[k] for k in ("speed","hd","ac","ev","risk_tags","attack_flavours","spells","resistances","base_attacks","willpower")}
        result[name]["spells"]=[s for s in row["spells"] if s not in ("SPELL_WIZARD","SPELL_MAGICAL")][:10]
        if len(rows)>1:result[name]["note"]="multiple definitions; base variant shown"
        if name in SPECIAL:result[name]["counter"]=SPECIAL[name]
    return result
