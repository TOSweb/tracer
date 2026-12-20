"""Record Celery tasks as their own executions, linked to whatever enqueued them.

    from flowtrace.integrations import celery as flow_celery
    flow_celery.install(config=TraceConfig(include=[...]), db=".flowtrace/traces.sqlite3")

The Django app calls ``install`` automatically when Celery is installed
(``FLOW_EXPLORER["CAPTURE_TASKS"]``).

* ``before_task_publish``: when a recording is active (e.g. inside a request),
  a ``task.sent`` event is added and the message carries a ``flowtrace_parent``
  header pointing back at the execution and call that enqueued it.
* ``task_prerun`` / ``task_postrun``: one recording per task run, ``kind="task"``.
  Tasks executed eagerly inside an active recording simply appear as nested
  calls of that recording.
* ``task_failure`` / ``task_retry``: exceptions and retries.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable

from ..config import TraceConfig
from ..storage import get_store
from ..tracer import Tracer, current

log = logging.getLogger("flowtrace.celery")
HEADER = "flowtrace_parent"

_state = threading.local()
_installed: dict = {}


def _running() -> dict:
    if not hasattr(_state, "tracers"):
        _state.tracers = {}
    return _state.tracers


def install(config: TraceConfig | Callable[[], TraceConfig] | None = None,
            db: str | Callable[[], str] | None = None,
            enabled: Callable[[], bool] = lambda: True) -> None:
    """Connect the Celery signal handlers. Safe to call more than once."""
    from celery import signals

    _installed.update(
        config=config if callable(config) else (lambda c=config or TraceConfig(): c),
        db=db if callable(db) else (lambda d=db or ".flowtrace/traces.sqlite3": d),
        enabled=enabled,
    )
    signals.before_task_publish.connect(_on_publish, weak=False, dispatch_uid="flowtrace_publish")
    signals.task_prerun.connect(_on_prerun, weak=False, dispatch_uid="flowtrace_prerun")
    signals.task_postrun.connect(_on_postrun, weak=False, dispatch_uid="flowtrace_postrun")
    signals.task_failure.connect(_on_failure, weak=False, dispatch_uid="flowtrace_failure")
    signals.task_retry.connect(_on_retry, weak=False, dispatch_uid="flowtrace_retry")


def _on_publish(sender=None, headers=None, body=None, **kw):
    tracer = current()
    if tracer is None or headers is None:
        return
    rec, line = tracer.current_call()
    headers[HEADER] = {"execution": tracer.id, "call": rec["id"], "label": tracer.label}
    tracer.add_event("task.sent", {
        "task": sender,
        "task_id": headers.get("id"),
        "args": tracer.serializer.text(str(headers.get("argsrepr", ""))),
        "kwargs": tracer.serializer.text(str(headers.get("kwargsrepr", ""))),
        "eta": str(headers.get("eta")) if headers.get("eta") else None,
    })


def _parent_of(task) -> dict | None:
    req = getattr(task, "request", None)
    if req is None:
        return None
    parent = getattr(req, HEADER, None)
    if parent is None and isinstance(getattr(req, "headers", None), dict):
        parent = req.headers.get(HEADER)
    return parent if isinstance(parent, dict) else None


def _on_prerun(sender=None, task_id=None, task=None, args=None, kwargs=None, **kw):
    if not _installed or not _installed["enabled"]():
        return
    outer = current()
    if outer is not None:  # eager task inside a recording: it is already being traced
        outer.add_event("task.eager", {"task": getattr(task, "name", str(sender)), "task_id": task_id})
        return
    try:
        tracer = Tracer(_installed["config"](), label=getattr(task, "name", "task"), kind="task")
        fn = getattr(task, "run", None)
        if fn is not None and hasattr(fn, "__qualname__"):
            tracer.view_qualnames.add(fn.__qualname__)
        req = getattr(task, "request", None)
        tracer.meta["task"] = {
            "id": task_id,
            "name": getattr(task, "name", None),
            "args": tracer.serializer.dump(list(args or [])),
            "kwargs": tracer.serializer.dump(dict(kwargs or {})),
            "retries": getattr(req, "retries", 0) if req else 0,
            "queue": (getattr(req, "delivery_info", None) or {}).get("routing_key") if req else None,
            "parent": _parent_of(task),
        }
        _running()[task_id] = tracer
        tracer.start()
    except Exception:
        log.exception("flowtrace: could not start task recording")


def _on_failure(sender=None, task_id=None, exception=None, **kw):
    tracer = _running().get(task_id)
    if tracer is not None and exception is not None:
        tracer.record_exception(exception)


def _on_retry(sender=None, request=None, reason=None, **kw):
    tracer = _running().get(getattr(request, "id", None))
    if tracer is not None:
        tracer.add_event("task.retry", {"reason": tracer.serializer.text(str(reason))})


def _on_postrun(sender=None, task_id=None, task=None, retval=None, state=None, **kw):
    tracer = _running().pop(task_id, None)
    if tracer is None:
        return
    try:
        tracer.stop()
        tracer.meta["task"]["state"] = state
        tracer.meta["task"]["result"] = tracer.serializer.dump(retval)
        get_store(_installed["db"]()).save(tracer.to_dict())
    except Exception:
        log.exception("flowtrace: could not store task recording")
