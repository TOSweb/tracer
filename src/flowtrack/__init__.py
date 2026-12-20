"""flowtrack: record what executed, what data it handled and how that data
travelled through a Python program. Framework independent; see
``flow_explorer`` for the Django integration.

    import flowtrack

    with flowtrack.trace("nightly payroll"):
        run_payroll()

    @flowtrack.traced
    def main(): ...
"""

from __future__ import annotations

import functools
import os
from contextlib import contextmanager

from .config import TraceConfig
from .storage import TraceStore, get_store
from .tracer import Tracer, current

__all__ = ["TraceConfig", "Tracer", "TraceStore", "current", "get_store", "trace", "traced",
           "DEFAULT_DB"]
__version__ = "0.1.0"

DEFAULT_DB = os.environ.get("FLOWTRACK_DB", os.path.join(".flowtrack", "traces.sqlite3"))


@contextmanager
def trace(label: str = "trace", config: TraceConfig | None = None, db: str | None = DEFAULT_DB,
          **config_kwargs):
    """Record everything executed inside the block and save it to *db*
    (pass ``db=None`` to keep it in memory only)."""
    cfg = config or TraceConfig(**config_kwargs)
    tracer = Tracer(cfg, label=label, kind="script")
    tracer.start()
    try:
        yield tracer
    except BaseException as exc:
        tracer.stop()
        tracer.record_exception(exc)
        raise
    else:
        tracer.stop()
    finally:
        if db:
            get_store(db).save(tracer.to_dict())


def traced(func=None, *, label: str | None = None, **kwargs):
    """Decorator form of :func:`trace`."""
    def deco(f):
        @functools.wraps(f)
        def wrapper(*a, **kw):
            if current() is not None:  # already inside a trace
                return f(*a, **kw)
            with trace(label or f.__qualname__, **kwargs):
                return f(*a, **kw)
        return wrapper
    return deco(func) if func is not None else deco
