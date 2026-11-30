"""Governance for the Deltascope API: who may call what, how often, and a record of every call.

* Keys     API keys with scopes, stored only as SHA-256 hashes (runs/governance/keys.json).
* Scopes   read  - reports, readouts, vocabulary, brief, gate
           run   - start analyses / projector fits (GPU-heavy jobs)
           steer - generation with interventions that ADD fine-tune behavior
           steer:remove - interventions that SUBTRACT post-training (can strip safety behavior)
           workers:admin - create / edit / pause workers, grants, knowledge, datasets
           workers:run - start runs (worker identities hold only this, for their own worker)
           approve - decide pending approvals (human-in-the-loop)
           admin - audit log, key management; implies every scope
* Limits   token-bucket rate limits per key and scope; bounded inputs (see guardrails.py)
* Audit    append-only JSONL where each entry carries the hash of the previous one, so any edit
           or deletion breaks the chain (verify_chain()).
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

SCOPES = ("read", "run", "steer", "steer:remove", "workers:admin", "workers:run", "approve", "admin")

# requests per minute, per key, per scope
DEFAULT_RATES = {"read": 120, "run": 4, "steer": 20, "steer:remove": 10, "admin": 60,
                 "workers:admin": 60, "workers:run": 30, "approve": 60}


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


@dataclass
class ApiKey:
    key_id: str
    name: str
    scopes: list[str]
    key_hash: str
    created: str
    revoked: bool = False


class KeyStore:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.keys: dict[str, ApiKey] = {}
        if path.exists():
            for k in json.loads(path.read_text()):
                self.keys[k["key_id"]] = ApiKey(**k)

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps([k.__dict__ for k in self.keys.values()], indent=1))
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)

    def create(self, name: str, scopes: list[str]) -> tuple[str, ApiKey]:
        bad = [s for s in scopes if s not in SCOPES]
        if bad:
            raise ValueError(f"unknown scopes {bad}; valid: {SCOPES}")
        key_id = secrets.token_hex(4)
        secret = f"ds_{key_id}_{secrets.token_urlsafe(24)}"
        k = ApiKey(key_id, name, sorted(set(scopes)), _h(secret), time.strftime("%Y-%m-%dT%H:%M:%S"))
        with self.lock:
            self.keys[key_id] = k
            self._save()
        return secret, k

    def revoke(self, key_id: str) -> None:
        with self.lock:
            self.keys[key_id].revoked = True
            self._save()

    def resolve(self, secret: str | None) -> ApiKey | None:
        if not secret or not secret.startswith("ds_"):
            return None
        parts = secret.split("_", 2)
        k = self.keys.get(parts[1]) if len(parts) == 3 else None
        if k is None or k.revoked or not secrets.compare_digest(k.key_hash, _h(secret)):
            return None
        return k

    def public(self) -> list[dict]:
        return [{k: v for k, v in key.__dict__.items() if k != "key_hash"} for key in self.keys.values()]


class RateLimiter:
    """Token bucket per (key, scope)."""

    def __init__(self, rates: dict[str, int] | None = None):
        self.rates = rates or DEFAULT_RATES
        self.buckets: dict[tuple[str, str], tuple[float, float]] = {}
        self.lock = threading.Lock()

    def allow(self, key_id: str, scope: str) -> tuple[bool, float]:
        rate = self.rates.get(scope, 60)
        cap, per_s = float(rate), rate / 60.0
        now = time.monotonic()
        with self.lock:
            tokens, last = self.buckets.get((key_id, scope), (cap, now))
            tokens = min(cap, tokens + (now - last) * per_s)
            if tokens < 1:
                self.buckets[(key_id, scope)] = (tokens, now)
                return False, (1 - tokens) / per_s
            self.buckets[(key_id, scope)] = (tokens - 1, now)
            return True, 0.0


GENESIS = "0" * 64


class AuditLog:
    """Hash-chained JSONL. Prompt text can be stored, hashed, or dropped (redact mode)."""

    def __init__(self, path: Path, redact: str = "hash"):
        assert redact in ("none", "hash", "drop")
        self.path, self.redact = path, redact
        self.lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.last_hash = GENESIS
        self.count = 0
        if path.exists():
            for line in path.read_text().splitlines():
                if line.strip():
                    self.last_hash = json.loads(line)["hash"]
                    self.count += 1

    def _redact(self, params: dict) -> dict:
        out = {}
        for k, v in params.items():
            if k in ("text", "prompt") and isinstance(v, str):
                if self.redact == "hash":
                    v = {"sha256": _h(v)[:16], "chars": len(v)}
                elif self.redact == "drop":
                    continue
            out[k] = v
        return out

    def record(self, *, key_id: str | None, key_name: str | None, endpoint: str, scope: str | None,
               params: dict, status: int, decision: str, ms: float, note: str | None = None) -> dict:
        with self.lock:
            entry = {
                "seq": self.count, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "key_id": key_id,
                "key_name": key_name, "endpoint": endpoint, "scope": scope, "params": self._redact(params),
                "status": status, "decision": decision, "ms": round(ms, 1), "note": note,
                "prev": self.last_hash,
            }
            entry["hash"] = _h(json.dumps(entry, sort_keys=True))
            with open(self.path, "a") as f:
                f.write(json.dumps(entry) + "\n")
            self.last_hash = entry["hash"]
            self.count += 1
            return entry

    def tail(self, n: int = 200) -> list[dict]:
        if not self.path.exists():
            return []
        lines = self.path.read_text().splitlines()[-n:]
        return [json.loads(l) for l in lines if l.strip()]

    def verify_chain(self) -> dict:
        prev = GENESIS
        n = 0
        if self.path.exists():
            for line in self.path.read_text().splitlines():
                if not line.strip():
                    continue
                e = json.loads(line)
                h = e.pop("hash")
                if e["prev"] != prev or _h(json.dumps(e, sort_keys=True)) != h:
                    return {"ok": False, "entries": n, "broken_at": e.get("seq")}
                prev = h
                n += 1
        return {"ok": True, "entries": n, "head": prev}


@dataclass
class Governance:
    root: Path
    redact: str = "hash"
    rates: dict = field(default_factory=lambda: dict(DEFAULT_RATES))

    def __post_init__(self):
        self.keys = KeyStore(self.root / "keys.json")
        self.limiter = RateLimiter(self.rates)
        self.audit = AuditLog(self.root / "audit.jsonl", self.redact)

    def bootstrap_admin(self) -> str | None:
        """Create an admin key on first start. Returns the secret (shown once) or None."""
        if any(not k.revoked and "admin" in k.scopes for k in self.keys.keys.values()):
            return None
        secret, _ = self.keys.create("bootstrap-admin", list(SCOPES))
        p = self.root / "ADMIN_KEY"
        p.write_text(secret + "\n")
        os.chmod(p, 0o600)
        return secret
