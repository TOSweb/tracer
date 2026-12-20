"""Settings for the Django adapter. Configure with ``settings.FLOW_EXPLORER``."""

from __future__ import annotations

import os

from django.conf import settings
from django.core.signals import setting_changed
from django.dispatch import receiver

from flowtrack.config import DEFAULT_EXCLUDE, DEFAULT_REDACT, TraceConfig
from flowtrack.storage import TraceStore, get_store

DEFAULTS = {
    "ENABLED": True,
    "REQUIRE_DEBUG": True,  # never record unless settings.DEBUG is True
    "CAPTURE_FUNCTIONS": True,
    "CAPTURE_SQL": True,
    "CAPTURE_SQL_ROWS": True,
    "SQL_MAX_ROWS": 50,
    "CAPTURE_ARGUMENTS": True,
    "CAPTURE_RETURN_VALUES": True,
    "CAPTURE_LOCALS": True,
    "CAPTURE_LINES": True,
    "CAPTURE_MODEL_EVENTS": True,
    "CAPTURE_TASKS": True,  # Celery tasks become their own executions (if Celery is installed)
    "BACKEND": "auto",  # "auto" (sys.monitoring on 3.12+), "monitoring" or "settrace"
    "TRACK_VARIABLE_CHANGES": False,  # True, False or ["app.module.*", ...]
    "INCLUDE": None,  # source roots; default [BASE_DIR]
    "EXCLUDE": list(DEFAULT_EXCLUDE),
    "IGNORE_PATHS": ["/favicon.ico"],
    "STORAGE_PATH": None,  # default BASE_DIR/.flow_explorer/traces.sqlite3
    "MAX_EXECUTIONS": 200,
    "MAX_CALLS": 5000,
    "MAX_DEPTH": 4,
    "MAX_ITEMS": 50,
    "MAX_STRING": 300,
    "MAX_VAR_EVENTS": 500,
    "REDACT": DEFAULT_REDACT,
}

_cache: dict = {}


@receiver(setting_changed)
def _reset(setting, **kwargs):
    if setting in ("FLOW_EXPLORER", "DEBUG", "BASE_DIR"):
        _cache.clear()


def _base_dir() -> str:
    base = getattr(settings, "BASE_DIR", None)
    return str(base) if base else os.getcwd()


def get() -> dict:
    if "settings" not in _cache:
        s = dict(DEFAULTS)
        s.update(getattr(settings, "FLOW_EXPLORER", {}) or {})
        if not s["INCLUDE"]:
            s["INCLUDE"] = [_base_dir()]
        if not s["STORAGE_PATH"]:
            s["STORAGE_PATH"] = os.path.join(_base_dir(), ".flow_explorer", "traces.sqlite3")
        _cache["settings"] = s
    return _cache["settings"]


def enabled() -> bool:
    s = get()
    return bool(s["ENABLED"]) and (settings.DEBUG or not s["REQUIRE_DEBUG"])


def tasks_enabled() -> bool:
    return enabled() and bool(get()["CAPTURE_TASKS"])


def trace_config() -> TraceConfig:
    """Shared config (its per-code-object filter cache is reused across requests)."""
    if "config" not in _cache:
        s = get()
        _cache["config"] = TraceConfig(
            include=[str(p) for p in s["INCLUDE"]],
            exclude=list(s["EXCLUDE"]),
            capture_functions=s["CAPTURE_FUNCTIONS"],
            capture_arguments=s["CAPTURE_ARGUMENTS"],
            capture_return_values=s["CAPTURE_RETURN_VALUES"],
            capture_locals=s["CAPTURE_LOCALS"],
            capture_lines=s["CAPTURE_LINES"],
            track_variable_changes=s["TRACK_VARIABLE_CHANGES"],
            backend=s["BACKEND"],
            max_calls=s["MAX_CALLS"],
            max_depth=s["MAX_DEPTH"],
            max_items=s["MAX_ITEMS"],
            max_string=s["MAX_STRING"],
            max_var_events=s["MAX_VAR_EVENTS"],
            redact=s["REDACT"],
        )
    cfg = _cache["config"]
    try:  # functions switched to step-by-step in the UI (any process may change them)
        cfg.set_watch(store().watched())
    except Exception:  # never break the app over a UI preference
        pass
    return cfg


def store() -> TraceStore:
    s = get()
    return get_store(s["STORAGE_PATH"], s["MAX_EXECUTIONS"])
