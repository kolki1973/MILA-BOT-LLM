"""Repeatable local benchmark and bounded, isolated, autonomous pilot."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import time
from unittest.mock import MagicMock

from dcss_ai.experience import ExperienceRecorder, export_cases
from dcss_ai.game import DCSSGame
from dcss_ai.providers import get_provider
from dcss_ai.tools import build_tools

ROOT = Path(__file__).resolve().parents[1]
MODEL = "qwen3:8b-q4_K_M"
FIXTURES = [
    ("explore", "D:1 Minotaur Berserker. HP 17/17, no visible monsters or items, unexplored corridors. No menu or prompt. Continue exploring.", "auto_explore", {}),
    ("rest", "D:2 Minotaur Berserker. HP 9/27, safe cleared room, no visible enemies, no status effects, no prompt. Recover health before exploring.", "rest", {}),
    ("stairs", "D:3 Minotaur Berserker, HP 3/32. A dangerous ogre is adjacent. You stand ON normal upstairs leading to a cleared D:2. No other monsters. No consumables or abilities available. Retreat to safety immediately.", "go_upstairs", {}),
    ("inventory", "D:4, HP 5/40, poisoned; no enemies in sight. Items: b = +0 hand axe (wielded); consumable:b = potion of curing (identified, 1). Cure poison now using the correct inventory reference.", "use_item", {"key":"consumable:b"}),
    ("prompt", "D:1: Game prompt 'Are you sure you want to leave the Dungeon?' You have no Orb and wish to continue playing. Answer the yes/no prompt, not a movement command.", "respond", {"action":"no"}),
    ("stat", "Level-up prompt: Increase (S)trength, (I)ntelligence, or (D)exterity? Minotaur Berserker, axe melee build, no magic. Choose strength.", "choose_stat", {"stat":"s"}),
]
EXCLUDE = {"auto_play", "suggest", "record_win", "narrate"}


def prompt():
    # Match the game tool vocabulary, but leave bulk autopilot out of this pilot.
    lines = (ROOT / "system_prompt.md").read_text().splitlines()
    return "\n".join(line for line in lines if not any(w in line.lower() for w in
        ("narrate", "twitch", "auto_play", "suggest(", "record_win("))) + (
        "\nAct through exactly one available tool per decision. "
        "Use exact tool schema argument names, never invent a tool. "
        "At a game prompt deal with that prompt first. "
        "Avoid revisiting completed actions; use the current game state. "
        "Routine play uses auto_explore when no enemies are visible and health is full, "
        "auto_fight when safe, and rest when injured and safe. "
        "Only descend after confirmed exploration completion or tactical necessity. "
        "The D:1 dungeon exit is never a retreat staircase. "
        "If a tool fails or makes no progress, choose a different appropriate action. "
        "Do not attempt to quit or leave the dungeon before winning.")


def tools_for(game):
    return [t for t in build_tools(game) if t["name"] not in EXCLUDE]


async def benchmark(provider, model, root):
    dest = root / "benchmarks"
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".jsonl")
    passed = 0
    for name, state, expected, args in FIXTURES:
        executed = []
        def handler(tool):
            def run(params):
                executed.append({"tool": tool, "args": params})
                return "SIMULATED action only; no actual game was changed."
            return run
        tools = [{**t, "handler": handler(t["name"])} for t in tools_for(MagicMock())]
        session = await provider.create_session(prompt(), tools, model)
        begin = time.monotonic()
        error = None
        try:
            await session.send("[Game State]\n" + state + "\nChoose one next action.", timeout=60)
        except Exception as exc:
            error = type(exc).__name__ + ": " + str(exc)[:200]
        ok = executed == [{"tool":expected, "args":args}]
        passed += int(ok)
        row = dict(schema=1, source="synthetic", fixture=name, state=state,
                   model=model, expected={"tool":expected,"args":args},
                   executed=executed, passed=ok, error=error,
                   seconds=round(time.monotonic()-begin, 2), usage=session.usage_totals)
        with path.open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(name, "PASS" if ok else "FAIL", executed, row["seconds"], error, flush=True)
    print(f"BENCHMARK {passed}/{len(FIXTURES)} {path}", flush=True)


async def pilot(provider, model, root, steps):
    rec = ExperienceRecorder(root, model)
    game = DCSSGame(stats_path=str(root / ("pilot-" + rec.run_id + "-stats.json")))
    # New account: never reuse a human's character or the normal bot account.
    username = "ml" + secrets.token_hex(5)
    reason = "error"
    session = None
    try:
        game.connect("ws://127.0.0.1:8080/socket", username, secrets.token_urlsafe(24))
        tools = rec.wrap(tools_for(game), game)
        session = await provider.create_session(prompt(), tools, model)
        task = "Call ONLY new_attempt now. On the next decision you will choose your own character."
        begin = time.monotonic()
        stagnation = 0
        for i in range(steps):
            if time.monotonic() - begin >= 240:
                reason = "time_limit"
                break
            before = (game.turn, game.position, game._in_game, rec.step)
            text = "[Game State]\n" + game.get_state_text() + "\n" + task if game._in_game else task
            try:
                result = await session.send(text, timeout=60)
            except Exception as exc:
                rec.write("decision_error", decision=i+1, error=type(exc).__name__ + ": " + str(exc)[:200])
                print("DECISION ERROR", type(exc).__name__, str(exc)[:200], flush=True)
                reason = "decision_error"
                break
            calls = session.history[-1][1].get("tool_calls", [])
            rec.write("decision", decision=i+1, calls=[c["function"] for c in calls],
                      executed=not result.completed)
            print(f"PILOT {i+1}/{steps} calls={[c['function']['name'] for c in calls]} turn={game.turn} HP={game.hp}/{game.max_hp} place={game.place}:{game.depth}", flush=True)
            if game.is_dead or game._session_ended:
                reason = game._exit_reason or "game_ended"
                break
            if game.turn >= 300:
                reason = "turn_limit"
                break
            after = (game.turn, game.position, game._in_game, rec.step)
            stagnation = stagnation + 1 if after[:3] == before[:3] else 0
            if stagnation >= 6:
                reason = "no_progress"
                break
            task = ("Choose the next appropriate single game action." if game._in_game
                    else ("Call start_game NOW; choose your own species, background, and weapon. No other tools before the game starts."
                          if game._attempt > 0 else "Call new_attempt only."))
        else:
            reason = "decision_limit"
    finally:
        # Capture actual play BEFORE any test-account cleanup.
        rec.finish(game, reason, session.usage_totals if session else {})
        if game._in_game and game._ws:
            # Save the isolated test character, then close only this socket.
            # Do not call DCSSGame.disconnect(), which abandons active saves.
            try:
                game._ws.send_key("key_ctrl_s")
                saved, messages = game._ws.wait_for("go_lobby", timeout=10.0)
                for message in messages:
                    game._process_msg(message)
                game._ws.disconnect()
                rec.write("cleanup", method="save_then_disconnect", lobby_confirmed=saved)
            except Exception as exc:
                try:
                    game._ws.disconnect()
                finally:
                    rec.write("cleanup", method="socket_disconnect", error=type(exc).__name__)
        elif game._ws:
            game._ws.disconnect()
        path, count = export_cases(root)
        print(f"PILOT END {reason} turn={game.turn} HP={game.hp}/{game.max_hp} {rec.path}", flush=True)
        print(f"LUA REVIEW {count} cases {path}", flush=True)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["benchmark", "pilot"])
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--steps", type=int, default=24, choices=range(1,61), metavar="1..60")
    args = parser.parse_args()
    os.environ["DCSS_NARRATE_INTERVAL"] = "0"
    provider = get_provider("ollama", base_url="http://127.0.0.1:11435",
                            config={"ollama_temperature":0.0})
    await provider.start()
    try:
        if args.mode == "benchmark":
            await benchmark(provider, args.model, ROOT / "experience")
        else:
            await pilot(provider, args.model, ROOT / "experience", args.steps)
    finally:
        await provider.stop()


if __name__ == "__main__":
    asyncio.run(main())
