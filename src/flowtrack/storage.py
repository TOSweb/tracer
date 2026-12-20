"""SQLite trace storage. Uses the stdlib sqlite3 module directly so storing a
trace never shows up as a query inside the traced application."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import zlib
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS executions (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    method TEXT,
    path TEXT,
    status INTEGER,
    error INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    duration_ms REAL,
    n_calls INTEGER,
    n_queries INTEGER,
    data BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS executions_started ON executions(started_at);
CREATE TABLE IF NOT EXISTS prefs (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
# Columns added after v0.1; ALTERed into existing databases.
_EXTRA = {"ref": "TEXT", "parent": "TEXT", "state": "TEXT"}

_stores: dict[str, "TraceStore"] = {}
_lock = threading.Lock()


def get_store(path: str, max_executions: int = 200) -> "TraceStore":
    path = os.path.abspath(path)
    with _lock:
        store = _stores.get(path)
        if store is None:
            store = _stores[path] = TraceStore(path, max_executions)
        store.max_executions = max_executions
        return store


class TraceStore:
    def __init__(self, path: str, max_executions: int = 200):
        self.path = path
        self.max_executions = max_executions
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        c = self._conn()
        try:
            with c:
                c.executescript(_SCHEMA)
                have = {r[1] for r in c.execute("PRAGMA table_info(executions)")}
                for col, typ in _EXTRA.items():
                    if col not in have:
                        c.execute(f"ALTER TABLE executions ADD COLUMN {col} {typ}")
                c.execute("CREATE INDEX IF NOT EXISTS executions_ref ON executions(ref)")
        finally:
            c.close()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=10)
        c.execute("PRAGMA journal_mode=WAL")
        return c

    def save(self, data: dict) -> None:
        meta = data.get("meta", {})
        req = meta.get("request", {})
        resp = meta.get("response", {})
        task = meta.get("task") or {}
        state = task.get("state")
        blob = zlib.compress(json.dumps(data, default=str, separators=(",", ":")).encode(), 1)
        row = (
            data["id"], data["kind"], data["label"], req.get("method"), req.get("path"),
            resp.get("status"),
            int(bool(data.get("exception")) or (resp.get("status") or 0) >= 500 or state == "FAILURE"),
            data["started_at"], data.get("duration_ms"), len(data["calls"]) - 1,
            len(data["queries"]), blob, task.get("id"),
            (task.get("parent") or {}).get("execution"), state,
        )
        c = self._conn()
        try:
            with c:
                c.execute(
                    "INSERT OR REPLACE INTO executions (id, kind, label, method, path, status, "
                    "error, started_at, duration_ms, n_calls, n_queries, data, ref, parent, state) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", row)
                c.execute(
                    "DELETE FROM executions WHERE id NOT IN "
                    "(SELECT id FROM executions ORDER BY started_at DESC LIMIT ?)",
                    (self.max_executions,),
                )
        finally:
            c.close()

    def list(self, q: str = "", errors_only: bool = False, kind: str = "",
             limit: int = 100, ref: str = "", parent: str = "") -> list[dict[str, Any]]:
        sql = ("SELECT id, kind, label, method, path, status, error, started_at, duration_ms, "
               "n_calls, n_queries, ref, parent, state FROM executions WHERE 1=1")
        args: list = []
        if ref:
            sql += " AND ref = ?"
            args.append(ref)
        if parent:
            sql += " AND parent = ?"
            args.append(parent)
        if q:
            sql += " AND label LIKE ?"
            args.append(f"%{q}%")
        if errors_only:
            sql += " AND error = 1"
        if kind:
            sql += " AND kind = ?"
            args.append(kind)
        sql += " ORDER BY started_at DESC LIMIT ?"
        args.append(limit)
        c = self._conn()
        try:
            c.row_factory = sqlite3.Row
            return [dict(r) for r in c.execute(sql, args)]
        finally:
            c.close()

    def get(self, exec_id: str) -> dict | None:
        c = self._conn()
        try:
            row = c.execute("SELECT data FROM executions WHERE id = ?", (exec_id,)).fetchone()
        finally:
            c.close()
        return json.loads(zlib.decompress(row[0])) if row else None

    # UI choices that change what gets recorded (shared by every process using this db)
    def watched(self) -> list[str]:
        c = self._conn()
        try:
            row = c.execute("SELECT value FROM prefs WHERE key = 'watch'").fetchone()
        finally:
            c.close()
        return json.loads(row[0]) if row else []

    def set_watched(self, name: str, on: bool) -> list[str]:
        names = set(self.watched())
        (names.add if on else names.discard)(name)
        out = sorted(names)
        c = self._conn()
        try:
            with c:
                c.execute("INSERT OR REPLACE INTO prefs (key, value) VALUES ('watch', ?)",
                          (json.dumps(out),))
        finally:
            c.close()
        return out

    def clear(self) -> None:
        c = self._conn()
        try:
            with c:
                c.execute("DELETE FROM executions")
        finally:
            c.close()
