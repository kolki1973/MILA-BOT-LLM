"""Ollama adapter tests; never connect to a real game or download a model."""
import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from dcss_ai.providers import get_provider, list_providers
from dcss_ai.providers.ollama import OllamaError, OllamaProvider, OllamaSession
from dcss_ai.tools import build_tools


def run(coro):
    return asyncio.run(coro)


def answer(*calls, text="", reason="stop"):
    return {"done": True, "done_reason": reason, "message": {
        "role": "assistant", "content": text, "tool_calls": [
            {"function": {"name": name, "arguments": args}}
            for name, args in calls]},
        "prompt_eval_count": 10, "eval_count": 5, "total_duration": 2000000}


def tool(handler):
    return {"name": "move", "description": "Test tool",
            "parameters": {"type": "object", "properties": {
                "n": {"type": "integer", "minimum": 1, "maximum": 3}},
                "required": ["n"]}, "handler": handler}


@pytest.fixture
def server():
    class Fake:
        chats = []
        replies = []
        show = {"capabilities": ["completion", "tools"]}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path == "/api/tags"
            self.reply({"models": [{"name": "test:latest"}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/show":
                assert body == {"model": "test:latest"}
                self.reply(Fake.show)
            elif self.path == "/api/chat":
                Fake.chats.append(body)
                item = Fake.replies.pop(0)
                if isinstance(item, tuple):
                    delay, item = item
                    time.sleep(delay)
                self.reply(item)
            else:
                self.send_error(404)

        def reply(self, body):
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=httpd.serve_forever, daemon=True)
    worker.start()
    Fake.url = f"http://127.0.0.1:{httpd.server_port}"
    yield Fake
    httpd.shutdown()
    httpd.server_close()
    worker.join()


async def setup(server, handler=None, **options):
    provider = OllamaProvider(server.url + "/v1", **options)
    await provider.start()
    session = await provider.create_session("System", [tool(handler)] if handler else [], "test")
    return provider, session


def test_registration_and_config():
    assert "ollama" in list_providers()
    p = get_provider("ollama", "http://localhost:11435/v1",
                     config={"ollama_num_ctx": 8192, "ollama_max_tool_calls": 2})
    assert isinstance(p, OllamaProvider)
    assert (p.host, p.port, p.num_ctx, p.max_tool_calls) == ("127.0.0.1", 11435, 8192, 2)
    assert get_provider("ollama").max_tool_calls == 1
    assert get_provider("mock") is not None


@pytest.mark.parametrize("url", ["http://example.org", "https://127.0.0.1:11435",
                                 "http://127.0.0.1:11435/other",
                                 "http://user:pass@127.0.0.1:11435"])
def test_nonlocal_or_invalid_endpoint(url):
    with pytest.raises(ValueError):
        OllamaProvider(url)


def test_missing_and_unsupported_model(server):
    async def case():
        p = OllamaProvider(server.url)
        with pytest.raises(OllamaError, match="not been started"):
            await p.create_session("System", [], "test")
        await p.start()
        with pytest.raises(OllamaError, match="not installed"):
            await p.create_session("System", [], "missing")
        server.show = {"capabilities": ["completion"]}
        with pytest.raises(OllamaError, match="tool calling"):
            await p.create_session("System", [tool(lambda _: "unused")], "test")
        server.show = {"remote_host": "example.org", "capabilities": ["tools"]}
        with pytest.raises(OllamaError, match="remote"):
            await p.create_session("System", [], "test")
    run(case())


def test_complete_native_roundtrip(server):
    invoked = []
    def handler(args):
        invoked.append(args)
        return "observed result"
    server.replies.extend([answer(("move", '{"n": 2}')), answer(text="done")])
    async def case():
        p, s = await setup(server, handler)
        r = await s.send("First")
        assert not r.completed and invoked == [{"n": 2}]
        assert r.usage["api_calls"] == 1 and r.usage["input_tokens"] == 10
        r = await s.send("Fresh game state")
        assert r.completed and r.text == "done" and r.usage["output_tokens"] == 10
        m = server.chats[1]["messages"]
        assert [x["role"] for x in m] == ["system", "user", "assistant", "tool", "user"]
        assert m[2]["tool_calls"][0]["function"]["arguments"] == {"n": 2}
        assert m[3] == {"role": "tool", "tool_name": "move", "content": "observed result"}
        assert m[-1]["content"] == "Fresh game state"
        assert server.chats[0]["stream"] is False
        assert server.chats[0]["tools"][0]["function"]["name"] == "move"
        await p.stop()
        with pytest.raises(OllamaError, match="stopped"):
            await s.send("Stopped")
    run(case())


@pytest.mark.parametrize("name,args", [
    ("unknown", {}), ("move", {}), ("move", {"n": True}),
    ("move", {"n": 4}), ("move", {"n": 1, "extra": 1}),
    ("move", "not json"), ("move", {"n": "2"})])
def test_bad_calls_never_execute(server, name, args):
    handler = MagicMock(return_value="OK")
    server.replies.append(answer((name, args), ("move", {"n": 1})))
    async def case():
        _, session = await setup(server, handler, max_tool_calls=2)
        assert (await session.send("Test")).completed
        assert handler.call_count == 0
        assert "Tool error" in session.history[-1][2]["content"]
        assert "Not executed" in session.history[-1][3]["content"]
    run(case())


def test_incomplete_or_malformed_envelope(server):
    handler = MagicMock()
    server.replies.extend([answer(("move", {"n": 1}), reason="length"),
                           answer(("move", {"n": 1}))])
    server.replies[1]["message"]["tool_calls"].append({"function": None})
    async def case():
        _, session = await setup(server, handler)
        for _ in range(2):
            with pytest.raises(OllamaError):
                await session.send("Test")
        assert not session.history
        handler.assert_not_called()
    run(case())


def test_default_one_action_and_handler_failure(server):
    handler = MagicMock(return_value="OK")
    server.replies.extend([answer(("move", {"n": 1}), ("move", {"n": 2}))] * 2)
    async def case():
        _, s = await setup(server, handler)
        await s.send("Test")
        handler.assert_called_once_with({"n": 1})
        assert "Not executed" in s.history[-1][-1]["content"]
        handler.reset_mock()
        handler.side_effect = RuntimeError("handler failed")
        _, s2 = await setup(server, handler, max_tool_calls=2)
        await s2.send("Test")
        handler.assert_called_once_with({"n": 1})
        assert "Tool error" in s2.history[-1][2]["content"]
        assert "Not executed" in s2.history[-1][3]["content"]
    run(case())


def test_bounded_history(server):
    server.replies.extend([answer(("move", {"n": 1}))] * 3)
    async def case():
        _, s = await setup(server, lambda _: "X" * 5500,
                           num_ctx=4096, num_predict=256, history_turns=2)
        for i in range(3):
            await s.send(f"turn{i}")
        m = server.chats[-1]["messages"]
        assert [x["role"] for x in m] == ["system", "user", "assistant", "tool", "user"]
        assert m[1]["content"] == "turn1"
        assert len(s.history) == 2
    run(case())


def test_timeout_never_dispatches(server):
    handler = MagicMock()
    server.replies.append((0.2, answer(("move", {"n": 1}))))
    async def case():
        _, s = await setup(server, handler)
        with pytest.raises(OllamaError):
            await s.send("Test", timeout=.03)
        handler.assert_not_called()
        assert not s.history
    run(case())


def test_shutdown_blocks_pending_tools(server):
    handler = MagicMock()
    server.replies.append((.1, answer(("move", {"n": 1}))))
    async def case():
        _, s = await setup(server, handler)
        pending = asyncio.create_task(s.send("Test"))
        await asyncio.sleep(.03)
        s._shutdown = True
        await pending
        handler.assert_not_called()
    run(case())


def test_original_game_schemas():
    game = MagicMock()
    tools = build_tools(game)
    p = get_provider("ollama")
    prompt = (Path(__file__).parent.parent / "system_prompt.md").read_text()
    s = OllamaSession(p, prompt, tools, "unused")
    assert len(tools) == len(s.tools) == len(s.handlers)
    assert len(tools) >= 30
    assert "start_game" in s.handlers and "auto_explore" in s.handlers
    assert s._messages({"role": "user", "content": "Start the game"})
    assert not game.mock_calls



def test_tool_shaped_plain_text_is_not_executed(server):
    """Some custom models advertise tools but return JSON as prose."""
    handler = MagicMock()
    server.replies.append(answer(text='[{"name":"move","arguments":{"n":1}}]'))
    async def case():
        _, session = await setup(server, handler)
        r = await session.send("Test")
        assert r.completed
        assert '"name":"move"' in r.text
        handler.assert_not_called()
    run(case())
