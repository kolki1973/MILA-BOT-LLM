"""Export measured observational episodes for later review/curation, not SFT labels."""
import argparse, json, sqlite3
from pathlib import Path
from advisor.learning import grade

def export(database, destination):
    database=Path(database).resolve()
    destination=Path(destination)
    destination.parent.mkdir(parents=True,exist_ok=True)
    conn=sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)
    conn.row_factory=sqlite3.Row
    counts={"safer":0,"worse":0,"mixed":0}
    episodes={}
    try:
        # Never overwrite previously curated material.
        with destination.open("x",encoding="utf-8") as out:
            for row in conn.execute("SELECT * FROM cases WHERE action_status='queued' ORDER BY run,turn,seq"):
                case=grade(row)
                if not case:continue
                key=(row["run"],case["actual_candidate"],case["outcome"])
                if row["turn"]-episodes.get(key,-1000)<30:continue
                episodes[key]=row["turn"]
                record={"schema":"mila_observed_episode_v1","review_required":True,
                        "not_optimal_action_label":True,"run":row["run"],"turn":row["turn"],
                        "reason":row["reason"],"level":row["level"],"context":json.loads(row["context"] or "{}"),
                        "offered":json.loads(row["candidates"]),"observed":case}
                out.write(json.dumps(record,ensure_ascii=False,separators=(",",":"))+"\n")
                counts[case["outcome"]]+=1
    finally:
        conn.close()
    return counts

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--database",default="experience/live/independent.sqlite3")
    p.add_argument("--output",required=True)
    args=p.parse_args()
    print(json.dumps(export(args.database,args.output),ensure_ascii=False))
