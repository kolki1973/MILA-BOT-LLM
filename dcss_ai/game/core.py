"""DCSS Game API wrapper for LLM-controlled gameplay."""
import json
import logging
from dcss_ai.overlay import send_game_started
import os
import re
import time
from typing import Optional, List, Dict, Tuple, Any

from dcss_ai.webtiles import WebTilesConnection

from .state import GameState
from .actions import GameActions
from .ui import UIHandler
from .overlay import OverlayStats
from .utils import _strip_formatting, _strip_html
from .protocol import (INVENTORY_LIMIT, MODE_COMMAND, MODE_NORMAL, MODE_MORE,
                       MODE_PROMPT, MODE_YESNO, TARGET_MODES, tile_flags)

logger = logging.getLogger(__name__)

OVERLAY_STATS_PATH = os.environ.get("DCSS_OVERLAY_STATS", os.path.expanduser("~/code/dcss-stream/stats.json"))


class DCSSGame(GameState, GameActions, UIHandler, OverlayStats):
    """High-level API for controlling DCSS via webtiles WebSocket.

    All state is updated incrementally from WebSocket messages.
    Properties are free (no turn cost). Actions consume turns.
    """

    def __init__(self, stats_path: str = OVERLAY_STATS_PATH):
        self._ws: Optional[WebTilesConnection] = None
        self._connected = False
        self._in_game = False
        self._game_ids: List[str] = []
        self._stats_path = stats_path
        self._stop_requested = False
        self._saving = False
        self._last_start_resumed = False

        # Persistent stats (loaded from overlay file)
        self._attempt = 0
        self._wins = 0
        self._deaths = 0
        self._load_persistent_stats()

        self._reset_game_state()

    def _reset_game_state(self):
        """Clear character-local state without losing connection/session counters."""
        self._in_game = False
        self._exit_reason = None
        self._outcome_counted = False
        self._has_orb = False
        self._input_mode = None
        # Player stats
        self._hp = 0
        self._max_hp = 0
        self._mp = 0
        self._max_mp = 0
        self._ac = 0
        self._ev = 0
        self._sh = 0
        self._str = 0
        self._int = 0
        self._dex = 0
        self._xl = 1
        self._place = ""
        self._depth = 0
        self._god = ""
        self._gold = 0
        self._position = (0, 0)
        self._turn = 0
        self._is_dead = False
        self._actions_since_narrate = 0
        self._session_ended = False
        self._species = ""
        self._title = ""
        self._consecutive_timeouts = 0
        self._consecutive_failed_moves = 0

        # Inventory
        self._inventory: Dict[int, Dict[str, Any]] = {}

        # Message history and map state
        self._messages: List[str] = []
        self._map_cells: Dict[Tuple[int, int], str] = {}
        self._tile_fg: Dict[Tuple[int, int], int] = {}
        self._tile_bg: Dict[Tuple[int, int], int] = {}
        self._cell_features: Dict[Tuple[int, int], int] = {}
        self._cell_overlays: Dict[Tuple[int, int], Dict[str, Any]] = {}
        self._monsters: Dict[Tuple[int, int], Dict[str, Any]] = {}
        self._monster_info: Dict[int, Dict[str, Any]] = {}
        self._popup_stack: List[Dict[str, Any]] = []

        # Menu state
        self._current_menu: Optional[Dict[str, Any]] = None
        self._menu_items: List[Dict[str, Any]] = []

        # UI popup state
        self._current_popup: Optional[Dict[str, Any]] = None

        # Pending text prompt
        self._pending_prompt: Optional[str] = None

        # New: player status effects, piety, contamination, etc.
        self._status_effects: List[Dict[str, str]] = []
        self._poison_survival: int = 0
        self._real_hp_max: int = 0
        self._piety_rank: int = 0
        self._penance: bool = False
        self._contam: int = 0
        self._noise: int = -1
        self._adjusted_noise: int = -1
        self._form: int = 0
        self._quiver_desc: str = ""
        self._elapsed_time: int = 0
        self._xl_progress: int = 0
        self._weapon_index: int = -1
        self._offhand_index: int = -1
        self._ac_mod: int = 0
        self._ev_mod: int = 0
        self._sh_mod: int = 0
        self._doom: int = 0
        self._lives: int = 0
        self._character_deaths: int = 0

        # Notepad
        self._notepad: Dict[str, List[str]] = {}

    # --- Connection/lifecycle ---

    def connect(self, url: str, username: str, password: str) -> bool:
        """Connect to DCSS webtiles server and login."""
        self._username = username
        try:
            self._ws = WebTilesConnection(url)
            self._ws.recv_messages(timeout=0.5)

            self._ws._send({"msg": "register", "username": username, "password": password, "email": ""})
            reg_msgs = self._ws.recv_messages(timeout=2.0)

            registered = any(m.get("msg") == "login_success" for m in reg_msgs)

            if registered:
                self._ws._send({"msg": "go_lobby"})
                found, lobby_msgs = self._ws.wait_for("go_lobby", timeout=10.0)
                all_msgs = reg_msgs + lobby_msgs
                for msg in all_msgs:
                    if msg.get("msg") == "set_game_links":
                        self._game_ids = re.findall(r'#play-([^"]+)"', msg.get("content", ""))
                        break
            else:
                self._ws.disconnect()
                time.sleep(0.2)
                self._ws = WebTilesConnection(url)
                self._ws.recv_messages(timeout=0.5)
                self._game_ids = self._ws.login(username, password)

            self._connected = True
            return True
        except Exception as e:
            self._connected = False
            raise RuntimeError(f"Connection failed: {e}")

    def start_game(self, species_key: str, background_key: str, weapon_key: str = "", game_id: str = "") -> str:
        """Start a character, or preserve and load any existing save."""
        if self._stop_requested:
            return "Shutdown requested. No new game started."
        if self._session_ended:
            return "Session has ended. Say GAME_OVER to finish."
        if self._in_game:
            return "Game already active; no character replaced.\n" + self.get_state_text()
        return self._open_game(species_key, background_key, weapon_key, game_id)

    def resume_game(self, game_id: str = "") -> str:
        """Load an existing character; never choose a fresh character by accident."""
        if self._in_game:
            raise RuntimeError("A game is already active")
        return self._open_game("", "", "", game_id, resume_only=True)

    def _open_game(self, species, background, weapon, game_id, *, resume_only=False):
        if not self._connected or not self._ws:
            raise RuntimeError("Not connected to server")
        gid = game_id or self._game_ids[0]
        if resume_only:
            startup_msgs = self._ws.start_game(gid, species, background, weapon, resume_only=True)
        else:
            startup_msgs = self._ws.start_game(gid, species, background, weapon)
        had_newgame = any(m.get("msg") == "ui-push" and m.get("type") == "newgame-choice"
                          for m in startup_msgs)
        self._reset_game_state()
        self._last_start_resumed = not had_newgame
        self._in_game = True
        for msg in startup_msgs:
            self._process_msg(msg)
        for _ in range(5):
            msgs = self._ws.recv_messages(timeout=1.0)
            for msg in msgs:
                self._process_msg(msg)
            if not msgs:
                break
        if not self._in_game or self.hp <= 0:
            raise RuntimeError("No active living character after startup")
        send_game_started()
        self.update_overlay("Resumed saved game" if self._last_start_resumed else "New game")
        return self.get_state_text()

    def quit_game(self):
        """Explicit destructive quit; not used for ordinary shutdown or retries."""
        if self._in_game and self._ws:
            for msg in self._ws.quit_game():
                self._process_msg(msg)

    def terminal_screen_pending(self) -> bool:
        """A zero-HP or game-over screen needs protocol handling, not LLM input.

        HP alone is NOT proof of death (e.g. Felid revival).
        Only game_ended confirms the actual outcome.
        """
        return self._in_game and (
            (self._max_hp > 0 and self._hp <= 0)
            or (self._current_popup or {}).get("type") == "game-over"
        )

    def finish_terminal_screen(self, max_steps: int = 8) -> bool:
        """Advance only known terminal UI, bounded; never send quit or save.

        Crawl 0.35 shows More, the death inventory, then game-over before
        sending exit_reason to WebTiles. A revival can return to live play
        instead. Stop as soon as the server ends the game or HP recovers.
        """
        if not self._ws:
            return not self.terminal_screen_pending()
        for _ in range(max_steps):
            for msg in self._ws.recv_messages(timeout=0.25):
                self._process_msg(msg)
            if not self.terminal_screen_pending():
                return True
            popup = self._current_popup or {}
            menu = self._current_menu or {}
            title = menu.get("title", "")
            if isinstance(title, dict):
                title = title.get("text", "")
            title = _strip_formatting(str(title)).strip().lower()
            death_message = any(m.strip().startswith("You die") for m in self._messages[-15:])
            if popup.get("type") == "game-over":
                key = "key_esc"
            elif menu and death_message and self._hp <= 0 and title.startswith(
                ("gear:", "inventory", "consumables:", "books:", "miscellaneous:")
            ):
                key = "key_esc"
            elif not menu and not popup and self._input_mode == MODE_MORE:
                key = " "
            else:
                # Unknown or mandatory prompts are not answered blindly.
                continue
            self._ws.send_key(key)
            for msg in self._ws.recv_messages(timeout=1.0):
                self._process_msg(msg)
            if not self.terminal_screen_pending():
                return True
        return not self.terminal_screen_pending()

    def save_game(self) -> bool:
        """Save a live character without using the destructive quit command.

        Only the server's saved outcome AND lobby return count as confirmation.
        A mandatory stat prompt is never answered arbitrarily to force a save.
        """
        if not self._in_game:
            return self._exit_reason == "saved"
        if not self._ws:
            return False
        self._saving = True
        try:
            for msg in self._ws.recv_messages(timeout=0.1):
                self._process_msg(msg)
            if self.terminal_screen_pending():
                self.finish_terminal_screen()
                if self.terminal_screen_pending() or not self._in_game:
                    return self._exit_reason == "saved"
            for _ in range(3):
                if not self._in_game:
                    return self._exit_reason == "saved"
                if self._pending_prompt == "stat_increase":
                    logger.warning("Mandatory stat prompt blocks save; preserving via server disconnect if possible")
                    return False
                if not (self._current_menu or self._current_popup or self._pending_prompt
                        or self._input_mode in (*TARGET_MODES, MODE_NORMAL, MODE_MORE)):
                    break
                self._act("key_esc" if self._input_mode != MODE_MORE else " ", timeout=2.0, menu_ok=True)
            if self._pending_prompt == "stat_increase":
                return False
            if not self._in_game:
                return self._exit_reason == "saved"
            found, messages = self._ws.save_game()
            for msg in messages:
                self._process_msg(msg)
            return found and self._exit_reason == "saved"
        finally:
            self._saving = False

    def disconnect(self, *, save=True):
        """Close the socket; save by default, never abandon a character."""
        if self._ws:
            try:
                if save and self._in_game:
                    if not self.save_game():
                        logger.warning("Explicit save was not confirmed")
            finally:
                try:
                    self._ws.disconnect()
                finally:
                    self._connected = False
                    self._in_game = False

    # --- Internals ---

    def _act(self, *keys: str, timeout: float = 5.0, menu_ok: bool = False) -> List[str]:
        """Send keys, route every delta, and wait for the real input state."""
        if self._stop_requested and not self._saving:
            return ["Shutdown requested; no further gameplay input."]
        if not self._ws or not self._in_game or self._session_ended or self._is_dead:
            return ["Not in an active game"]

        # A late popup/yes-no/stat prompt must be applied BEFORE sending input.
        for msg in self._ws.recv_messages(timeout=0.05):
            self._process_msg(msg)
        if not self._in_game or self._session_ended or self._is_dead:
            return ["Game has ended"]
        if self.terminal_screen_pending():
            return ["Terminal screen pending; wait for deterministic game-over handling."]
        if not menu_ok and self._pending_prompt:
            if self._pending_prompt == "stat_increase":
                return ["[ERROR: Stat increase pending. Call choose_stat('s'), choose_stat('i'), or choose_stat('d').]"]
            return [f"[ERROR: Prompt pending: {self._pending_prompt}. Read UI and respond first.]"]
        if not menu_ok and (self._current_menu or self._current_popup):
            return ["[ERROR: Menu or popup open. Use read_ui(), select_menu_item(), or dismiss().]"]
        if not menu_ok and self._input_mode in TARGET_MODES:
            return ["[ERROR: Targeting mode active. Finish targeting or dismiss() first.]"]

        narrate_interval = int(os.environ.get("DCSS_NARRATE_INTERVAL", "5"))
        if narrate_interval > 0 and not menu_ok and self._actions_since_narrate >= narrate_interval:
            return [f"[ERROR: You must call narrate() before continuing. You've taken {self._actions_since_narrate} actions without narrating for stream viewers.]"]
        if not menu_ok:
            self._actions_since_narrate += 1

        msg_start = len(self._messages)
        for key in keys:
            self._ws.send_key(key)
            if self._pending_prompt == "text_input" and len(keys) > 1:
                time.sleep(0.05)
        deadline = time.monotonic() + timeout
        ready = False

        def process_batch(batch):
            nonlocal ready
            for msg in batch:
                self._process_msg(msg)
                mt = msg.get("msg")
                if mt == "input_mode":
                    mode = msg.get("mode")
                    ready = mode in (MODE_COMMAND, MODE_PROMPT, MODE_YESNO, *TARGET_MODES)
                    if mode == MODE_MORE and not self._current_popup:
                        self._ws.send_key(" ")
                elif mt in ("ui-push", "menu", "init_input"):
                    ready = True
                elif mt in ("game_ended", "go_lobby", "close"):
                    ready = True
                # A popup can appear after more mode (e.g. game-over). It is
                # a real UI state, not itself proof of a death.

        while time.monotonic() < deadline and self._in_game and not self._is_dead:
            remaining = deadline - time.monotonic()
            batch = self._ws.recv_messages(timeout=min(0.5, max(0.01, remaining)))
            process_batch(batch)
            if ready:
                # The ready event and final player/map/menu delta may arrive
                # in separate frames. Route the trailing batch in the same way.
                trailing = self._ws.recv_messages(timeout=0.15)
                process_batch(trailing)
                if ready or not self._in_game:
                    break

        if not ready and self._in_game and not self._is_dead:
            self._consecutive_timeouts += 1
            logger.warning("Action timed out, keys=%s mode=%s", keys, self._input_mode)
        else:
            self._consecutive_timeouts = 0

        new_msgs = self._messages[msg_start:]
        if not ready and self._in_game and not self._is_dead:
            new_msgs.append("[Action timed out; game state may still be updating.]")
        if any("Unknown command" in m for m in new_msgs):
            new_msgs.append("[HINT: Unknown command means a key is invalid in this context.]")
        return new_msgs

    def _reset_ui(self):
        self._current_menu = None
        self._menu_items = []
        self._popup_stack.clear()
        self._current_popup = None
        self._pending_prompt = None
        self._input_mode = None

    def _end_game(self, reason: str):
        """A 0.35 game_ended reason, not a generic close, determines outcome."""
        self._exit_reason = reason
        self._in_game = False
        self._session_ended = True
        if reason == "dead":
            self._is_dead = True
            if not self._outcome_counted:
                self._deaths += 1
                self._outcome_counted = True
        elif reason == "won" and not self._outcome_counted:
            self._wins += 1
            self._outcome_counted = True
        self._reset_ui()

    def _process_msg(self, msg: dict):
        """Single routing path for all WebTiles state deltas."""
        mt = msg.get("msg")
        if mt == "player":
            self._update_player(msg)
        elif mt == "map":
            self._update_map(msg)
        elif mt == "msgs":
            self._update_messages(msg)
            if self._input_mode == MODE_PROMPT and any(
                "(S)trength" in m or "Uppercase letters" in m for m in self._messages[-5:]
            ):
                self._pending_prompt = "stat_increase"
        elif mt in ("menu", "update_menu", "update_menu_items"):
            self._handle_menu_msg(msg)
        elif mt == "close_menu":
            self._current_menu = None
            self._menu_items = []
        elif mt == "close_all_menus":
            self._reset_ui()
        elif mt in ("ui-push", "ui-state", "ui-pop"):
            self._handle_ui_msg(msg)
        elif mt == "input_mode":
            self._input_mode = msg.get("mode")
            if self._input_mode == MODE_PROMPT:
                recent = self._messages[-1:]
                self._pending_prompt = ("stat_increase" if any(
                    "(S)trength" in m or "Uppercase letters" in m for m in recent
                ) else (None if self._current_menu or self._current_popup else "text_input"))
            elif self._input_mode == MODE_YESNO:
                self._pending_prompt = "yes_no"
            elif self._input_mode in (MODE_COMMAND, MODE_NORMAL, *TARGET_MODES):
                self._pending_prompt = None
        elif mt == "init_input":
            if self._pending_prompt != "stat_increase":
                self._pending_prompt = "text_input"
        elif mt == "close_input":
            self._pending_prompt = None
        elif mt == "game_ended":
            self._end_game(msg.get("reason") or "unknown")
        elif mt in ("go_lobby", "close") and self._in_game:
            # A lobby return or transport closure is NOT a death.
            self._end_game(self._exit_reason or "unknown")

    def _update_player(self, msg: Dict[str, Any]):
        field_map = {
            "hp": "_hp", "hp_max": "_max_hp",
            "mp": "_mp", "mp_max": "_max_mp",
            "ac": "_ac", "ev": "_ev", "sh": "_sh",
            "str": "_str", "int": "_int", "dex": "_dex",
            "xl": "_xl", "place": "_place", "depth": "_depth",
            "god": "_god", "gold": "_gold", "turn": "_turn",
            "species": "_species", "title": "_title",
            "poison_survival": "_poison_survival",
            "real_hp_max": "_real_hp_max",
            "piety_rank": "_piety_rank",
            "penance": "_penance",
            "contam": "_contam",
            "adjusted_noise": "_adjusted_noise",
            "form": "_form",
            "quiver_desc": "_quiver_desc",
            "time": "_elapsed_time",
            "progress": "_xl_progress",
            "weapon_index": "_weapon_index",
            "offhand_index": "_offhand_index",
            "ac_mod": "_ac_mod",
            "ev_mod": "_ev_mod",
            "sh_mod": "_sh_mod",
            "doom": "_doom",
            "lives": "_lives",
            "deaths": "_character_deaths",
        }
        for json_key, attr in field_map.items():
            if json_key in msg:
                setattr(self, attr, msg[json_key])
        if "pos" in msg:
            pos = msg["pos"]
            if isinstance(pos, dict):
                self._position = (pos.get("x", 0), pos.get("y", 0))
        if "inv" in msg:
            # 0.35 inv is incremental; an empty slot is explicitly quantity 0 /
            # OBJ_UNASSIGNED (100), not necessarily JSON null.
            for slot_str, item_data in msg["inv"].items():
                slot = int(slot_str)
                if not 0 <= slot < INVENTORY_LIMIT:
                    continue
                if item_data is None or item_data.get("quantity") == 0 or item_data.get("base_type") == 100:
                    self._inventory.pop(slot, None)
                elif item_data:
                    self._inventory.setdefault(slot, {}).update(item_data)
        if "status" in msg:
            self._status_effects = []
            for s in msg["status"]:
                effect = {}
                if "light" in s:
                    effect["light"] = s["light"]
                if "text" in s:
                    effect["text"] = s["text"]
                if "desc" in s:
                    effect["desc"] = s["desc"]
                if "col" in s:
                    effect["col"] = s["col"]
                # DCSS 0.35 status.cc distinguishes carrying the Orb
                # (light magenta, 13 in the default palette) from proximity
                # to it (magenta, 5); a resumed character lacks pickup history.
                if s.get("light") == "Orb" and s.get("col") == 13:
                    self._has_orb = True
                if effect:
                    self._status_effects.append(effect)

    def _update_map(self, msg: Dict[str, Any]):
        """Apply map.clear and sparse cell/monster/tile deltas (tileweb.cc)."""
        if msg.get("clear"):
            self._map_cells.clear()
            self._tile_fg.clear()
            self._tile_bg.clear()
            self._cell_features.clear()
            self._cell_overlays.clear()
            self._monsters.clear()
            self._monster_info.clear()
        # Keep ID metadata through the entire frame, including removals and moves.
        overlay_keys = ("silenced", "sanctuary", "halo", "liquefied",
                        "orb_glow", "quad_glow", "disjunct", "awakened_forest",
                        "blasphemy", "highlighted_summoner")
        cur_x, cur_y = None, None
        for cell in msg.get("cells", []):
            if "x" in cell:
                cur_x = cell["x"]
            if "y" in cell:
                cur_y = cell["y"]
            if cur_x is None or cur_y is None:
                continue
            pos = (cur_x, cur_y)
            cur_x += 1
            if "g" in cell:
                self._map_cells[pos] = cell["g"]
            if "f" in cell:
                self._cell_features[pos] = cell["f"]
            tile = cell.get("t") or {}
            # Tile fields are nested, independently sparse. Missing != false.
            if "fg" in tile:
                self._tile_fg[pos] = tile_flags(tile["fg"])
            if "bg" in tile:
                self._tile_bg[pos] = tile_flags(tile["bg"])
            if any(k in tile for k in overlay_keys):
                overlays = self._cell_overlays.setdefault(pos, {})
                for key in overlay_keys:
                    if key in tile:
                        if tile[key]:
                            overlays[key] = tile[key]
                        else:
                            overlays.pop(key, None)
                if not overlays:
                    self._cell_overlays.pop(pos, None)
            if "mon" in cell:
                delta = cell["mon"]
                if delta is None:
                    self._monsters.pop(pos, None)
                elif isinstance(delta, dict):
                    old = self._monsters.get(pos, {})
                    mid = delta.get("id", old.get("id"))
                    if mid:
                        data = self._monster_info.setdefault(mid, {})
                        data.update(delta)
                        # Same ID at a new position, never copy another monster
                        # that happened to occupy this cell previously.
                        for old_pos, old_mon in list(self._monsters.items()):
                            if old_pos != pos and old_mon.get("id") == mid:
                                del self._monsters[old_pos]
                    else:
                        data = dict(old) if not old.get("id") else {}
                        data.update(delta)
                    self._monsters[pos] = data
        # A removed monster's metadata may be needed later in the same frame
        # but must not linger into the next level or an unrelated monster.
        active = {m.get("id") for m in self._monsters.values() if m.get("id")}
        self._monster_info = {mid: data for mid, data in self._monster_info.items()
                              if mid in active}

    def _update_messages(self, msg: Dict[str, Any]):
        for m in msg.get("messages", []):
            text = m.get("text", "")
            if text:
                clean = re.sub(r'<[^>]+>', '', text).strip()
                if clean:
                    self._messages.append(clean)
                    if clean == "You pick up the Orb of Zot!":
                        self._has_orb = True
        if len(self._messages) > 200:
            self._messages = self._messages[-100:]

    @staticmethod
    def _strip_formatting(text: str) -> str:
        """Strip DCSS formatting codes from text (e.g. color tags)."""
        return _strip_formatting(text)

    @staticmethod
    def _strip_html(text: str) -> str:
        return _strip_html(text)
