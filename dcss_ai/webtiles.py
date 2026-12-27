"""Pure Python WebSocket client for DCSS webtiles with proper timeout support.

Replaces the dcss_api Rust library to avoid GIL-blocking issues with read_until().
"""

import json
import logging
import zlib
import time
import re
import threading

logger = logging.getLogger(__name__)
from typing import List, Dict, Any, Tuple, Optional
from collections import deque
import websockets.sync.client


class WebTilesConnection:
    """Pure Python WebSocket connection to DCSS webtiles."""
    
    SPECIAL_KEYS = {
        "key_tab": {"msg": "key", "keycode": 9},
        "key_esc": {"msg": "key", "keycode": 27},
        "key_enter": {"msg": "input", "text": "\r"},
        "key_dir_n": {"msg": "input", "text": "8"},
        "key_dir_ne": {"msg": "input", "text": "9"},
        "key_dir_e": {"msg": "input", "text": "6"},
        "key_dir_se": {"msg": "input", "text": "3"},
        "key_dir_s": {"msg": "input", "text": "2"},
        "key_dir_sw": {"msg": "input", "text": "1"},
        "key_dir_w": {"msg": "input", "text": "4"},
        "key_dir_nw": {"msg": "input", "text": "7"},
    }
    
    def __init__(self, url: str):
        self.url = url
        self._ws_context = websockets.sync.client.connect(url)
        self._ws = self._ws_context.__enter__()
        self._decompressor = zlib.decompressobj(-15)  # Raw deflate, stateful
        self._queue: deque = deque()
        self._recv_lock = threading.Lock()
        self._last_msg_time = time.time()
        self._ping_stop = threading.Event()
        self._ping_thread = threading.Thread(target=self._ping_loop, daemon=True)
        self._ping_thread.start()
    
    def _ping_loop(self):
        """Drain pings without racing the interactive reader or deflate state."""
        while not self._ping_stop.wait(10):
            if not self._recv_lock.acquire(blocking=False):
                continue
            try:
                if self._ws:
                    while True:
                        try:
                            raw = self._ws.recv(timeout=0)
                        except TimeoutError:
                            break
                        self._queue.extend(m for m in self._decode(raw)
                                           if m.get("msg") != "ping")
                if time.time() - self._last_msg_time > 30:
                    self.ping()
            except websockets.exceptions.ConnectionClosed:
                break
            except Exception:
                logger.exception("WebTiles keepalive failed")
                break
            finally:
                self._recv_lock.release()

    def ping(self) -> None:
        """Send a keepalive ping to prevent server timeout."""
        self._send({"msg": "pong"})
        self._last_msg_time = time.time()
    
    def send_key(self, key: str) -> None:
        """Send a key. Supports key_dir_n, key_tab, key_esc, key_ctrl_X, or plain chars."""
        if key in self.SPECIAL_KEYS:
            self._send(self.SPECIAL_KEYS[key])
        elif key.startswith("key_ctrl_") and len(key) == 10:
            ch = key[9].lower()
            self._send({"msg": "key", "keycode": ord(ch) - ord('a') + 1})
        elif len(key) == 1:
            self._send({"msg": "input", "text": key})
        else:
            # Try sending as raw text (multi-char like "yes", "quit")
            self._send({"msg": "input", "text": key})
    
    def _send(self, data: dict) -> None:
        if not self._ws:
            raise RuntimeError("Not connected")
        try:
            self._ws.send(json.dumps(data))
        except websockets.exceptions.ConnectionClosed as e:
            logger.error(f"WebSocket connection closed during send: {e}")
            raise
        self._last_msg_time = time.time()
    
    def recv_messages(self, timeout: float = 0.1) -> List[dict]:
        # A persistent raw-deflate stream must be decoded in receive order.
        with self._recv_lock:
            return self._recv_messages_locked(timeout)

    def _recv_messages_locked(self, timeout: float) -> List[dict]:
        """Receive and return all available messages, waiting up to timeout seconds.
        Returns empty list on timeout.
        """
        result = []
        # Drain queue first
        while self._queue:
            result.append(self._queue.popleft())
        
        # Try receiving from WebSocket
        deadline = time.time() + timeout
        while True:
            remaining = deadline - time.time()
            if remaining <= 0 and result:
                break
            try:
                raw = self._ws.recv(timeout=max(0.01, remaining))
            except TimeoutError:
                break
            except websockets.exceptions.ConnectionClosed as e:
                logger.error(f"WebSocket connection closed during recv: {e}")
                raise
            
            msgs = self._decode(raw)
            result.extend(msgs)
            
            # If we got messages and still have time, try to get more non-blocking
            if msgs:
                try:
                    while True:
                        raw2 = self._ws.recv(timeout=0)
                        result.extend(self._decode(raw2))
                except TimeoutError:
                    pass
                break
        
        return result
    
    def wait_for(self, msg_type: str, key: str = None, value: Any = None,
                 timeout: float = 30.0) -> Tuple[bool, List[dict]]:
        """Wait for a specific message type. Returns (found, all_messages).
        Never blocks indefinitely.
        """
        all_msgs = []
        deadline = time.time() + timeout
        
        while time.time() < deadline:
            remaining = deadline - time.time()
            msgs = self.recv_messages(timeout=min(1.0, remaining))
            all_msgs.extend(msgs)
            
            for msg in msgs:
                if msg.get("msg") == msg_type:
                    if key is None or msg.get(key) == value:
                        return True, all_msgs
        
        return False, all_msgs
    
    def _decode(self, raw) -> List[dict]:
        """Decode a WebSocket frame into message dicts.
        Automatically responds to server ping messages."""
        if isinstance(raw, bytes):
            # Binary: deflate-compressed
            data = raw + b'\x00\x00\xff\xff'
            try:
                text = self._decompressor.decompress(data).decode('utf-8')
            except Exception:
                return []
            try:
                msgs = json.loads(text).get("msgs", [])
            except (json.JSONDecodeError, AttributeError):
                return []
        elif isinstance(raw, str):
            try:
                msgs = json.loads(raw).get("msgs", [])
            except (json.JSONDecodeError, AttributeError):
                return []
        else:
            return []
        
        # Auto-respond to server pings to prevent connection timeout
        for msg in msgs:
            if msg.get("msg") == "ping":
                try:
                    self._send({"msg": "pong"})
                except Exception:
                    pass
        
        return msgs
    
    # --- High-level protocol ---
    
    def register(self, username: str, password: str) -> None:
        """Register account. Silently succeeds if user already exists."""
        self._send({"msg": "register", "username": username, "password": password, "email": ""})
        found, msgs = self.wait_for("login_success", timeout=10.0)
        if not found:
            # User probably exists — will login separately
            pass
    
    def login(self, username: str, password: str) -> List[str]:
        """Login and return list of game IDs."""
        self._send({"msg": "login", "username": username, "password": password})
        found, login_msgs = self.wait_for("login_success", timeout=10.0)
        if not found:
            raise RuntimeError("Login failed")
        
        self._send({"msg": "go_lobby"})
        found, lobby_msgs = self.wait_for("go_lobby", timeout=10.0)
        
        # Extract game IDs from all messages
        all_msgs = login_msgs + lobby_msgs
        game_ids = []
        for msg in all_msgs:
            if msg.get("msg") == "set_game_links":
                content = msg.get("content", "")
                game_ids = re.findall(r'#play-([^"]+)"', content)
                if game_ids:
                    break
        return game_ids
    
    def start_game(self, game_id: str, species: str, background: str, weapon: str, *, resume_only: bool = False) -> List[dict]:
        """Start/resume a game, using the menu ID rather than focus events."""
        self._send({"msg": "play", "game_id": game_id})
        choices = {"species-main": species, "background-main": background,
                   "weapon-main": weapon}
        answered = set()
        all_msgs = []
        got_map = False
        active_player = False
        ready = False
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            msgs = self.recv_messages(timeout=1.0)
            all_msgs.extend(msgs)
            for msg in msgs:
                mt = msg.get("msg")
                if mt == "ui-push" and msg.get("type") == "newgame-choice":
                    if resume_only:
                        raise RuntimeError("Expected saved character, but character creation appeared. No selection made.")
                    menu = msg.get("main-items", {})
                    menu_id = menu.get("menu_id")
                    generation = msg.get("generation_id", menu_id)
                    if generation in answered:
                        continue
                    if menu_id not in choices:
                        raise RuntimeError(f"Unknown character creation menu: {menu_id}")
                    options = [chr(b["hotkey"]) for b in menu.get("buttons", [])
                               if isinstance(b.get("hotkey"), int)
                               and 0 <= b["hotkey"] < 128]
                    chosen = choices[menu_id]
                    if not chosen and menu_id == "weapon-main" and options:
                        chosen = options[0]
                    if chosen not in options:
                        raise ValueError(f"Invalid {menu_id} selection {chosen!r}; "
                                         f"available: {', '.join(options)}")
                    self.send_key(chosen)
                    answered.add(generation)
                elif mt == "map":
                    got_map = True
                elif mt == "player":
                    if msg.get("hp", 0) > 0 and msg.get("depth", 0) > 0:
                        active_player = True
                elif mt == "input_mode":
                    ready = msg.get("mode") == 1
                elif mt in ("game_ended", "go_lobby"):
                    raise RuntimeError(f"Game ended during startup: {msg.get('reason', mt)}")
            if got_map and active_player and ready:
                return all_msgs
        raise RuntimeError("Timeout waiting for initial playable game state")

    def quit_game(self) -> List[dict]:
        """Abandon an active game and return all events, including its outcome."""
        received = []

        def drain(timeout):
            msgs = self.recv_messages(timeout=timeout)
            received.extend(msgs)
            return msgs

        def in_lobby(msgs):
            return any(m.get("msg") == "go_lobby" for m in msgs)

        # Clear blocking screens; the mandatory stat prompt needs a real answer.
        for _ in range(5):
            msgs = drain(0.3)
            if in_lobby(msgs):
                return received
            if any("(S)trength" in str(m) or "Uppercase letters" in str(m) for m in msgs):
                self.send_key("S")
                time.sleep(0.3)
            self.send_key("key_esc")
            time.sleep(0.1)
        if in_lobby(drain(0.3)):
            return received

        self.send_key("key_ctrl_q")
        # Confirm the text prompt using the proven per-character pacing.
        for _ in range(10):
            msgs = drain(1.0)
            if in_lobby(msgs):
                return received
            if any(m.get("msg") == "init_input" or
                   (m.get("msg") == "input_mode" and m.get("mode") == 7) for m in msgs):
                for ch in "quit":
                    self.send_key(ch)
                    time.sleep(0.05)
                self.send_key("key_enter")
                break
        for _ in range(10):
            if in_lobby(drain(1.0)):
                return received
            self.send_key("key_esc")
        raise RuntimeError("No lobby return after quit; game outcome not confirmed")

    def save_game(self) -> Tuple[bool, List[dict]]:
        """Request a save, returning the actual lobby result and terminal events."""
        self.send_key("key_ctrl_s")
        return self.wait_for("go_lobby", timeout=15.0)
    
    def disconnect(self) -> None:
        """Close the websocket context and stop its keepalive worker."""
        self._ping_stop.set()
        if self._ws:
            try:
                self._ws_context.__exit__(None, None, None)
            finally:
                self._ws = None
        if self._ping_thread is not threading.current_thread():
            self._ping_thread.join(timeout=1.0)
