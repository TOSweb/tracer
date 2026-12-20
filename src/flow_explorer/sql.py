"""SQL capture through Django's ``connection.execute_wrapper`` API, including
the rows the database returned (captured as Django fetches them, never by
issuing extra fetches)."""

from __future__ import annotations

import datetime
import decimal
import re
import uuid
from time import perf_counter_ns

from flowtrack.tracer import current

_ROWS_SQL = re.compile(r"^\s*(\(\s*)*(SELECT|WITH|PRAGMA|SHOW|EXPLAIN|VALUES)\b|\bRETURNING\b", re.I)


def _cell(v):
    if v is None or isinstance(v, (bool, int, float, str)):
        if isinstance(v, str) and len(v) > 200:
            return v[:200] + "…"
        return v
    if isinstance(v, (datetime.date, datetime.time, datetime.timedelta, decimal.Decimal, uuid.UUID)):
        return str(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"<{len(v)} bytes>"
    return f"<{type(v).__name__}>"


class RowRecorder:
    """Proxy around a DB-API cursor that records fetched rows."""

    def __init__(self, cursor, query: dict, limit: int, redact_cols: set[int]):
        self._cursor = cursor
        self._q = query
        self._limit = limit
        self._redact = redact_cols

    def _record(self, rows):
        q = self._q
        if rows is None:
            return rows
        q["rows_fetched"] += len(rows)
        room = self._limit - len(q["rows"])
        for row in rows[:max(room, 0)]:
            q["rows"].append(["‹redacted›" if i in self._redact else _cell(v)
                              for i, v in enumerate(row)])
        return rows

    def fetchone(self):
        row = self._cursor.fetchone()
        if row is not None:
            self._record([row])
        return row

    def fetchmany(self, *args, **kwargs):
        return self._record(self._cursor.fetchmany(*args, **kwargs))

    def fetchall(self):
        return self._record(self._cursor.fetchall())

    def __iter__(self):
        for row in self._cursor:
            self._record([row])
            yield row

    def __getattr__(self, name):
        return getattr(self._cursor, name)


def ensure_wrappers(connection=None) -> None:
    """Attach a permanent QueryCapture to the connection(s) of this thread.

    It is a no-op unless a recording is active in the current context, so it is
    safe to leave installed. Being permanent (rather than per request) is what
    lets SQL run in other threads (ASGI sync views, Celery workers) be captured."""
    from django.db import connections

    conns = [connection] if connection is not None else connections.all()
    for conn in conns:
        if not any(isinstance(w, QueryCapture) for w in conn.execute_wrappers):
            conn.execute_wrappers.append(QueryCapture(conn.alias, conn.vendor))


def on_connection_created(sender, connection, **kwargs):
    ensure_wrappers(connection)


class QueryCapture:
    def __init__(self, alias: str, vendor: str):
        self.alias = alias
        self.vendor = vendor

    def __call__(self, execute, sql, params, many, context):
        tracer = current()
        if tracer is None:
            return execute(sql, params, many, context)
        from . import conf

        s = conf.get()
        if not s["CAPTURE_SQL"]:
            return execute(sql, params, many, context)
        capture_rows, max_rows = s["CAPTURE_SQL_ROWS"], s["SQL_MAX_ROWS"]
        q = tracer.begin_query(sql, params if not many else list(params or [])[:20], many,
                               alias=self.alias, vendor=self.vendor)
        start = perf_counter_ns()
        try:
            result = execute(sql, params, many, context)
        except Exception as exc:
            q["error"] = f"{type(exc).__name__}: {exc}"[:500]
            raise
        finally:
            q["duration_ms"] = round((perf_counter_ns() - start) / 1e6, 4)
        wrapper = context.get("cursor")
        try:
            raw = wrapper.cursor
            rc = getattr(raw, "rowcount", -1)
            q["rowcount"] = rc if isinstance(rc, int) and rc >= 0 else None
            desc = getattr(raw, "description", None)
            if desc:
                cols = [d[0] for d in desc]
                q["columns"] = cols
                if capture_rows and not many and _ROWS_SQL.search(sql):
                    redact = {i for i, c in enumerate(cols) if tracer.serializer.is_secret(c)}
                    wrapper.cursor = RowRecorder(raw, q, max_rows, redact)
        except Exception:
            pass  # capture is best effort; never break the query
        return result
