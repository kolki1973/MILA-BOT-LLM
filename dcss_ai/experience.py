"""Local, versioned observations for review and rule design (not training)."""
from datetime import datetime, timezone
from pathlib import Path
import json
import time
import uuid


def snapshot(game):
    """Only factual state already available to the player/bot."""
    state = {
        "in_game": game._in_game, "dead": game.is_dead,
        "exit_reason": game._exit_reason, "turn": game.turn,
        "place": game.place, "depth": game.depth, "xl": game.xl,
        "hp": game.hp, "max_hp": game.max_hp, "mp": game.mp,
        "max_mp": game.max_mp, "ac": game.ac, "ev": game.ev, "sh": game.sh,
        "position": list(game.position), "god": game.god,
        "species": game._species, "has_orb": game._has_orb, "status": list(game.status_effects),
        "input_mode": game._input_mode,
        "pending_prompt": game._pending_prompt,
        "ui_open": bool(game._current_menu or game._current_popup),
        "inventory": game.get_inventory(), "enemies": game.get_nearby_enemies(),
        "map": game.get_map(), "landmarks": game.get_landmarks(),
        "messages": game.get_messages(10),
    }
    # Deep copy mutable protocol fields before actions change them.
    return json.loads(json.dumps(state, ensure_ascii=False))


class ExperienceRecorder:
    def __init__(self, directory, model, *, source="live"):
        self.root = Path(directory)
        self.run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        folder = self.root / "runs"
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / (self.run_id + ".jsonl")
        self.model = model
        self.source = source
        self.step = 0
        self.write("run_start")

    def write(self, event, **fields):
        record = {"schema": 1, "utc": datetime.now(timezone.utc).isoformat(),
                  "run_id": self.run_id, "source": self.source,
                  "dcss_version": "0.35", "model": self.model,
                  "event": event, **fields}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def wrap(self, tools, game):
        def wrap_handler(name, handler):
            def observed(params):
                before = snapshot(game)
                self.step += 1
                step = self.step
                # A crash can be distinguished from an action never requested.
                self.write("action_start", step=step, tool=name,
                           args=params, before=before)
                start = time.monotonic()
                result = None
                error = None
                try:
                    result = handler(params)
                    return result
                except Exception as exc:
                    error = type(exc).__name__
                    raise
                finally:
                    after = snapshot(game)
                    self.write("action_end", step=step, tool=name,
                               after=after, elapsed_ms=round((time.monotonic()-start)*1000),
                               result=str(result)[:4000] if result is not None else None,
                               error=error,
                               turn_delta=after["turn"]-before["turn"] if before["in_game"] else None,
                               hp_delta=after["hp"]-before["hp"] if before["in_game"] else None)
            if hasattr(handler, "_default_msg"):
                observed._default_msg = handler._default_msg
            return observed
        return [{**tool, "handler": wrap_handler(tool["name"], tool["handler"])}
                for tool in tools]

    def finish(self, game, reason, usage=None):
        self.write("run_end", reason=reason, final=snapshot(game), usage=usage or {})


def export_cases(directory):
    """Export completed live action pairs as review cases, never executable rules."""
    root = Path(directory)
    dest = root / "review" / "lua-cases.jsonl"
    dest.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    temp = dest.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as out:
        for path in sorted((root / "runs").glob("*.jsonl")):
            pending = {}
            with path.open(encoding="utf-8") as f:
                for line in f:
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if row.get("source") != "live" or row.get("schema") != 1:
                        continue
                    if row.get("event") == "action_start":
                        pending[row["step"]] = row
                    elif row.get("event") == "action_end":
                        start = pending.pop(row["step"], None)
                        if not start or not start["before"]["in_game"]:
                            continue
                        before, after = start["before"], row["after"]
                        tags = []
                        if before["enemies"]:
                            tags.append("combat")
                        if before["max_hp"] and before["hp"] / before["max_hp"] <= .5:
                            tags.append("low_hp")
                        if before["status"]:
                            tags.append("status_effect")
                        if row["tool"] in ("go_upstairs", "go_downstairs", "navigate"):
                            tags.append("movement")
                        if row["turn_delta"] == 0:
                            tags.append("no_turn_advance")
                        if "timed out" in (row["result"] or "").lower():
                            tags.append("reported_timeout")
                        if row["error"] or after["dead"]:
                            tags.append("failure_or_death")
                        case = {"schema": 1, "run_id": row["run_id"], "step": row["step"],
                                "model": row["model"], "dcss_version": row["dcss_version"],
                                "review_required": True, "tags": tags, "before": before,
                                "action": {"tool": row["tool"], "args": start["args"]},
                                "after": after, "turn_delta": row["turn_delta"],
                                "hp_delta": row["hp_delta"], "error": row["error"],
                                "result": row["result"]}
                        out.write(json.dumps(case, ensure_ascii=False) + "\n")
                        count += 1
    temp.replace(dest)
    return dest, count


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Export observations for manual Lua-rule review")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    path, count = export_cases(args.directory)
    print(f"{count} live cases: {path}")
