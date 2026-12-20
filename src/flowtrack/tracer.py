"""The execution recorder. Pure Python: no framework imports.

Two backends drive the same recording model:

* ``monitoring`` (Python 3.12+, default): ``sys.monitoring`` (PEP 669). Events
  are dispatched to the right recording through a ``ContextVar``, so threads
  *and* asyncio tasks are recorded independently and never mixed; library code
  is switched off after its first event, so overhead stays low. It coexists
  with coverage.py and debuggers.
* ``settrace`` (fallback, Python 3.10/3.11): ``sys.settrace`` on the current
  thread. Synchronous code only.
"""

from __future__ import annotations

import contextvars
import dataclasses
import dis
import json
import os
import sys
import threading
import traceback
import uuid
import warnings
from datetime import datetime, timezone
from itertools import islice
from time import perf_counter_ns
from types import CodeType, FrameType
from typing import Any

from . import source
from .config import TraceConfig, never_user_code
from .serializer import PRIMITIVES, Serializer

_current: contextvars.ContextVar["Tracer | None"] = contextvars.ContextVar("flowtrack", default=None)
_current_call: contextvars.ContextVar[dict | None] = contextvars.ContextVar("flowtrack_call", default=None)

CO_VARARGS = 0x04
CO_VARKEYWORDS = 0x08
CO_GENLIKE = 0x20 | 0x80 | 0x200  # generator, coroutine, async generator
CO_ASYNC = 0x80 | 0x200
_IMMUTABLE = PRIMITIVES + (tuple, frozenset)
HAS_MONITORING = hasattr(sys, "monitoring")
_MISSING = object()
_COMPREHENSIONS = ("<listcomp>", "<dictcomp>", "<setcomp>", "<genexpr>")
_NAME_OPS = ("FAST", "DEREF", "CLOSURE")


def line_names(code: CodeType) -> tuple[dict[int, tuple], tuple]:
    """For each line, the local variable names its bytecode reads or writes.

    Between two line events only that line's instructions run, so a local can
    only change on a line that stores it or loads it (to mutate it in place,
    e.g. ``rows.append(x)`` or ``d[k] = v``). Checking just those names after
    each line, instead of every local, is what keeps step-by-step history cheap.
    Instructions without a line number are returned separately (always checked).
    """
    by_line: dict[int, set] = {}
    anyline: set = set()
    line = None
    for ins in dis.get_instructions(code):
        pos = getattr(ins, "positions", None)
        if pos is not None:
            line = pos.lineno
        elif ins.starts_line:  # Python 3.10
            line = ins.starts_line
        if not any(op in ins.opname for op in _NAME_OPS):
            continue
        names = ins.argval if type(ins.argval) is tuple else (ins.argval,)
        target = anyline if line is None else by_line.setdefault(line, set())
        target.update(n for n in names if type(n) is str and not n.startswith("__"))
    return {k: tuple(v) for k, v in by_line.items()}, tuple(anyline)


def current() -> "Tracer | None":
    """The tracer recording in this context (thread or asyncio task), if any."""
    return _current.get()


class _CodeInfo:
    __slots__ = ("key", "name", "qualname", "module", "file", "line", "argnames", "track", "gen",
                 "is_async", "names")


class _Live:
    """Runtime state of a call that has not finished yet."""
    __slots__ = ("rec", "info", "parent", "prev", "last", "cur_line", "pending", "pending_exc",
                 "dirty")

    def __init__(self, rec, info, parent, prev):
        self.rec = rec
        self.info = info
        self.parent = parent
        self.prev = prev
        self.last = None
        self.cur_line = None
        self.pending = None
        self.pending_exc = None
        self.dirty = None  # name -> (line, hit, t_ms): changes skipped by loop sampling


class Tracer:
    def __init__(self, config: TraceConfig | None = None, label: str = "trace",
                 kind: str = "script", meta: dict | None = None):
        self.config = config or TraceConfig()
        self.id = uuid.uuid4().hex
        self.label = label
        self.kind = kind
        self.meta: dict = meta or {}
        self.calls: list[dict] = []
        self.queries: list[dict] = []
        self.events: list[dict] = []
        self.flows: list[dict] = []
        self.sources: dict[str, dict] = {}
        self.exception: dict | None = None
        self.dropped_calls = 0
        self.view_qualnames: set[str] = set()
        self.backend: str | None = None
        self._flow_keys: set = set()
        self._produced: dict[int, tuple] = {}
        self._exc_origin: dict[int, int] = {}
        self._exc_path: dict[int, tuple] = {}
        self._last_exc: Any = None
        self._live: dict[int, _Live] = {}
        self._frames: dict[int, tuple[FrameType, _Live]] = {}  # monitoring backend
        self._stack: list[tuple[FrameType, _Live]] = []        # settrace backend
        self._tokens: tuple | None = None
        self._t0 = 0
        self._done = False
        self._lock = threading.Lock()
        self._thread = threading.get_ident()
        self.started_at = ""
        self.duration_ms = 0.0
        self.serializer = Serializer(self.config, self._produced)
        # step-by-step snapshots are previews: smaller limits keep long loops cheap
        cfg = self.config
        self._hist_ser = Serializer(dataclasses.replace(
            cfg, max_items=min(cfg.max_items, cfg.var_preview_items),
            max_depth=min(cfg.max_depth, 3)), self._produced)
        self.root = self._new_call(None, None, label, label, "", "", None, None)

    # ------------------------------------------------------------------ control
    def start(self) -> "Tracer":
        if _current.get() is not None:
            raise RuntimeError("a tracer is already active in this context")
        _patch_threads()
        self._t0 = perf_counter_ns()
        self.started_at = datetime.now(timezone.utc).isoformat()
        self._tokens = (_current.set(self), _current_call.set(self.root))
        if self.config.capture_functions:
            self.backend = self._attach()
        return self

    def _attach(self) -> str | None:
        want = self.config.backend
        if want in ("auto", "monitoring") and HAS_MONITORING and _monitor.attach():
            return "monitoring"
        if want == "monitoring" and not HAS_MONITORING:
            warnings.warn("flowtrack: sys.monitoring needs Python 3.12+; using settrace", stacklevel=3)
        if sys.gettrace() is None:
            sys.settrace(self._st_global)
            return "settrace"
        warnings.warn("flowtrack: another trace function (debugger/coverage) is active; "
                      "function calls will not be recorded.", stacklevel=3)
        return None

    def stop(self) -> "Tracer":
        self._done = True  # threads started during the recording may outlive it
        if self.backend == "monitoring":
            _monitor.detach()
        elif self.backend == "settrace" and sys.gettrace() == self._st_global:
            sys.settrace(None)
        if self._tokens:
            for var, tok in zip((_current, _current_call), self._tokens):
                try:
                    var.reset(tok)
                except ValueError:  # stopped from another context
                    var.set(None)
            self._tokens = None
        now = self._now()
        self.duration_ms = now
        self.root["duration_ms"] = now
        for live in self._live.values():  # still open: generators never finished, etc.
            if live.rec["duration_ms"] is None:
                live.rec["duration_ms"] = round(now - live.rec["start_ms"], 4)
                live.rec["unfinished"] = True
        self._live.clear()
        self._frames.clear()
        self._stack.clear()
        self._produced.clear()
        self._last_exc = None
        return self

    def __enter__(self) -> "Tracer":
        return self.start()

    def __exit__(self, et, exc, tb) -> None:
        self.stop()
        if exc is not None:
            self.record_exception(exc)

    # ------------------------------------------------------------------ helpers
    def _now(self) -> float:
        return round((perf_counter_ns() - self._t0) / 1e6, 4)

    def _new_call(self, parent, info, name, qualname, module, file, line, call_line) -> dict:
        with self._lock:  # calls may be added from several threads
            rec = self._new_call_locked(parent, info, name, qualname, module, file, line, call_line)
        return rec

    def _new_call_locked(self, parent, info, name, qualname, module, file, line, call_line) -> dict:
        rec = {
            "id": len(self.calls),
            "parent": parent["id"] if parent else None,
            "depth": parent["depth"] + 1 if parent else 0,
            "key": info.key if info else None,
            "name": name,
            "qualname": qualname,
            "module": module,
            "file": file,
            "line": line,
            "call_line": call_line,
            "start_ms": self._now() if self._t0 else 0.0,
            "duration_ms": None,
            "args": [],
            "ret": None,
            "locals": None,
            "lines": {},
            "vars": [],
            "exception": None,
            "handled": [],
            "queries": [],
            "events": [],
            "children": [],
        }
        self.calls.append(rec)
        if parent:
            parent["children"].append(rec["id"])
        return rec

    def _info(self, code: CodeType, frame: FrameType):
        cfg = self.config
        cache = cfg._code_cache
        info = cache.get(code)
        if info is not None:
            return info
        info = False
        name = code.co_name
        if not name.startswith("<"):
            path = cfg._user_path(code.co_filename)
            if path:
                module = frame.f_globals.get("__name__", "") or ""
                if not cfg.is_excluded(module, path):
                    qual = getattr(code, "co_qualname", name)
                    info = _CodeInfo()
                    info.key = f"{module}.{qual}:{code.co_firstlineno}"
                    info.name = name
                    info.qualname = qual
                    info.module = module
                    info.file = cfg.display_path(path)
                    info.line = code.co_firstlineno
                    n = code.co_argcount + code.co_kwonlyargcount
                    n += bool(code.co_flags & CO_VARARGS) + bool(code.co_flags & CO_VARKEYWORDS)
                    info.argnames = code.co_varnames[:n]
                    info.track = cfg.tracks_variables(f"{module}.{qual}")
                    info.names = line_names(code) if info.track else None
                    info.gen = bool(code.co_flags & CO_GENLIKE)
                    info.is_async = bool(code.co_flags & CO_ASYNC)
        cache[code] = info
        return info

    # ------------------------------------------------------------------ recording core
    def _open(self, frame: FrameType, info: _CodeInfo, parent: dict, call_line) -> _Live | None:
        if len(self.calls) > self.config.max_calls:
            self.dropped_calls += 1
            return None
        cfg = self.config
        rec = self._new_call(parent, info, info.name, info.qualname, info.module,
                             info.file, info.line, call_line)
        if info.gen:
            rec["generator"] = True
        if info.is_async:
            rec["async"] = True
        if self._thread != threading.get_ident():
            rec["thread"] = threading.current_thread().name
        if info.qualname in self.view_qualnames:
            rec["is_view"] = True
            self.view_qualnames.discard(info.qualname)
        if info.key not in self.sources:
            snap = source.snapshot(frame.f_code)
            if snap:
                self.sources[info.key] = dict(snap, file=info.file)
        prev: dict = {}
        if cfg.capture_arguments:
            f_locals = frame.f_locals
            ser = self.serializer
            for name in info.argnames:
                if name in f_locals:
                    found: list = []
                    val = f_locals[name]
                    node = ser.named(name, val, found)
                    rec["args"].append([name, node])
                    if info.track:
                        prev[name] = (val, json.dumps(node, default=str))
                    for src_call, path in sorted(found, key=lambda f: f[1] != ""):
                        self._add_flow(src_call, rec["id"], name, path)
        live = _Live(rec, info, parent, prev)
        self._live[rec["id"]] = live
        return live

    def _line(self, live: _Live, frame: FrameType, ln: int) -> None:
        if self.config.capture_lines:
            lines = live.rec["lines"]
            lines[ln] = lines.get(ln, 0) + 1
        if live.info.track and live.last is not None:
            self._diff(frame, live, live.info.names)
        live.last = ln
        live.cur_line = ln

    def _exc(self, live: _Live, frame: FrameType, exc: BaseException, line: int | None,
             tb=None) -> dict:
        origin = exc is not self._last_exc
        self._last_exc = exc
        info = {
            "type": type(exc).__qualname__,
            "module": type(exc).__module__,
            "message": self.serializer._safe_str(exc),
            "line": line,
            "origin": origin,
        }
        if origin:
            self._exc_origin[id(exc)] = live.rec["id"]
            if self.config.capture_locals:
                info["locals"] = self._locals(frame) + self._comprehension_locals(exc, frame, tb)
        entry = self._exc_path.setdefault(id(exc), (exc, []))
        # The exception reached this frame from a callee, so those callees raised it.
        self._promote(entry[1], keep=live.rec)
        entry[1].append((live.rec, info))
        if live.pending is not None and live.pending_exc is not exc:
            live.rec["handled"].append(live.pending)  # an earlier exception was caught
        live.pending, live.pending_exc = info, exc
        return info

    def _promote(self, seen: list, keep: dict | None = None) -> None:
        for r, inf in seen:
            if r is keep or r["exception"] is not None:
                continue
            if inf in r["handled"]:
                r["handled"].remove(inf)
            r["exception"] = inf
            r["ret"] = None

    def _close(self, live: _Live, frame: FrameType, value: Any, raised: dict | None) -> None:
        rec = live.rec
        rec["duration_ms"] = round(self._now() - rec["start_ms"], 4)
        cfg = self.config
        if live.info.track and live.last is not None:
            if live.dirty:
                self._flush_dirty(frame, live)
            self._diff(frame, live, None)  # final check: every local
        live.prev = {}
        if raised is not None:
            rec["exception"] = raised
        else:
            if live.pending is not None:
                rec["handled"].append(live.pending)
            if cfg.capture_return_values:
                rec["ret"] = self.serializer.dump(value)
        live.pending = live.pending_exc = None
        if cfg.capture_locals:
            rec["locals"] = self._locals(frame)
        if raised is None and cfg.capture_return_values:
            self._register(value, rec["id"])
        self._live.pop(rec["id"], None)

    def _comprehension_locals(self, exc: BaseException, frame: FrameType, tb=None) -> list:
        """If the error started inside a comprehension or generator expression of
        this function (its own hidden frame: always for ``(... for x in ...)``,
        and for list/dict/set comprehensions before Python 3.12), add that
        frame's variables, so ``[1 / x for x in xs]`` still shows ``x``."""
        tb = tb or exc.__traceback__  # settrace hands over the traceback separately
        while tb is not None and tb.tb_next is not None:
            tb = tb.tb_next
        inner = tb.tb_frame if tb is not None else None
        if (inner is None or inner is frame or inner.f_code.co_name not in _COMPREHENSIONS
                or inner.f_code.co_filename != frame.f_code.co_filename):
            return []
        ser = self.serializer
        return [[k, ser.named(k, v)] for k, v in inner.f_locals.items()
                if type(k) is str and k[:1] not in (".", "_")]

    def _locals(self, frame) -> list:
        ser = self.serializer
        return [[k, ser.named(k, v)] for k, v in frame.f_locals.items()
                if type(k) is str and not k.startswith("__")]

    def _diff(self, frame, live: _Live, names) -> None:
        """Record locals that changed while line ``live.last`` ran.

        ``names`` (from :func:`line_names`) limits the check to the variables
        that line can touch; ``None`` checks every local. In long loops only
        every Nth pass is recorded (the last value is always kept).
        """
        rec = live.rec
        vars_ = rec["vars"]
        cfg = self.config
        if len(vars_) >= cfg.max_var_events:
            rec["vars_truncated"] = True
            return
        line = live.last
        f_locals = frame.f_locals
        if names is None:
            items = [(k, v) for k, v in f_locals.items()
                     if type(k) is str and not k.startswith("__")]
        else:
            by_line, anyline = names
            want = by_line.get(line, ())
            if anyline:
                want = want + anyline
            if not want:
                return
            items = []
            for k in want:
                v = f_locals.get(k, _MISSING)
                if v is not _MISSING:
                    items.append((k, v))
        prev = live.prev
        hit = rec["lines"].get(line, 1)
        after, every = cfg.var_sample_after, cfg.var_sample_every
        sampled_out = names is not None and after and hit > after and hit % every
        ser = self._hist_ser
        for name, val in items:
            p = prev.get(name)
            if p is not None and p[0] is val and type(val) in _IMMUTABLE:
                continue
            if sampled_out:  # remember it; the final value is recorded on return
                if live.dirty is None:
                    live.dirty = {}
                live.dirty[name] = (line, hit, self._now())
                rec["vars_sampled"] = True
                continue
            node = ser.named(name, val)
            s = json.dumps(node, default=str)
            prev[name] = (val, s)
            if live.dirty:
                live.dirty.pop(name, None)
            if p is not None and p[1] == s:
                continue
            vars_.append({"line": line, "name": name, "value": node,
                          "hit": hit, "t_ms": self._now()})

    def _flush_dirty(self, frame, live: _Live) -> None:
        """Changes skipped by loop sampling and not seen since: record the value
        they ended with, at the line and pass where they last changed."""
        rec = live.rec
        prev = live.prev
        f_locals = frame.f_locals
        ser = self._hist_ser
        added = False
        for name, (line, hit, t) in live.dirty.items():
            val = f_locals.get(name, _MISSING)
            if val is _MISSING:
                continue
            node = ser.named(name, val)
            s = json.dumps(node, default=str)
            p = prev.get(name)
            prev[name] = (val, s)
            if p is None or p[1] != s:
                rec["vars"].append({"line": line, "name": name, "value": node,
                                    "hit": hit, "t_ms": t})
                added = True
        live.dirty = None
        if added:
            rec["vars"].sort(key=lambda e: e["t_ms"])

    def _register(self, obj: Any, call_id: int) -> None:
        """Remember produced objects (for the recording's lifetime only) so later
        arguments can be traced back to the function that returned them."""
        if type(obj) in PRIMITIVES:
            return
        produced = self._produced
        produced[id(obj)] = (obj, call_id, "")
        t = type(obj)
        items = None
        if issubclass(t, (list, tuple)):
            items = enumerate(obj[:500])
        elif issubclass(t, dict):
            items = islice(obj.items(), 500)
        else:
            try:
                cache = object.__getattribute__(obj, "__dict__").get("_result_cache")
            except AttributeError:
                cache = None
            if type(cache) is list:  # evaluated Django QuerySet
                items = enumerate(cache[:500])
        if items is not None:
            for k, v in items:
                if type(v) not in PRIMITIVES:
                    produced[id(v)] = (v, call_id, f"[{k!r}]")

    def _add_flow(self, src: int, dst: int, arg: str, path: str) -> None:
        if src == dst:
            return
        key = (src, dst, arg)
        if key in self._flow_keys:
            return
        self._flow_keys.add(key)
        self.flows.append({"from": src, "to": dst, "arg": arg, "path": path})

    def _parent(self) -> dict:
        rec = _current_call.get()
        if rec is None or (rec is not self.root and rec["id"] not in self._live):
            return self.root
        return rec

    # ------------------------------------------------------------------ settrace backend
    def _st_global(self, frame: FrameType, event: str, arg: Any):
        if event != "call":
            return None
        info = self._info(frame.f_code, frame)
        if not info:
            return None
        if self._stack:
            pframe, plive = self._stack[-1]
            parent, call_line = plive.rec, pframe.f_lineno
        else:
            parent, call_line = self.root, None
        live = self._open(frame, info, parent, call_line)
        if live is None:
            return None
        self._stack.append((frame, live))
        _current_call.set(live.rec)

        def local(frame, event, arg):
            if event == "line":
                if live.pending is not None:  # execution continued: it was caught
                    live.rec["handled"].append(live.pending)
                    live.pending = live.pending_exc = None
                self._line(live, frame, frame.f_lineno)
                return local
            if event == "return":
                raised = live.pending
                live.pending = None
                self._close(live, frame, arg, raised)
                stack = self._stack
                while stack:
                    _, top = stack.pop()
                    if top is live:
                        break
                _current_call.set(live.parent)
                return None
            if event == "exception":
                if not (info.gen and issubclass(arg[0], (StopIteration, StopAsyncIteration))):
                    self._exc(live, frame, arg[1], frame.f_lineno, arg[2])
            return local

        return local

    # ------------------------------------------------------------------ monitoring backend
    def _m_start(self, frame: FrameType, info: _CodeInfo) -> None:
        parent = self._parent()
        plive = self._live.get(parent["id"]) if parent is not self.root else None
        live = self._open(frame, info, parent, plive.cur_line if plive else None)
        if live is None:
            return
        self._frames[id(frame)] = (frame, live)
        _current_call.set(live.rec)

    def _m_live(self, frame: FrameType) -> _Live | None:
        entry = self._frames.get(id(frame))
        return entry[1] if entry is not None and entry[0] is frame else None

    def _m_end(self, frame: FrameType, value: Any, exc: BaseException | None) -> None:
        live = self._m_live(frame)
        if live is None:
            return
        del self._frames[id(frame)]
        raised = None
        if exc is not None:
            raised = live.pending if live.pending_exc is exc else None
            if raised is None:
                raised = self._exc(live, frame, exc, live.cur_line)
            live.pending = live.pending_exc = None
        self._close(live, frame, value, raised)
        _current_call.set(live.parent)

    # ------------------------------------------------------------------ adapter API
    def current_call(self) -> tuple[dict, int | None]:
        rec = self._parent()
        live = self._live.get(rec["id"]) if rec is not self.root else None
        return rec, (live.cur_line if live else None)

    def begin_query(self, sql: str, params: Any, many: bool = False, **extra) -> dict:
        rec, line = self.current_call()
        q = {
            "idx": len(self.queries),
            "call": rec["id"],
            "line": line,
            "sql": sql,
            "params": self.serializer.dump(params),
            "many": many,
            "start_ms": self._now(),
            "duration_ms": None,
            "rowcount": None,
            "columns": None,
            "rows": [],
            "rows_fetched": 0,
            "error": None,
            **extra,
        }
        self.queries.append(q)
        rec["queries"].append(q["idx"])
        return q

    def add_event(self, type_: str, data: dict) -> dict:
        rec, line = self.current_call()
        ev = {"seq": len(self.events), "type": type_, "call": rec["id"], "line": line,
              "t_ms": self._now(), "data": data}
        self.events.append(ev)
        rec["events"].append(ev["seq"])
        return ev

    def record_exception(self, exc: BaseException) -> None:
        cfg = self.config
        entry = self._exc_path.get(id(exc))
        if entry is not None and entry[0] is exc:
            self._promote(entry[1])
        frames = []
        for fs in traceback.extract_tb(exc.__traceback__):
            path = cfg._user_path(fs.filename)
            frames.append({
                "file": cfg.display_path(path) if path else fs.filename,
                "line": fs.lineno,
                "name": fs.name,
                "code": (fs.line or "")[:300],
                "user": bool(path) and not cfg.is_excluded("", path),
            })
        self.exception = {
            "type": type(exc).__qualname__,
            "module": type(exc).__module__,
            "message": self.serializer._safe_str(exc),
            "traceback": frames,
            "call": self._exc_origin.get(id(exc)),
        }

    # ------------------------------------------------------------------ output
    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "started_at": self.started_at,
            "duration_ms": self.duration_ms,
            "meta": self.meta,
            "backend": self.backend,
            "calls": self.calls,
            "queries": self.queries,
            "events": self.events,
            "flows": self.flows,
            "sources": self.sources,
            "exception": self.exception,
            "dropped_calls": self.dropped_calls,
            "pid": os.getpid(),
            "python": ".".join(map(str, sys.version_info[:3])),
        }


# ---------------------------------------------------------------------- threads
_threads_patched = False


def _patch_threads() -> None:
    """Make threads started during a recording part of it.

    A new thread does not inherit ContextVars, so it would not know which
    recording (or which call) it belongs to. ``Thread.start`` and
    ``ThreadPoolExecutor.submit`` are wrapped once, process-wide; outside a
    recording the wrappers only do one ContextVar lookup. The calls a thread
    makes appear under the function that started it (``sys.monitoring``
    backend; ``settrace`` only follows the thread that started recording).
    """
    global _threads_patched
    if _threads_patched:
        return
    _threads_patched = True
    from concurrent.futures import ThreadPoolExecutor

    start = threading.Thread.start
    submit = ThreadPoolExecutor.submit

    def flowtrack_start(self, *a, **kw):
        if _current.get() is not None and not getattr(self, "_flowtrack_ctx", False):
            ctx = contextvars.copy_context()
            run = self.run
            self._flowtrack_ctx = True
            self.run = lambda: ctx.run(run)
        return start(self, *a, **kw)

    def flowtrack_submit(self, fn, /, *args, **kwargs):
        if _current.get() is not None:
            return submit(self, contextvars.copy_context().run, fn, *args, **kwargs)
        return submit(self, fn, *args, **kwargs)

    flowtrack_start.__wrapped__ = start
    flowtrack_submit.__wrapped__ = submit
    threading.Thread.start = flowtrack_start
    ThreadPoolExecutor.submit = flowtrack_submit


# ---------------------------------------------------------------------- sys.monitoring
class _Monitor:
    """Process-wide sys.monitoring registration, shared by all active tracers."""

    def __init__(self):
        self.lock = threading.Lock()
        self.tool: int | None = None
        self.active = 0

    def attach(self) -> bool:
        with self.lock:
            if self.tool is None:
                self.tool = self._claim()
                if self.tool is None:
                    return False
            if self.active == 0:
                sys.monitoring.set_events(self.tool, _EVENTS)
            self.active += 1
            return True

    def detach(self) -> None:
        with self.lock:
            self.active -= 1
            if self.active <= 0:
                self.active = 0
                sys.monitoring.set_events(self.tool, 0)

    @staticmethod
    def _claim() -> int | None:
        M = sys.monitoring
        # 3 and 4 are unreserved; leave DEBUGGER, COVERAGE and PROFILER ids to those tools
        for tool in (3, 4, M.PROFILER_ID):
            if M.get_tool(tool) is None:
                M.use_tool_id(tool, "flowtrack")
                for ev, cb in _CALLBACKS.items():
                    M.register_callback(tool, ev, cb)
                return tool
        warnings.warn("flowtrack: no free sys.monitoring tool id", stacklevel=4)
        return None


_monitor = _Monitor()

if HAS_MONITORING:
    _M = sys.monitoring
    _E = _M.events
    _DISABLE = _M.DISABLE
    _getframe = sys._getframe

    def _cb_start(code, offset):
        t = _current.get()
        if t is None or t._done:
            return _DISABLE if never_user_code(code) else None
        frame = _getframe(1)
        info = t._info(code, frame)
        if not info:
            return _DISABLE if never_user_code(code) else None
        t._m_start(frame, info)
        return None

    def _cb_resume(code, offset, *exc):
        t = _current.get()
        if t is None or t._done:
            return _DISABLE if not exc and never_user_code(code) else None
        live = t._m_live(_getframe(1))
        if live is None:
            return _DISABLE if not exc and never_user_code(code) else None
        live.rec["resumes"] = live.rec.get("resumes", 0) + 1
        _current_call.set(live.rec)
        return None

    def _cb_yield(code, offset, value):
        t = _current.get()
        if t is None or t._done:
            return _DISABLE if never_user_code(code) else None
        live = t._m_live(_getframe(1))
        if live is None:
            return _DISABLE if never_user_code(code) else None
        _current_call.set(live.parent)
        return None

    def _cb_return(code, offset, value):
        t = _current.get()
        if t is None or t._done:
            return _DISABLE if never_user_code(code) else None
        t._m_end(_getframe(1), value, None)
        return None

    def _cb_unwind(code, offset, exc):  # cannot be disabled
        t = _current.get()
        if t is not None and not t._done:
            t._m_end(_getframe(1), None, exc)

    _STOP = (StopIteration, StopAsyncIteration)

    def _cb_raise(code, offset, exc):  # cannot be disabled
        t = _current.get()
        if t is None or t._done:
            return
        if code.co_flags & CO_GENLIKE and isinstance(exc, _STOP):
            return  # how await/yield from deliver values: machinery, not an error
        frame = _getframe(1)
        live = t._m_live(frame)
        if live is not None:
            t._exc(live, frame, exc, frame.f_lineno)

    def _cb_line(code, line):
        t = _current.get()
        if t is None or t._done:
            return _DISABLE if never_user_code(code) else None
        frame = _getframe(1)
        live = t._m_live(frame)
        if live is None:
            return _DISABLE if never_user_code(code) else None
        t._line(live, frame, line)
        return None

    _CALLBACKS = {
        _E.PY_START: _cb_start,
        _E.PY_RESUME: _cb_resume,
        _E.PY_THROW: _cb_resume,
        _E.PY_YIELD: _cb_yield,
        _E.PY_RETURN: _cb_return,
        _E.PY_UNWIND: _cb_unwind,
        _E.RAISE: _cb_raise,
        _E.LINE: _cb_line,
    }
    _EVENTS = 0
    for _ev in _CALLBACKS:
        _EVENTS |= _ev
