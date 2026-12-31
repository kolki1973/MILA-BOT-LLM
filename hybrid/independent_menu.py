"""Recover a verified native WebTiles shop blocking Lua's ready hook."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time


def plain(value):
    return re.sub(r"<[^>]*>", "", value) if isinstance(value, str) else ""


def is_shop(message):
    if not isinstance(message, dict) or message.get("msg") != "ui-stack":
        return False
    items = message.get("items")
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
        return False
    menu = items[0]
    title = menu.get("title")
    return (menu.get("msg") == "menu" and menu.get("tag") == "shop"
            and isinstance(title, dict)
            and plain(title.get("text")).startswith("Welcome to ")
            and plain(title.get("text")).endswith("What would you like to do?")
            and "[Esc] exit" in plain(menu.get("more")))


async def probe_shop(port, character):
    from tornado.httpclient import HTTPRequest
    from tornado.websocket import websocket_connect

    base = f"127.0.0.1:{port}"
    ws = None
    watching = False
    try:
        ws = await websocket_connect(
            HTTPRequest(f"ws://{base}/socket", headers={"Origin": f"http://{base}"},
                        connect_timeout=1.5, request_timeout=2),
            subprotocols=["no-compression"])
        await ws.write_message(json.dumps({"msg": "watch", "username": character}))
        for _ in range(80):
            raw = await ws.read_message()
            if raw is None:
                break
            obj = json.loads(raw)
            messages = obj.get("msgs", [obj]) if isinstance(obj, dict) else []
            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                if msg.get("msg") == "watching_started":
                    watching = msg.get("username") == character
                if watching and msg.get("msg") == "ui-stack":
                    return is_shop(msg)
        return False
    finally:
        if ws is not None:
            ws.close()


def escape_shop(path):
    if not path.is_socket():
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.settimeout(.2)
            sock.sendto(b'{"msg":"key","keycode":27}', str(path))
        return True
    except OSError:
        return False


class ShopRecovery:
    """Only a live, stalled, autonomous game with a verified single shop menu."""
    stall = 4.0
    cooldown = 6.0
    timeout = 5.0
    limit = 3

    def __init__(self, game, character, port, root, python):
        self.socket = game / "web/socket" / (character + ":independent.sock")
        self.character, self.port, self.root, self.python = character, port, root, python
        self.proc = None
        self.activity = None
        self.started = -float("inf")
        self.probe_activity = None
        self.attempts = 0

    def close(self):
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.communicate()
            self.proc = None

    def tick(self, now, activity, active, last_action, stopping=False):
        if activity != self.activity:
            self.activity = activity
            self.attempts = 0
        eligible = (active and (stopping or (last_action or "").split(" ", 1)[0]
                    in {"explore", "visit_shop", "buy"})
                    and now - activity >= self.stall)
        if self.proc is not None:
            if not eligible or self.probe_activity != activity or now - self.started > self.timeout:
                self.close()
            elif self.proc.poll() is not None:
                output, _ = self.proc.communicate()
                self.proc = None
                if output.strip() == "SHOP" and self.attempts < self.limit:
                    self.attempts += 1
                    return escape_shop(self.socket)
        if (eligible and self.proc is None and self.attempts < self.limit
                and now - self.started >= self.cooldown and self.socket.is_socket()):
            self.started = now
            self.probe_activity = activity
            env = dict(os.environ, PYTHONPATH=str(self.root / "native-web/python"),
                       PYTHONDONTWRITEBYTECODE="1")
            try:
                self.proc = subprocess.Popen(
                    [str(self.python), "-B", str(self.root / "independent_menu.py"),
                     str(self.port), self.character], env=env, text=True,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            except OSError:
                self.proc = None
        return False


if __name__ == "__main__":
    try:
        found = asyncio.run(asyncio.wait_for(probe_shop(int(sys.argv[1]), sys.argv[2]), 3.0))
        print("SHOP" if found else "CLEAR")
    except Exception:
        print("CLEAR")
