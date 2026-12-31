#!/usr/bin/env python3
"""Read-only, same-LAN WebTiles spectator relay. No game or Ollama changes."""
import asyncio
import fcntl
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote
from tornado import httpclient, httpserver, web, websocket

ROOT = Path(__file__).resolve().parent
PORT = 8081
UPSTREAM = "127.0.0.1:8080"
PLAYER = "MilaBot"
ADDR = None
LAN = None
HOST = None

def configure():
    global ADDR, LAN, HOST
    import os
    dev=os.environ.get("MILA_LAN_INTERFACE")
    if dev=="lo":
        ADDR,LAN,HOST="127.0.0.1",ipaddress.IPv4Network("127.0.0.0/8"),f"127.0.0.1:{PORT}"
        return
    cmd=["ip","-j","-4","addr","show"]+(["dev",dev] if dev else [])
    data=json.loads(subprocess.check_output(cmd))
    private=[ipaddress.IPv4Network(n) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")]
    addresses=[a for d in data if not d["ifname"].startswith(("docker","br-","veth","virbr","tun","wg"))
               for a in d["addr_info"] if a["scope"]=="global" and a["family"]=="inet"
               and any(ipaddress.IPv4Interface(f'{a["local"]}/{a["prefixlen"]}').network.subnet_of(n) for n in private)]
    if not dev:
        route=json.loads(subprocess.check_output(["ip","-j","-4","route","show","default"]))
        default_devs={r.get("dev") for r in route}
        if len(default_devs)==1:
            selected=[a for d in data if d["ifname"] in default_devs for a in d["addr_info"] if a in addresses]
            if selected:addresses=selected
    if len(addresses)!=1:raise RuntimeError("Set MILA_LAN_INTERFACE to a private IPv4 LAN interface")
    a = addresses[0]
    interface = ipaddress.IPv4Interface(f'{a["local"]}/{a["prefixlen"]}')
    if not any(interface.network.subnet_of(ipaddress.IPv4Network(n))
               for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise RuntimeError("Not a private LAN")
    ADDR, LAN = str(interface.ip), interface.network
    HOST = f"{ADDR}:{PORT}"

def permitted(request):
    try:
        return (request.host == HOST and
                ipaddress.IPv4Address(request.remote_ip) in LAN)
    except ValueError:
        return False

class Page(web.RequestHandler):
    async def get(self):
        if not permitted(self.request):
            raise web.HTTPError(403)
        path = self.request.path
        if path == "/favicon.ico":
            self.set_status(204); self.finish(); return
        decoded = unquote(path)
        if path != "/" and not (
            (decoded.startswith("/static/") or
             re.fullmatch(r"/gamedata/[0-9a-f]+/.+", decoded)) and
            not any(x in (".", "..") for x in decoded.split("/")) and
            "%" not in decoded and "\\" not in decoded and
            not any(ord(c) < 32 for c in decoded)
        ):
            raise web.HTTPError(404)
        # Browser tracking parameters are not forwarded, only the allowlisted path.
        try:
            response = await httpclient.AsyncHTTPClient().fetch(
                httpclient.HTTPRequest("http://" + UPSTREAM + path,
                    headers={"Host": HOST}, follow_redirects=False,
                    connect_timeout=3, request_timeout=15,
                    decompress_response=False),
                raise_error=False)
        except (httpclient.HTTPError, OSError):
            raise web.HTTPError(503, reason="WebTiles is not running")
        if response.code >= 500 or 300 <= response.code < 400:
            raise web.HTTPError(503, reason="WebTiles unavailable")
        self.set_status(response.code)
        for key in ("Content-Type", "Content-Encoding", "Cache-Control", "ETag", "Last-Modified"):
            if key in response.headers:
              self.set_header(key, response.headers[key])
        self.set_header("X-Content-Type-Options", "nosniff")
        self.set_header("Referrer-Policy", "no-referrer")
        self.finish(response.body)

class Spectator(websocket.WebSocketHandler):
    upstream = None
    pump = None
    active = set()

    def check_origin(self, origin):
        return origin == "http://" + HOST

    def select_subprotocol(self, protocols):
        return "no-compression" if "no-compression" in protocols else None

    async def open(self):
        if not permitted(self.request):
            self.close(1008, "LAN only")
            return
        if len(self.active) >= 4:
            self.close(1013, "Too many spectators")
            return
        self.active.add(self)
        try:
            self.upstream = await websocket.websocket_connect(
                httpclient.HTTPRequest("ws://" + UPSTREAM + "/socket",
                    headers={"Origin": "http://" + UPSTREAM},
                    connect_timeout=3, request_timeout=5),
                subprotocols=["no-compression"] if self.selected_subprotocol else [])
            if self.ws_connection is None or self.ws_connection.is_closing():
                self.upstream.close()
                return
            self.pump = asyncio.create_task(self.relay())
        except (OSError, httpclient.HTTPError, websocket.WebSocketError):
            self.close(1013, "WebTiles unavailable")

    async def relay(self):
        try:
            while True:
                message = await self.upstream.read_message()
                if message is None:
                    break
                await self.write_message(message, binary=isinstance(message, bytes))
        except (OSError, websocket.WebSocketError):
            pass
        finally:
            self.close()

    async def on_message(self, message):
        if self.upstream is None or not isinstance(message, str) or len(message) > 1024:
            return
        try:
            obj = json.loads(message)
            if not isinstance(obj, dict):
                return
            msg = obj.get("msg")
            if msg == "watch" and isinstance(obj.get("username"), str) and obj["username"].lower() == PLAYER.lower():
                safe = {"msg": "watch", "username": PLAYER}
            elif msg in ("pong", "go_lobby"):
                safe = {"msg": msg}
            else:
                return
            await self.upstream.write_message(json.dumps(safe))
        except (ValueError, TypeError, OSError, websocket.WebSocketError):
            pass

    def on_close(self):
        self.active.discard(self)
        if self.upstream:
            self.upstream.close()
        if self.pump:
            self.pump.cancel()

async def main():
    configure()
    lock = open(ROOT / "logs/watch-lan.lock", "a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    app = web.Application([(r"/socket", Spectator), (r"/.*", Page)],
                          websocket_max_message_size=1024, debug=False)
    server = httpserver.HTTPServer(app, xheaders=False, max_body_size=1024)
    server.listen(PORT, address=ADDR)
    (ROOT / "logs/watch-lan.pid").write_text(str(os.getpid()) + "\n")
    logging.info("LAN spectator: http://%s/#watch-%s (subnet %s)", HOST, PLAYER, LAN)
    await asyncio.Event().wait()

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(main())

