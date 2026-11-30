"""MCP Hub: plug any MCP server into the platform; its tools become grantable, governed tools.

A server is either a local command (stdio) or a URL (streamable HTTP). On connect the hub lists the
server's tools and registers each as `<server>__<tool>` in the tool catalog, with a risk level:

    readOnlyHint            -> read
    destructive/openWorld   -> external_write
    otherwise               -> write
(an admin can override any of these), and `untrusted_output` from the server's trust setting.

From then on a server's tools are exactly like built-in ones: default deny, per-worker grants,
approvals, taint rules, budgets, traces and audit. Secrets are never stored: a server receives
environment variables by *name* (`env_passthrough`), read from the platform's environment.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
from contextlib import AsyncExitStack

from .store import Store
from .tools import CATALOG, Tool, ToolContext

CALL_TIMEOUT_S = 60


def _risk_from(annotations) -> str:
    a = annotations or {}
    if a.get("readOnlyHint"):
        return "read"
    if a.get("destructiveHint") or a.get("openWorldHint"):
        return "external_write"
    return "write"


def _text(result) -> str:
    parts = []
    for c in result.content or []:
        if getattr(c, "type", "") == "text":
            parts.append(c.text)
        else:
            parts.append(f"[{getattr(c, 'type', 'content')} omitted]")
    out = "\n".join(parts)
    if not out and getattr(result, "structured_content", None) is not None:
        out = json.dumps(result.structured_content)
    if getattr(result, "is_error", False):
        raise RuntimeError(out or "tool returned an error")
    return out


class _Conn:
    """One live session, owned by a task on the hub's event loop."""

    def __init__(self, hub: "MCPHub", cfg: dict):
        self.hub, self.cfg = hub, cfg
        self.queue: asyncio.Queue = asyncio.Queue()
        self.ready = threading.Event()
        self.error: str | None = None
        self.tools: list[dict] = []
        self.task: asyncio.Task | None = None

    async def run(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        cfg = self.cfg
        try:
            async with AsyncExitStack() as stack:
                if cfg["transport"] == "stdio":
                    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
                    env.update(cfg.get("env") or {})
                    for name in cfg.get("env_passthrough") or []:
                        if name in os.environ:
                            env[name] = os.environ[name]
                    params = StdioServerParameters(command=cfg["command"], args=cfg.get("args") or [], env=env,
                                                   cwd=cfg.get("cwd"))
                    read, write = await stack.enter_async_context(stdio_client(params))
                else:
                    import httpx2
                    from mcp.client.streamable_http import streamable_http_client

                    headers = {}
                    if cfg.get("token_env") and os.environ.get(cfg["token_env"]):
                        headers["Authorization"] = f"Bearer {os.environ[cfg['token_env']]}"
                    http = await stack.enter_async_context(httpx2.AsyncClient(headers=headers, timeout=30))
                    streams = await stack.enter_async_context(streamable_http_client(cfg["url"], http_client=http))
                    read, write = streams[0], streams[1]
                session = await stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
                listed = await session.list_tools()
                self.tools = [{
                    "name": t.name, "description": (t.description or "")[:1000],
                    "input_schema": t.input_schema if hasattr(t, "input_schema") else t.inputSchema,
                    "annotations": (t.annotations.model_dump(by_alias=True, exclude_none=True) if t.annotations else {}),
                } for t in listed.tools]
                self.ready.set()
                while True:
                    item = await self.queue.get()
                    if item is None:
                        break
                    name, args, fut = item
                    try:
                        res = await asyncio.wait_for(session.call_tool(name, args), CALL_TIMEOUT_S)
                        fut.set_result(_text(res))
                    except Exception as e:  # delivered to the caller
                        fut.set_exception(e)
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            if hasattr(e, "exceptions"):  # ExceptionGroup from anyio task groups
                self.error += " | " + "; ".join(f"{type(x).__name__}: {x}" for x in e.exceptions)
        finally:
            self.ready.set()


class MCPHub:
    def __init__(self, store: Store):
        self.store = store
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True, name="mcp-hub").start()
        self.conns: dict[str, _Conn] = {}
        self.lock = threading.RLock()
        for s in store.list("mcp_server"):
            if s.get("enabled", True):
                threading.Thread(target=self._safe_connect, args=(s["id"],), daemon=True).start()

    # ---- config -------------------------------------------------------------------------------
    def add(self, cfg: dict, actor: str) -> dict:
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,30}", cfg["id"]):
            raise ValueError("server id: lowercase letters, digits, underscore (2-31 chars)")
        if cfg["transport"] == "stdio" and not cfg.get("command"):
            raise ValueError("stdio servers need a command")
        if cfg["transport"] == "http" and not re.match(r"^https?://", cfg.get("url") or ""):
            raise ValueError("http servers need a url")
        prev = self.store.get("mcp_server", cfg["id"]) or {}
        doc = {"risk_overrides": prev.get("risk_overrides", {}), "disabled_tools": prev.get("disabled_tools", []),
               **cfg, "added_by": actor, "enabled": True, "status": "connecting", "error": None, "tools": []}
        self.store.put("mcp_server", doc)
        return self.connect(cfg["id"])

    def remove(self, sid: str) -> None:
        self.disconnect(sid)
        self.store.delete("mcp_server", sid)

    def set_tool_policy(self, sid: str, tool: str, risk: str | None = None, enabled: bool | None = None) -> dict:
        s = self._cfg(sid)
        if risk:
            if risk not in ("read", "write", "external_write"):
                raise ValueError("risk must be read, write or external_write")
            s["risk_overrides"][tool] = risk
        if enabled is not None:
            dis = set(s.get("disabled_tools", []))
            (dis.discard if enabled else dis.add)(tool)
            s["disabled_tools"] = sorted(dis)
        self.store.put("mcp_server", s)
        self._register(s)
        return self.describe(sid)

    def _cfg(self, sid: str) -> dict:
        s = self.store.get("mcp_server", sid)
        if s is None:
            raise KeyError(f"no MCP server {sid!r}")
        return s

    # ---- lifecycle ----------------------------------------------------------------------------
    def _safe_connect(self, sid: str) -> None:
        try:
            self.connect(sid)
        except Exception:
            pass

    def connect(self, sid: str, timeout: float = 60) -> dict:
        self.disconnect(sid)
        cfg = self._cfg(sid)
        conn = _Conn(self, cfg)
        with self.lock:
            self.conns[sid] = conn
        conn.task = asyncio.run_coroutine_threadsafe(conn.run(), self.loop)
        conn.ready.wait(timeout)
        cfg = self._cfg(sid)
        if conn.error or not conn.ready.is_set():
            cfg.update(status="error", error=conn.error or "timed out connecting", tools=[])
        else:
            cfg.update(status="connected", error=None, tools=conn.tools, connected_at=time.time())
        self.store.put("mcp_server", cfg)
        self._register(cfg)
        return self.describe(sid)

    def disconnect(self, sid: str) -> None:
        with self.lock:
            conn = self.conns.pop(sid, None)
        if conn:
            self.loop.call_soon_threadsafe(conn.queue.put_nowait, None)
        for name in [n for n, t in CATALOG.items() if getattr(t, "server", None) == sid]:
            del CATALOG[name]

    def _register(self, cfg: dict) -> None:
        sid = cfg["id"]
        for name in [n for n, t in CATALOG.items() if getattr(t, "server", None) == sid]:
            del CATALOG[name]
        if cfg.get("status") != "connected":
            return
        for t in cfg["tools"]:
            if t["name"] in cfg.get("disabled_tools", []):
                continue
            full = f"{sid}__{t['name']}"[:64]
            schema = t["input_schema"] or {"type": "object", "properties": {}}
            tool = Tool(full, f"[{cfg.get('label') or sid}] {t['description']}", schema,
                        cfg["risk_overrides"].get(t["name"]) or _risk_from(t["annotations"]),
                        self._caller(sid, t["name"]), untrusted_output=cfg.get("trust", "untrusted") == "untrusted")
            tool.server = sid
            CATALOG[full] = tool

    def _caller(self, sid: str, tool: str):
        def fn(ctx: ToolContext, args: dict) -> str:
            return self.call(sid, tool, args)
        return fn

    def call(self, sid: str, tool: str, args: dict) -> str:
        conn = self.conns.get(sid)
        if conn is None or conn.error:
            raise RuntimeError(f"MCP server {sid} is not connected")
        async def submit():
            f = asyncio.get_running_loop().create_future()
            await conn.queue.put((tool, args, f))
            return await f

        return asyncio.run_coroutine_threadsafe(submit(), self.loop).result(CALL_TIMEOUT_S + 5)

    # ---- views --------------------------------------------------------------------------------
    def describe(self, sid: str) -> dict:
        s = self._cfg(sid)
        tools = []
        for t in s.get("tools", []):
            full = f"{sid}__{t['name']}"[:64]
            tools.append({"name": t["name"], "full_name": full, "description": t["description"],
                          "risk": s["risk_overrides"].get(t["name"]) or _risk_from(t["annotations"]),
                          "risk_source": "override" if t["name"] in s["risk_overrides"] else "server hint",
                          "enabled": t["name"] not in s.get("disabled_tools", [])})
        public = {k: v for k, v in s.items() if k not in ("tools", "env")}
        public["env_keys"] = sorted((s.get("env") or {}).keys())
        return {**public, "tools": tools}

    def list(self) -> list[dict]:
        return [self.describe(s["id"]) for s in self.store.list("mcp_server", newest_first=False)]
