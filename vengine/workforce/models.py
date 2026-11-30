"""Model registry: any model behind one chat interface.

Providers
  local    a checkpoint run in-process by the vengine engine (white-box: Deltascope works on it)
  openai   any OpenAI-compatible /chat/completions endpoint: vLLM, Ollama, LM Studio, TGI, OpenAI,
           OpenRouter, or a hosted vendor's compatibility endpoint

Messages use the OpenAI chat format everywhere. Tool calls come back normalized to
[{"id", "name", "arguments": dict}].
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Callable

import torch


@dataclass
class ModelEntry:
    id: str
    provider: str  # "local" | "openai"
    name: str  # HF id (local) or remote model name
    tier: int  # 1 small, 2 medium, 3 large
    tools: bool = True  # reliable at tool calling?
    context: int = 8192
    cost: float = 0.0  # relative cost per 1k tokens, for routing
    max_concurrency: int = 1
    data_classes: list[str] = field(default_factory=lambda: ["public", "internal", "confidential"])
    endpoint: str | None = None
    api_key_env: str | None = None
    device: str | None = None
    dtype: str | None = None
    enabled: bool = True

    def public(self) -> dict:
        return asdict(self)


@dataclass
class ChatResult:
    text: str
    tool_calls: list[dict]
    model: str
    latency_ms: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    raw: str = ""


class ModelError(Exception):
    pass


_TOOL_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.S)
_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.S)


def parse_hermes(text: str) -> tuple[str, list[dict]]:
    """Parse Qwen/Hermes-style <tool_call>{json}</tool_call> blocks out of generated text."""
    calls = []
    for m in _TOOL_RE.finditer(text):
        try:
            obj = json.loads(m.group(1))
            args = obj.get("arguments", {})
            if isinstance(args, str):
                args = json.loads(args)
            calls.append({"id": "call_" + uuid.uuid4().hex[:8], "name": obj["name"], "arguments": args})
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            raise ModelError(f"malformed tool call from model: {m.group(1)[:200]!r} ({e})")
    clean = _THINK_RE.sub("", _TOOL_RE.sub("", text)).strip()
    return clean, calls


class LocalProvider:
    def __init__(self, entry: ModelEntry, get_model: Callable | None = None, get_lock: Callable | None = None):
        self.entry = entry
        self._get_model = get_model  # share an already-loaded model (e.g. Deltascope's tuned model)
        self._get_lock = get_lock    # ...and the lock that guards its hooks
        self._model = None
        self._own_lock = threading.RLock()
        self.load_error: str | None = None

    @property
    def lock(self):
        return (self._get_lock() if self._get_lock else None) or self._own_lock

    @property
    def loaded(self) -> bool:
        return self._model is not None or (self._get_model is not None and self._get_model() is not None)

    def model(self):
        if self._get_model is not None:
            m = self._get_model()
            if m is None:
                raise ModelError("shared model not loaded yet")
            return m
        if self._model is None:
            from ..loading import load_model

            with self.lock:
                if self._model is None:
                    try:
                        self._model = load_model(self.entry.name, device=self.entry.device, dtype=self.entry.dtype)
                    except Exception as e:
                        self.load_error = f"{type(e).__name__}: {e}"
                        raise ModelError(self.load_error)
        return self._model

    def chat(self, messages: list[dict], tools: list[dict] | None, max_tokens: int, temperature: float) -> ChatResult:
        from ..generate import generate

        m = self.model()
        tok = m.tokenizer
        msgs = []
        for msg in messages:  # chat templates want tool-call arguments as dicts
            msg = dict(msg)
            if msg.get("tool_calls"):
                msg["tool_calls"] = [{"type": "function", "id": c["id"], "function": {"name": c["name"], "arguments": c["arguments"]}}
                                     for c in msg["tool_calls"]]
            msgs.append(msg)
        kw = dict(add_generation_prompt=True, tokenize=True)
        if tools:
            kw["tools"] = tools
        try:
            enc = tok.apply_chat_template(msgs, enable_thinking=False, **kw)
        except TypeError:
            enc = tok.apply_chat_template(msgs, **kw)
        ids = list(enc["input_ids"] if hasattr(enc, "keys") else enc)
        if len(ids) + max_tokens > self.entry.context:
            raise ModelError(f"context overflow: {len(ids)} prompt tokens + {max_tokens} > {self.entry.context}")
        t0 = time.time()
        with self.lock:
            out = generate(m, torch.tensor([ids]), max_tokens=max_tokens, temperature=temperature, seed=0)[0]
        raw = tok.decode(out.token_ids, skip_special_tokens=False)
        raw = raw.replace("<|im_end|>", "").replace("<|endoftext|>", "")
        text, calls = parse_hermes(raw)
        return ChatResult(text, calls, self.entry.id, (time.time() - t0) * 1000, len(ids), len(out.token_ids), raw)


class OpenAICompatProvider:
    def __init__(self, entry: ModelEntry):
        self.entry = entry

    @property
    def configured(self) -> bool:
        return bool(self.entry.endpoint) and (self.entry.api_key_env is None or bool(os.environ.get(self.entry.api_key_env)))

    def chat(self, messages, tools, max_tokens, temperature) -> ChatResult:
        import httpx

        if not self.configured:
            raise ModelError(f"{self.entry.id} is not configured (endpoint / {self.entry.api_key_env})")
        msgs = []
        for msg in messages:
            msg = dict(msg)
            if msg.get("tool_calls"):
                msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                      "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}}
                                     for c in msg["tool_calls"]]
            msgs.append(msg)
        body = {"model": self.entry.name, "messages": msgs, "max_tokens": max_tokens, "temperature": temperature}
        if tools:
            body["tools"] = tools
        headers = {}
        if self.entry.api_key_env:
            headers["Authorization"] = f"Bearer {os.environ[self.entry.api_key_env]}"
        t0 = time.time()
        try:
            r = httpx.post(self.entry.endpoint.rstrip("/") + "/chat/completions", json=body, headers=headers, timeout=300)
        except httpx.HTTPError as e:
            raise ModelError(f"{self.entry.id}: {type(e).__name__}: {e}")
        if r.status_code >= 400:
            raise ModelError(f"{self.entry.id}: HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        msg = data["choices"][0]["message"]
        calls = []
        for c in msg.get("tool_calls") or []:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except json.JSONDecodeError as e:
                raise ModelError(f"malformed tool arguments: {e}")
            calls.append({"id": c.get("id") or "call_" + uuid.uuid4().hex[:8], "name": c["function"]["name"], "arguments": args})
        text = msg.get("content") or ""
        if not calls and "<tool_call>" in text:  # some servers return Hermes text unparsed
            text, calls = parse_hermes(text)
        usage = data.get("usage") or {}
        return ChatResult(_THINK_RE.sub("", text).strip(), calls, self.entry.id, (time.time() - t0) * 1000,
                          usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0), json.dumps(msg)[:4000])


class Registry:
    """Model entries + live health: in-flight counts and a circuit breaker per model."""

    def __init__(self):
        self.entries: dict[str, ModelEntry] = {}
        self.providers: dict[str, object] = {}
        self.inflight: dict[str, int] = {}
        self.failures: dict[str, list[float]] = {}
        self.open_until: dict[str, float] = {}
        self.stats: dict[str, dict] = {}
        self.lock = threading.Lock()

    def add(self, entry: ModelEntry, provider=None) -> None:
        if provider is None:
            provider = LocalProvider(entry) if entry.provider == "local" else OpenAICompatProvider(entry)
        self.entries[entry.id] = entry
        self.providers[entry.id] = provider
        self.inflight.setdefault(entry.id, 0)
        self.stats.setdefault(entry.id, {"calls": 0, "errors": 0, "latency_ms": 0.0, "tokens": 0})

    def health(self, model_id: str) -> tuple[bool, str]:
        e, p = self.entries[model_id], self.providers[model_id]
        if not e.enabled:
            return False, "disabled"
        if time.time() < self.open_until.get(model_id, 0):
            return False, "circuit open after repeated errors"
        if isinstance(p, OpenAICompatProvider) and not p.configured:
            return False, "not configured"
        if isinstance(p, LocalProvider) and p.load_error:
            return False, f"load failed: {p.load_error[:80]}"
        if self.inflight[model_id] >= e.max_concurrency:
            return False, f"busy ({self.inflight[model_id]}/{e.max_concurrency} in flight)"
        return True, "ok"

    def chat(self, model_id: str, messages, tools, max_tokens=512, temperature=0.0) -> ChatResult:
        with self.lock:
            self.inflight[model_id] += 1
        st = self.stats[model_id]
        try:
            res = self.providers[model_id].chat(messages, tools, max_tokens, temperature)
            st["calls"] += 1
            st["latency_ms"] += res.latency_ms
            st["tokens"] += res.prompt_tokens + res.completion_tokens
            return res
        except Exception as e:
            st["calls"] += 1
            st["errors"] += 1
            now = time.time()
            fl = [t for t in self.failures.get(model_id, []) if now - t < 60] + [now]
            self.failures[model_id] = fl
            if len(fl) >= 3:
                self.open_until[model_id] = now + 60
            if isinstance(e, ModelError):
                raise
            raise ModelError(f"{type(e).__name__}: {e}") from e
        finally:
            with self.lock:
                self.inflight[model_id] -= 1

    def describe(self) -> list[dict]:
        out = []
        for mid, e in self.entries.items():
            ok, why = self.health(mid)
            p = self.providers[mid]
            st = self.stats[mid]
            out.append({**e.public(), "healthy": ok, "health": why, "inflight": self.inflight[mid],
                        "loaded": getattr(p, "loaded", None),
                        "calls": st["calls"], "errors": st["errors"],
                        "avg_latency_ms": round(st["latency_ms"] / max(st["calls"] - st["errors"], 1), 1)})
        return out
