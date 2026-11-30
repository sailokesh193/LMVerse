"""Tiny document store on SQLite: every record is (kind, id, parent, status, created, updated, data)."""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path


def now() -> float:
    return time.time()


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(5)}"


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.lock = threading.RLock()
        self.db.execute("""CREATE TABLE IF NOT EXISTS docs (
            kind TEXT, id TEXT, parent TEXT, status TEXT, created REAL, updated REAL, data TEXT,
            PRIMARY KEY (kind, id))""")
        self.db.execute("CREATE INDEX IF NOT EXISTS docs_parent ON docs(kind, parent, created)")
        self.db.execute("CREATE INDEX IF NOT EXISTS docs_status ON docs(kind, status, created)")

    def put(self, kind: str, doc: dict) -> dict:
        t = now()
        doc.setdefault("created", t)
        doc["updated"] = t
        with self.lock:
            self.db.execute(
                "INSERT OR REPLACE INTO docs VALUES (?,?,?,?,?,?,?)",
                (kind, doc["id"], doc.get("parent"), doc.get("status"), doc["created"], t, json.dumps(doc)),
            )
        return doc

    def get(self, kind: str, id: str) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT data FROM docs WHERE kind=? AND id=?", (kind, id)).fetchone()
        return json.loads(row[0]) if row else None

    def list(self, kind: str, parent: str | None = None, status: str | None = None, limit: int = 1000,
             newest_first: bool = True) -> list[dict]:
        q, args = "SELECT data FROM docs WHERE kind=?", [kind]
        if parent is not None:
            q += " AND parent=?"
            args.append(parent)
        if status is not None:
            q += " AND status=?"
            args.append(status)
        q += f" ORDER BY created {'DESC' if newest_first else 'ASC'} LIMIT ?"
        args.append(limit)
        with self.lock:
            return [json.loads(r[0]) for r in self.db.execute(q, args).fetchall()]

    def delete(self, kind: str, id: str) -> None:
        with self.lock:
            self.db.execute("DELETE FROM docs WHERE kind=? AND id=?", (kind, id))

    def update(self, kind: str, id: str, **fields) -> dict:
        with self.lock:
            doc = self.get(kind, id)
            if doc is None:
                raise KeyError(f"{kind} {id} not found")
            doc.update(fields)
            return self.put(kind, doc)
