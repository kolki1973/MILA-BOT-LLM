"""Local Ollama provider for the existing DCSS tool/session interface.

No game logic, model downloads, subprocesses or external API calls.
"""
from __future__ import annotations

import asyncio
import copy
import http.client
import json
import logging
import time
from typing import Any
from urllib.parse import urlsplit

from dcss_ai.config import DEFAULTS
from .base import LLMProvider, LLMSession, SessionResult

logger = logging.getLogger(__name__)


class OllamaError(RuntimeError):
    """The local Ollama endpoint or its response is unavailable/invalid."""


def _endpoint(base_url: str | None) -> tuple[str, int]:
    url = urlsplit(base_url or "http://127.0.0.1:11435")
    if (url.scheme != "http" or url.hostname not in {"127.0.0.1", "localhost", "::1"}
            or url.username or url.password or url.query or url.fragment
            or url.path.rstrip("/") not in {"", "/v1", "/api"}):
        raise ValueError("Ollama must be a local HTTP endpoint (loopback only)")
    return ("127.0.0.1" if url.hostname == "localhost" else url.hostname,
            url.port or 11435)


def _json_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _checked_args(raw: Any, schema: dict) -> dict:
    if isinstance(raw, str):
        raw = json.loads(raw)
    if not isinstance(raw, dict):
        raise ValueError("arguments must be a JSON object")
    properties = schema.get("properties", {})
    missing = set(schema.get("required", [])) - raw.keys()
    if missing:
        raise ValueError(f"missing arguments: {', '.join(sorted(missing))}")
    extra = raw.keys() - properties.keys()
    if extra:
        raise ValueError(f"unknown arguments: {', '.join(sorted(extra))}")
    # Game tool schemas currently use scalar values. Reject mistyped JSON before
    # a handler can send input to the game (bool is not an integer here).
    for key, value in raw.items():
        spec = properties[key]
        kind = spec.get("type")
        valid = {
            "string": isinstance(value, str),
            "integer": type(value) is int,
            "number": type(value) in (int, float),
            "boolean": type(value) is bool,
            "object": isinstance(value, dict),
            "array": isinstance(value, list),
            "null": value is None,
        }
        if kind in valid and not valid[kind]:
            raise ValueError(f"{key} must be {kind}")
        if "enum" in spec and value not in spec["enum"]:
            raise ValueError(f"{key} is not an allowed value")
        if type(value) in (int, float):
            if "minimum" in spec and value < spec["minimum"]:
                raise ValueError(f"{key} below minimum")
            if "maximum" in spec and value > spec["maximum"]:
                raise ValueError(f"{key} above maximum")
    return raw


class OllamaProvider(LLMProvider):
    """Native /api/chat client restricted to this project's local service."""

    def __init__(self, base_url: str | None = None, *,
                 num_ctx: int = DEFAULTS["ollama_num_ctx"],
                 num_predict: int = DEFAULTS["ollama_num_predict"],
                 temperature: float = DEFAULTS["ollama_temperature"],
                 history_turns: int = DEFAULTS["ollama_history_turns"],
                 max_tool_calls: int = DEFAULTS["ollama_max_tool_calls"],
                 keep_alive: str = DEFAULTS["ollama_keep_alive"]):
        self.host, self.port = _endpoint(base_url)
        if num_ctx < 4096 or not 1 <= num_predict < num_ctx - 1024:
            raise ValueError("invalid Ollama context/output limits")
        if history_turns < 1 or max_tool_calls < 1:
            raise ValueError("Ollama history and tool limits must be positive")
        self.num_ctx = num_ctx
        self.num_predict = num_predict
        self.temperature = temperature
        self.history_turns = history_turns
        self.max_tool_calls = max_tool_calls
        self.keep_alive = keep_alive
        self.started = False
        self.models: set[str] = set()

    def _request_sync(self, path: str, payload: dict | None, timeout: float) -> dict:
        # Direct HTTPConnection: no environment proxy, credentials or redirects.
        connection = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
            connection.request("GET" if body is None else "POST", path, body=body,
                               headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise OllamaError("Ollama response exceeds size limit")
            if response.status != 200:
                raise OllamaError(f"Ollama {path}: HTTP {response.status}: "
                                  f"{raw.decode('utf-8', errors='replace')[:400]}")
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise OllamaError("Ollama response is not a JSON object")
            if data.get("error"):
                raise OllamaError(f"Ollama: {str(data['error'])[:400]}")
            return data
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise OllamaError(f"Ollama {path}: {exc}") from exc
        finally:
            connection.close()

    async def request(self, path: str, payload: dict | None = None,
                      timeout: float = 120) -> dict:
        if timeout <= 0:
            raise TimeoutError("Ollama request deadline expired")
        # Only HTTP runs in a worker. Game handlers never run in a worker which
        # could continue to change state after a cancelled/expired session.
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._request_sync, path, payload, timeout), timeout)
        except TimeoutError as exc:
            raise OllamaError(f"Ollama {path} timed out") from exc

    async def start(self) -> None:
        data = await self.request("/api/tags", timeout=10)
        self.models = {m["name"] for m in data.get("models", [])
                       if isinstance(m, dict) and isinstance(m.get("name"), str)}
        self.started = True

    async def stop(self) -> None:
        # The project launcher owns the Ollama process; never stop another service.
        self.started = False
        self.models.clear()

    async def create_session(self, system_prompt: str, tools: list[dict],
                             model: str) -> OllamaSession:
        if not self.started:
            raise OllamaError("Ollama provider has not been started")
        model = model.strip()
        if model not in self.models and f"{model}:latest" in self.models:
            model = f"{model}:latest"
        if model not in self.models:
            raise OllamaError(f"Model {model!r} is not installed locally; select or install it first")
        if model.endswith("-cloud") or model.endswith(":cloud"):
            raise OllamaError("Cloud models are not allowed in MILA-BOT LLM")
        info = await self.request("/api/show", {"model": model}, timeout=15)
        if info.get("remote_host") or info.get("remote_model"):
            raise OllamaError("The chosen model is remote, not local")
        capabilities = info.get("capabilities")
        if tools and isinstance(capabilities, list) and "tools" not in capabilities:
            raise OllamaError(f"Model {model!r} does not advertise tool calling")
        return OllamaSession(self, system_prompt, tools, model)


class OllamaSession(LLMSession):
    """One game session with bounded, complete tool-call/result exchanges."""

    def __init__(self, provider: OllamaProvider, system_prompt: str,
                 tools: list[dict], model: str):
        self.provider = provider
        self.model = model
        self.system = {"role": "system", "content": system_prompt}
        self.handlers = {}
        self.tools = []
        for tool in tools:
            name = tool["name"]
            if name in self.handlers:
                raise ValueError(f"Duplicate tool: {name}")
            self.handlers[name] = (tool["handler"], copy.deepcopy(tool["parameters"]))
            self.tools.append({"type": "function", "function": {
                "name": name, "description": tool["description"],
                "parameters": copy.deepcopy(tool["parameters"]),
            }})
        self.history: list[list[dict]] = []
        self.usage_totals = dict.fromkeys((
            "input_tokens", "output_tokens", "cache_read_tokens",
            "cache_write_tokens", "premium_requests", "api_calls",
            "total_duration_ms"), 0)
        self.last_tool_time = self.last_delta_time = time.time()
        self._lock = asyncio.Lock()
        self._shutdown = False

    def _messages(self, user: dict) -> list[dict]:
        # Approximate conservative byte budget; Ollama performs actual
        # tokenization. Always retain system + current state and never leave
        # orphaned tool results when compacting older exchanges.
        budget = (self.provider.num_ctx - self.provider.num_predict) * 3
        used = _json_size(self.tools) + _json_size(self.system) + _json_size(user)
        if used > budget:
            raise OllamaError("System prompt/tools/current state exceed estimated context budget; "
                              "increase ollama_num_ctx")
        selected = []
        for exchange in reversed(self.history[-self.provider.history_turns:]):
            size = _json_size(exchange)
            if used + size > budget:
                if not selected and any(m["role"] == "tool" for m in exchange):
                    raise OllamaError("Latest tool results do not fit context; increase ollama_num_ctx")
                break
            selected.append(exchange)
            used += size
        return [self.system, *(m for group in reversed(selected) for m in group), user]

    def _result(self, completed: bool, text: str) -> SessionResult:
        return SessionResult(completed=completed, text=text, usage=self.usage_totals.copy())

    async def send(self, message: str, timeout: float = 120) -> SessionResult:
        # The existing driver calls send() again after each tool batch and
        # injects fresh game state. Keep the results attached to the next turn.
        async with self._lock:
            if self._shutdown:
                raise OllamaError("Ollama session has been stopped")
            if not self.provider.started:
                raise OllamaError("Ollama provider has been stopped")
            deadline = time.monotonic() + timeout
            user = {"role": "user", "content": message}
            payload = {
                "model": self.model, "messages": self._messages(user),
                "stream": False, "keep_alive": self.provider.keep_alive,
                "options": {"num_ctx": self.provider.num_ctx,
                            "num_predict": self.provider.num_predict,
                            "temperature": self.provider.temperature},
            }
            if self.tools:
                payload["tools"] = self.tools
            self.usage_totals["api_calls"] += 1
            reply = await self.provider.request("/api/chat", payload, timeout)
            self.last_delta_time = time.time()
            for target, source in (
                    ("input_tokens", "prompt_eval_count"), ("output_tokens", "eval_count"),
                    ("cache_read_tokens", "prompt_eval_cached_count")):
                self.usage_totals[target] += int(reply.get(source) or 0)
            self.usage_totals["total_duration_ms"] += int(reply.get("total_duration") or 0) // 1_000_000
            if reply.get("done") is not True or reply.get("done_reason") == "length":
                raise OllamaError("Incomplete Ollama output; no tools executed")
            raw = reply.get("message")
            if not isinstance(raw, dict) or raw.get("role") != "assistant":
                raise OllamaError("Invalid Ollama assistant message")
            content = raw.get("content") or ""
            calls = raw.get("tool_calls") or []
            if not isinstance(content, str) or not isinstance(calls, list):
                raise OllamaError("Malformed Ollama response; no tools executed")

            # Validate the envelope of the entire batch before executing anything.
            prepared = []
            for call in calls:
                fn = call.get("function") if isinstance(call, dict) else None
                if not isinstance(fn, dict) or not isinstance(fn.get("name"), str):
                    raise OllamaError("Malformed tool envelope; no tools executed")
                name = fn["name"]
                raw_args = fn.get("arguments", {})
                error = None
                args = {}
                try:
                    if name not in self.handlers:
                        raise ValueError("unknown tool")
                    args = _checked_args(raw_args, self.handlers[name][1])
                except (ValueError, TypeError) as exc:
                    error = str(exc)
                prepared.append((name, args, error))

            assistant = {"role": "assistant", "content": content}
            if isinstance(raw.get("thinking"), str) and raw["thinking"]:
                # Preserve a model's separate thinking field for its own next
                # request; do not print it or forward it to stream overlays.
                assistant["thinking"] = raw["thinking"]
            if prepared:
                assistant["tool_calls"] = [
                    {"type": "function", "function": {"index": i, "name": name,
                                                      "arguments": args}}
                    for i, (name, args, _) in enumerate(prepared)]
            exchange = [user, assistant]
            invoked = False
            failed = False
            for index, (name, args, error) in enumerate(prepared):
                if error is not None:
                    result = f"[Tool error] {error}"
                    failed = True
                elif failed or index >= self.provider.max_tool_calls:
                    result = "[Not executed] Earlier tool failed or batch limit reached; request again if needed."
                elif self._shutdown or not self.provider.started:
                    result = "[Not executed] Session stopped."
                elif time.monotonic() >= deadline:
                    result = "[Not executed] Tool batch deadline expired."
                else:
                    # Execute synchronously and sequentially. The game's own
                    # action timeout/guards still apply; never replay a tool
                    # automatically after a handler exception.
                    invoked = True
                    self.last_tool_time = time.time()
                    try:
                        result = str(self.handlers[name][0](args))
                    except Exception as exc:
                        failed = True
                        logger.warning("Ollama tool %s raised %s", name, type(exc).__name__)
                        result = f"[Tool error] {type(exc).__name__}: {str(exc)[:300]}"
                    finally:
                        self.last_tool_time = time.time()
                if len(result) > 12000:
                    result = result[:12000] + "\n[Tool output shortened; request details if needed.]"
                exchange.append({"role": "tool", "tool_name": name, "content": result})
            self.history.append(exchange)
            self.history = self.history[-self.provider.history_turns:]
            return self._result(not invoked, content)
