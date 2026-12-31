"""Read-only observational progress, not proof of model improvement."""
import collections
from contextlib import closing
import json
import sqlite3
import statistics
from pathlib import Path
from advisor.learning import grade
from bridge.protocol import CANDIDATES

ROOT=Path(__file__).resolve().parents[1]
def death_window(rows):
    depths=[];turns=[];killers=collections.Counter();deepest=0
    for row in rows:
        try:
            d=json.loads(row["data"])
            place=d.get("place","")
            if place.startswith("D:"):
                depth=int(place.split(":")[1]);depths.append(depth);deepest=max(deepest,depth)
            turns.append(int(d["turn"]))
            killers[d.get("killer") or d.get("ikiller") or "unknown"]+=1
        except (ValueError,TypeError,KeyError):continue
    return dict(deaths=len(rows),dungeon_deaths=len(depths),median_dungeon_death_depth=statistics.median(depths) if depths else None,
                deepest_dungeon_death=deepest or None,median_turn=statistics.median(turns) if turns else None,
                killers=dict(killers.most_common(5)))

def report(path):
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=10)) as c:
        c.row_factory=sqlite3.Row
        rows=c.execute("SELECT data FROM deaths ORDER BY rowid DESC LIMIT 40").fetchall()
        counts=collections.defaultdict(collections.Counter)
        terminal=0
        for row in c.execute("SELECT * FROM cases WHERE action_status='queued' AND actual_candidate>0 AND ((next_obs IS NOT NULL AND later_obs IS NOT NULL) OR terminal='death')"):
            case=grade(row)
            if not case:continue
            counts[CANDIDATES[case["actual_candidate"]]][case["outcome"]]+=1
            terminal+=bool(case.get("terminal_without_followup"))
        return dict(note="Observations only; death depth is not maximum run depth. Different seeds and equipment prevent causal comparisons.",
                    recent_20_deaths=death_window(rows[:20]),previous_20_deaths=death_window(rows[20:40]),
                    measured=sum(sum(v.values()) for v in counts.values()),immediate_terminal_observations=terminal,actions=dict(counts))

if __name__=="__main__":
    print(json.dumps(report(ROOT/"experience/live/independent.sqlite3"),ensure_ascii=False,indent=2))
