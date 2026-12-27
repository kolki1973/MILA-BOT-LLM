#!/usr/bin/env python3
"""DCSS AI Driver - Uses configurable LLM providers to autonomously play DCSS.

This script runs in a loop:
1. Reads system prompt + learnings from files
2. Creates a new LLM session with combined context
3. Registers DCSS game tools
4. Lets the AI play until game over (death or win)
5. Cleans up session and loops again

Each game is one session - fresh context but persistent learnings.
"""

import argparse
import asyncio
import logging
import os
import signal
import sys
import time as _time
from pathlib import Path
from typing import Optional

from dcss_ai.game import DCSSGame
from dcss_ai.tools import build_tools
from dcss_ai.experience import ExperienceRecorder, export_cases
from dcss_ai.providers import get_provider
from dcss_ai.providers.base import LLMProvider, LLMSession, SessionResult
from dcss_ai.config import load_config, DEFAULTS
from dcss_ai.knowledge import KnowledgeBase
from dcss_ai.analyzer import DeathAnalyzer


class DCSSDriver:
    """Main driver that manages LLM sessions and DCSS games."""

    def __init__(self, config):
        self.config = config
        self.running = True
        self.provider: Optional[LLMProvider] = None
        self.dcss = DCSSGame()
        self.total_usage = {
            "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0,
            "cache_write_tokens": 0, "premium_requests": 0, "api_calls": 0,
            "total_duration_ms": 0,
        }
        
        # Initialize knowledge base and analyzer
        knowledge_dir = Path(os.environ.get("MILA_KNOWLEDGE_DIR", str(Path(__file__).parent.parent / "knowledge")))
        self.kb = KnowledgeBase(knowledge_dir)
        # Analyzer gets provider after provider init in run_forever()
        self.analyzer = None
        self._last_knowledge_place = None

        # Set narrate interval for game.py to read
        os.environ["DCSS_NARRATE_INTERVAL"] = str(config["narrate_interval"])

        logging.basicConfig(
            level=logging.DEBUG if config.get("debug") else logging.INFO,
            format='%(asctime)s - %(levelname)s - %(message)s',
            handlers=[logging.StreamHandler(sys.stdout)]
        )
        # Silence noisy third-party loggers even in debug mode
        logging.getLogger("websockets").setLevel(logging.INFO)
        logging.getLogger("copilot").setLevel(logging.INFO)
        self.logger = logging.getLogger(__name__)

        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)
        self._loop = None
        self._shutdown = False
        self._active_session = None
        self._last_recorder = None
        self._save_failed = False

    def _signal_handler(self, signum, frame):
        print(f"\n[Signal {signum}] Shutting down...", flush=True)
        self.running = False
        self._shutdown = True
        self.dcss._stop_requested = True
        # Signal the active session to stop
        if self._active_session and hasattr(self._active_session, '_shutdown'):
            self._active_session._shutdown = True

    async def connect_to_dcss(self) -> bool:
        """Connect to DCSS server."""
        try:
            self.logger.info(f"Connecting to DCSS server at {self.config["server_url"]}")
            self.dcss.connect(self.config["server_url"], self.config["username"], self.config["password"])
            self.logger.info("Connected to DCSS server")
            return True
        except Exception as e:
            self.logger.error(f"DCSS connection error: {e}")
            return False

    def load_system_prompt(self) -> str:
        """Load system prompt from file, adjusting for narration config."""
        prompt_path = Path(__file__).parent.parent / "system_prompt.md"
        with open(prompt_path, 'r') as f:
            system_prompt = f.read()

        # Strip narration instructions when narration is disabled
        if self.config["narrate_interval"] == 0:
            system_prompt = "\n".join(
                line for line in system_prompt.split("\n")
                if "narrate" not in line.lower() or "narrate_interval" in line.lower()
            )

        return system_prompt

    def build_turn_prompt(self, message: str) -> str:
        """Build a turn prompt with auto-injected state and knowledge.
        
        Knowledge is refreshed when the place changes, so the model
        gets relevant info as it moves through the dungeon.
        """
        state = self.dcss.get_state_text()
        
        # get_stats() is display text, not a dict. Use the actual parsed state.
        place = f"{self.dcss.place}:{self.dcss.depth}" if self.dcss.place else None
        xl = self.dcss.xl

        # Refresh knowledge when place changes
        if place != self._last_knowledge_place:
            self._last_knowledge_context = self.kb.get_knowledge_for_context(place, xl)
            self._last_knowledge_place = place
        
        knowledge = getattr(self, '_last_knowledge_context', '')
        
        parts = [f"[Game State]\n{state}"]
        if knowledge:
            parts.append(f"[Knowledge]\n{knowledge}")
        parts.append(message)
        
        prompt = "\n\n".join(parts)
        self.logger.debug(f"📋 Turn prompt:\n{prompt}")
        return prompt

    def capture_death_data(self) -> dict:
        """Capture structured death data from game state."""
        from datetime import datetime
        
        try:
            messages = self.dcss.get_messages()
            cause = messages[-1] if messages else "unknown"
        except Exception:
            cause = "unknown"
        
        try:
            inventory = self.dcss.get_inventory()
            inv_summary = [item.get("name", str(item)) for item in inventory[:10]] if inventory else []
        except Exception:
            inv_summary = []
        
        try:
            enemies = self.dcss.get_nearby_enemies()
            enemy_names = [e.get("name", str(e)) for e in enemies] if enemies else []
        except Exception:
            enemy_names = []
        
        try:
            last_messages = self.dcss.get_messages()[-50:] if self.dcss.get_messages() else []
        except Exception:
            last_messages = []
        
        place = f"{self.dcss._place}:{self.dcss._depth}" if self.dcss._place else "unknown"
        
        return {
            "timestamp": datetime.now().isoformat(),
            "place": place,
            "xl": self.dcss._xl,
            "turn": getattr(self.dcss, '_turn_count', 0),
            "hp_max": self.dcss._max_hp,
            "species": getattr(self.dcss, '_species', 'unknown'),
            "background": getattr(self.dcss, '_background', 'unknown'),
            "god": self.dcss._god or "none",
            "cause": cause,
            "inventory_summary": inv_summary,
            "nearby_enemies": enemy_names,
            "last_messages": last_messages,
        }

    def _progress_signature(self):
        """Actual game progress, rather than merely an attempted tool call."""
        g = self.dcss
        menu = g._current_menu or {}
        popup = g._current_popup or {}
        inventory = tuple((i.get("slot"), i.get("name"), i.get("quantity"), i.get("equipped"))
                          for i in g.get_inventory())
        return (g._in_game, g._attempt, g._exit_reason, g._wins, g._deaths,
                g.turn, g.place, g.depth, g.position, g.hp, g.mp, g.xl,
                g._pending_prompt, g._input_mode, str(menu.get("title")),
                popup.get("type"), inventory)

    def _resolve_terminal_screen(self) -> bool:
        if not self.dcss.terminal_screen_pending():
            return True
        self.logger.info("Terminal screen detected; resolving WebTiles UI without LLM.")
        if self.dcss.finish_terminal_screen():
            return True
        self.logger.error("Terminal screen did not resolve; stopping to avoid GPU retry loop.")
        self.running = False
        self._save_failed = True
        return False

    async def run_game_session(self) -> None:
        """Run one complete game as a single LLM session."""
        system_prompt = self.load_system_prompt()  # Load with no place/xl initially
        tools = build_tools(self.dcss, knowledge_base=self.kb)

        recorder = None
        if self.config.get("experience_dir"):
            recorder = ExperienceRecorder(self.config["experience_dir"], self.config["model"])
            tools = recorder.wrap(tools, self.dcss)
            self.logger.info("Local experience log: %s", recorder.path)
        session = await self.provider.create_session(system_prompt, tools, self.config["model"])
        self._active_session = session
        self._last_recorder = recorder

        # Track tool activity to detect hangs
        SILENT_TIMEOUT = self.config["silent_timeout"]
        MAX_RETRIES = self.config["max_retries"]

        kickoff_prompt = (
            "Start a new DCSS game. Call ONLY new_attempt() now. You will choose "
            "your own character with start_game() on the next decision."
        )

        continue_prompt = (
            "You are autonomous — there is no human to respond. NEVER say 'let me know' or wait for input. "
            "Keep playing. Do NOT stop until the game ends."
        )

        try:
            self.logger.info(f"Starting game session (attempt #{self.dcss._attempt + 1})")
            self.dcss._session_ended = False  # reset for new session
            self.dcss._exit_reason = None
            prompt = self.build_turn_prompt("Existing character resumed. Do not start a new attempt or character; continue playing.") if self.dcss._in_game else kickoff_prompt
            if recorder and self.dcss._in_game:
                from dcss_ai.experience import snapshot
                recorder.write("resume", state=snapshot(self.dcss))
            retries = 0
            self.dcss._is_dead = False  # reset for new game
            wins_before = self.dcss._wins
            attempts_before = self.dcss._attempt
            nudge_count = 0  # consecutive SDK completions without tool calls
            stalled_decisions = 0
            max_stalled = max(1, int(self.config.get("max_stalled_decisions", 12)))

            while self.running and retries < MAX_RETRIES:
                if not self.dcss._in_game and not self.dcss._session_ended:
                    if self.dcss._attempt > attempts_before:
                        prompt = ("Call start_game() NOW. Choose your own species/background and "
                                  "weapon; do not call other tools until the game starts.")
                    else:
                        prompt = kickoff_prompt
                session.last_tool_time = _time.time()
                session.last_delta_time = _time.time()
                self.logger.info("Sending prompt to LLM...")

                try:
                    before = self._progress_signature()
                    if not self._resolve_terminal_screen():
                        break
                    if self.dcss._exit_reason:
                        result = SessionResult(True, "", getattr(session, "usage_totals", {}))
                    else:
                        result = await session.send(prompt)
                    if not self.running:
                        break
                    if not self._resolve_terminal_screen():
                        break

                    if self._progress_signature() == before and not self.dcss._exit_reason:
                        stalled_decisions += 1
                        if stalled_decisions >= max_stalled:
                            self.logger.warning("No game-state progress for %d LLM decisions; saving and stopping.", stalled_decisions)
                            self.running = False
                            break
                    else:
                        stalled_decisions = 0

                    if self.dcss._exit_reason and not self.dcss._is_dead and self.dcss._wins == wins_before:
                        self.logger.info("Game ended: %s", self.dcss._exit_reason)
                        break
                    if result.completed:
                        # SDK thinks it's done — but check if the game actually ended
                        if self.dcss._is_dead or self.dcss._wins > wins_before:
                            self.logger.info("Session completed — game ended (death/win)")
                            # Record game to knowledge base
                            try:
                                if self.dcss._is_dead:
                                    game_data = self.capture_death_data()
                                    game_data["outcome"] = "death"
                                    self.kb.record_game(game_data)
                                    self.kb.update_meta(game_data)
                                    notepad = self.dcss.read_notes()
                                    await self.analyzer.apply(game_data, notepad=notepad)
                                    self.logger.info(f"Death recorded: {game_data['place']} XL{game_data['xl']}")
                                elif self.dcss._wins > wins_before:
                                    game_data = self.capture_death_data()
                                    game_data["outcome"] = "win"
                                    game_data["cause"] = "Won the game!"
                                    self.kb.record_game(game_data)
                                    self.kb.update_meta(game_data)
                                    self.logger.info(f"Win recorded: {game_data['place']} XL{game_data['xl']}")
                            except Exception as e:
                                self.logger.error(f"Error recording game: {e}")
                            # Log usage (safely)
                            try:
                                usage = result.usage if isinstance(result.usage, dict) else {}
                                self.logger.info(
                                    f"Session usage: {usage.get('api_calls', 0)} API calls, "
                                    f"{usage.get('input_tokens', 0):,} input tokens, "
                                    f"{usage.get('output_tokens', 0):,} output tokens, "
                                    f"{usage.get('cache_read_tokens', 0):,} cache read tokens, "
                                    f"{usage.get('premium_requests', 0)} premium requests, "
                                    f"{usage.get('total_duration_ms', 0)/1000:.1f}s total API time"
                                )
                            except Exception:
                                pass
                            break
                        else:
                            # SDK ended but game is still going — auto-continue (not a retry)
                            nudge_count += 1
                            if nudge_count >= 10:
                                # Session is stuck — create a fresh one
                                self.logger.warning(f"SDK completed {nudge_count}x without progress, creating new session...")
                                session = await self.provider.create_session(system_prompt, tools, self.config["model"])
                                self._active_session = session
                                nudge_count = 0
                                retries += 1
                                
                                # Auto-inject state for new session
                                try:
                                    if self.dcss._in_game and not (self.dcss._is_dead or self.dcss._wins > wins_before):
                                        prompt = self.build_turn_prompt("You are continuing a game already in progress. Keep playing.")
                                    else:
                                        prompt = "You are continuing a game already in progress. Keep playing."
                                except Exception:
                                    prompt = "You are continuing a game already in progress. Keep playing."
                            else:
                                self.logger.info(f"SDK session completed, game still active — nudging ({nudge_count})...")
                                
                                # Auto-inject state for nudge
                                try:
                                    if self.dcss._in_game and not (self.dcss._is_dead or self.dcss._wins > wins_before):
                                        prompt = self.build_turn_prompt("The game is still in progress. You are autonomous — DO NOT stop playing. DO NOT ask for user input. Call a tool and keep going.")
                                    else:
                                        prompt = "The game is still in progress. You are autonomous — DO NOT stop playing. DO NOT ask for user input. Call a tool and keep going."
                                except Exception:
                                    prompt = "The game is still in progress. You are autonomous — DO NOT stop playing. DO NOT ask for user input. Call a tool and keep going."
                            continue
                    else:
                        # Timeout or other failure
                        # Check if a game ended during this turn
                        if self.dcss._is_dead or self.dcss._wins > wins_before:
                            self.logger.info("Game ended (death/win detected), ending session")
                            try:
                                if self.dcss._is_dead:
                                    game_data = self.capture_death_data()
                                    game_data["outcome"] = "death"
                                    self.kb.record_game(game_data)
                                    self.kb.update_meta(game_data)
                                    notepad = self.dcss.read_notes()
                                    await self.analyzer.apply(game_data, notepad=notepad)
                                    self.logger.info(f"Death recorded: {game_data['place']} XL{game_data['xl']}")
                                elif self.dcss._wins > wins_before:
                                    game_data = self.capture_death_data()
                                    game_data["outcome"] = "win"
                                    game_data["cause"] = "Won the game!"
                                    self.kb.record_game(game_data)
                                    self.kb.update_meta(game_data)
                                    self.logger.info(f"Win recorded: {game_data['place']} XL{game_data['xl']}")
                            except Exception as e:
                                self.logger.error(f"Error recording game: {e}")
                            break

                        elapsed_since_tool = _time.time() - session.last_tool_time
                        elapsed_since_delta = _time.time() - session.last_delta_time
                        
                        if elapsed_since_delta > SILENT_TIMEOUT:
                            retries += 1
                            self.logger.warning(
                                f"LLM silent — no output for {elapsed_since_delta:.0f}s "
                                f"(retry {retries}/{MAX_RETRIES})"
                            )
                            
                            # Auto-inject state for retry after silence
                            try:
                                if self.dcss._in_game and not (self.dcss._is_dead or self.dcss._wins > wins_before):
                                    prompt = self.build_turn_prompt(continue_prompt)
                                else:
                                    prompt = continue_prompt
                            except Exception:
                                prompt = continue_prompt
                        elif elapsed_since_tool > SILENT_TIMEOUT:
                            retries += 1
                            self.logger.warning(
                                f"LLM narrating without tool calls for {elapsed_since_tool:.0f}s "
                                f"(retry {retries}/{MAX_RETRIES})"
                            )
                            
                            # Auto-inject state for retry after no tools
                            try:
                                if self.dcss._in_game and not (self.dcss._is_dead or self.dcss._wins > wins_before):
                                    prompt = self.build_turn_prompt(continue_prompt)
                                else:
                                    prompt = continue_prompt
                            except Exception:
                                prompt = continue_prompt
                        else:
                            # Tool calls happened — it's playing, reset retries and nudges
                            retries = 0
                            nudge_count = 0
                            retries = 0
                            self.logger.info("Game still in progress, continuing...")
                            
                            # Auto-inject state for normal continuation
                            try:
                                if self.dcss._in_game and not (self.dcss._is_dead or self.dcss._wins > wins_before):
                                    prompt = self.build_turn_prompt(continue_prompt)
                                else:
                                    prompt = continue_prompt
                            except Exception:
                                prompt = continue_prompt
                            
                except Exception as e:
                    self.logger.error(f"Error during LLM interaction: {e}")
                    retries += 1
                    prompt = continue_prompt

            if retries >= MAX_RETRIES:
                self.logger.warning("Too many retries; saving current character and stopping instead of abandoning it")
                self.running = False

            self.logger.info(f"Game session ended. Deaths: {self.dcss._deaths}, Wins: {self.dcss._wins}")

        except Exception as e:
            self.logger.error(f"Error during game session: {e}")
        finally:
            if recorder:
                reason = self.dcss._exit_reason or ("interrupted" if self._shutdown else "session_ended")
                try:
                    recorder.finish(self.dcss, reason, getattr(session, "usage_totals", {}))
                    path, count = export_cases(self.config["experience_dir"])
                    self.logger.info("Lua review export: %s (%d cases)", path, count)
                except (OSError, ValueError, TypeError) as exc:
                    self.logger.error("Experience finalization failed: %s", exc)
            # Accumulate usage from this session's provider
            if session and hasattr(session, 'usage_totals'):
                for k in self.total_usage:
                    self.total_usage[k] += session.usage_totals.get(k, 0)

    async def run_forever(self):
        """Main loop - runs games forever until interrupted."""
        self._loop = asyncio.get_running_loop()
        self.logger.info("Starting DCSS AI Driver")
        self.logger.info(f"Config: provider={self.config['provider']}, model={self.config['model']}, analyzer_model={self.config.get('analyzer_model', 'default')}")

        # Start overlay SSE server
        from dcss_ai.overlay import start_server as start_sse
        sse_port = self.config.get("overlay_port", 8889)
        sse_server = await start_sse(sse_port, host=self.config.get("overlay_host", "127.0.0.1"))

        # Initialize LLM provider
        self.provider = get_provider(self.config["provider"], 
                                      base_url=self.config.get("base_url"),
                                      api_key=self.config.get("api_key"),
                                      config=self.config)
        await self.provider.start()
        self.logger.info(f"LLM provider '{self.config["provider"]}' connected")

        # Initialize analyzer with provider for LLM-based death analysis
        analyzer_provider = self.provider if self.config.get("analyzer_enabled", True) else None
        self.analyzer = DeathAnalyzer(
            self.kb,
            provider=analyzer_provider,
            model=self.config.get("analyzer_model", "claude-haiku-4.5"),
        )

        # Connect to DCSS server
        if not await self.connect_to_dcss():
            self.logger.error("Failed to connect to DCSS, exiting")
            await self.provider.stop()
            return 1

        game_count = 0
        start_time = _time.time()

        try:
            while self.running:
                try:
                    if self.config.get("save_dir") and not self.dcss._in_game:
                        username = self.config["username"]
                        if Path(username).name != username or not username:
                            raise ValueError("Invalid local save username")
                        save_path = Path(self.config["save_dir"]) / (username + ".cs")
                        if save_path.is_file():
                            self.logger.info("Saved character found; resuming without new character selection: %s", save_path.name)
                            try:
                                self.dcss.resume_game()
                            except Exception as exc:
                                self.logger.error("Resume not confirmed; stopping without replacing save: %s", exc)
                                self._save_failed = True
                                self.running = False
                                break
                            self.logger.info("Character resumed: %s:%s, turn %s, HP %s/%s",
                                             self.dcss.place, self.dcss.depth, self.dcss.turn, self.dcss.hp, self.dcss.max_hp)
                    if not self.running:
                        break
                    game_count += 1
                    self.logger.info(f"=== Game #{game_count} ===")

                    await self.run_game_session()

                    # Brief pause between games
                    if self.running:
                        if self.config["single"]:
                            self.logger.info("Single game mode, exiting")
                            break
                        self.logger.info("Starting next game in 5 seconds...")
                        await asyncio.sleep(5)

                except (KeyboardInterrupt, asyncio.CancelledError):
                    break
                except Exception as e:
                    self.logger.error(f"Error in game loop: {e}")
                    if self.running:
                        self.logger.info("Retrying in 30 seconds...")
                        await asyncio.sleep(30)

                # Reconnect if needed
                if self.running and not self.dcss._connected:
                    self.logger.warning("DCSS connection lost, reconnecting...")
                    await self.connect_to_dcss()

        except (KeyboardInterrupt, asyncio.CancelledError):
            pass

        # --- Session summary ---
        elapsed = _time.time() - start_time
        hours, rem = divmod(int(elapsed), 3600)
        mins, secs = divmod(rem, 60)
        print(f"\n{'='*50}")
        print(f"  DCSS AI Driver — Session Summary")
        print(f"{'='*50}")
        print(f"  Games played:  {game_count}")
        print(f"  Deaths:        {self.dcss._deaths}")
        print(f"  Wins:          {self.dcss._wins}")
        print(f"  Runtime:       {hours}h {mins}m {secs}s")
        provider = self.config.get("provider", "unknown")
        model = self.config["model"]
        print(f"  Provider:      {provider}")
        print(f"  Model:         {model}")
        print(f"  API calls:     {self.total_usage['api_calls']:,}")
        print(f"  Input tokens:  {self.total_usage['input_tokens']:,}")
        print(f"  Output tokens: {self.total_usage['output_tokens']:,}")
        print(f"  Cache read:    {self.total_usage['cache_read_tokens']:,}")
        print(f"  Cache write:   {self.total_usage['cache_write_tokens']:,}")
        print(f"  API time:      {self.total_usage['total_duration_ms']/1000:.1f}s")
        print(f"{'='*50}\n")

        # WebTiles must remain running until the save is confirmed.
        try:
            if self.dcss.terminal_screen_pending():
                self._resolve_terminal_screen()
            if self.dcss._in_game and not self.dcss.terminal_screen_pending():
                self.logger.info("Saving current character (Ctrl-S)...")
                saved = self.dcss.save_game()
                if saved:
                    self.logger.info("SAVE CONFIRMED — character can be resumed on next start.")
                else:
                    self._save_failed = True
                    self.logger.error("Save NOT confirmed. No quit command was sent; server will be allowed to shut down normally.")
                if self._last_recorder:
                    self._last_recorder.write("checkpoint", confirmed=saved,
                                              reason=self.dcss._exit_reason, turn=self.dcss.turn)
        except Exception as exc:
            self._save_failed = True
            self.logger.error("Save not confirmed: %s", exc)
        finally:
            try:
                self.dcss.disconnect(save=False)
            except Exception as exc:
                self.logger.warning("Socket close: %s", exc)
            await self.provider.stop()
            sse_server.close()
            await sse_server.wait_closed()
        self.logger.info("Driver stopped.")
        return 1 if self._save_failed else 0


async def main():
    parser = argparse.ArgumentParser(description="DCSS AI Driver with configurable LLM providers")
    parser.add_argument("--server-url", dest="server_url", default=None,
                        help=f"DCSS webtiles WebSocket URL (default: {DEFAULTS['server_url']})")
    parser.add_argument("--username", default=None,
                        help=f"DCSS server username (default: {DEFAULTS['username']})")
    parser.add_argument("--password", default=None,
                        help=f"DCSS server password (default: {DEFAULTS['password']})")
    parser.add_argument("--provider", default=None,
                        help=f"LLM provider (default: {DEFAULTS['provider']})")
    parser.add_argument("--base-url", dest="base_url", default=None,
                        help="Provider endpoint (Ollama: local HTTP URL)")
    parser.add_argument("--api-key", dest="api_key", default=None,
                        help="(reserved for future providers)")
    parser.add_argument("--model", default=None,
                        help=f"Model to use (default: {DEFAULTS['model']})")
    parser.add_argument("--single", action="store_true", default=False,
                        help="Play one game then exit")
    parser.add_argument("--narrate-interval", dest="narrate_interval", type=int, default=None,
                        help=f"Actions between forced narrations, 0=disable (default: {DEFAULTS['narrate_interval']})")
    parser.add_argument("--no-narrate", dest="no_narrate", action="store_true", default=False,
                        help="Disable narration entirely (shortcut for --narrate-interval 0)")
    parser.add_argument("--analyzer-model", dest="analyzer_model", default=None,
                        help=f"Model for post-death analysis (default: {DEFAULTS['analyzer_model']})")
    parser.add_argument("--no-analyzer", dest="analyzer_enabled", action="store_false", default=None,
                        help="Disable LLM-based post-death analysis")
    parser.add_argument("--save-dir", default=None,
                        help="Local WebTiles save directory; resume existing character on startup")
    parser.add_argument("--experience-dir", default=None,
                        help="Directory for local JSONL observations and Lua review export")
    parser.add_argument("--debug", action="store_true", default=False,
                        help="Enable debug logging (tool calls, etc.)")
    args = parser.parse_args()

    # store_true gives False not None — only override if explicitly set
    cli_dict = {k: v for k, v in vars(args).items() if v is not None}
    if args.single:
        cli_dict["single"] = True
    else:
        cli_dict.pop("single", None)
    if args.debug:
        cli_dict["debug"] = True
    else:
        cli_dict.pop("debug", None)
    if args.analyzer_enabled is False:
        cli_dict["analyzer_enabled"] = False
    else:
        cli_dict.pop("analyzer_enabled", None)
    if args.no_narrate:
        cli_dict["narrate_interval"] = 0
    cli_dict.pop("no_narrate", None)

    config = load_config(cli_dict)
    driver = DCSSDriver(config)
    return await driver.run_forever()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))