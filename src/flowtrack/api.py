"""Framework-agnostic Trace Data API used by both the Django views and the
standalone server."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping

from .source import highlight
from .storage import TraceStore

UI_DIR = Path(__file__).parent / "ui"
_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
          ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}


def ui_asset(name: str) -> tuple[bytes, str] | None:
    if "/" in name or "\\" in name or name.startswith("."):
        return None
    path = UI_DIR / name
    if not path.is_file():
        return None
    return path.read_bytes(), _TYPES.get(path.suffix, "application/octet-stream")


def list_executions(store: TraceStore, params: Mapping[str, str]) -> dict:
    try:
        limit = max(1, min(int(params.get("limit", 100)), 500))
    except ValueError:
        limit = 100
    items = store.list(
        q=params.get("q", "").strip(),
        errors_only=params.get("errors") in ("1", "true"),
        kind=params.get("kind", ""),
        limit=limit,
        ref=params.get("ref", ""),
        parent=params.get("parent", ""),
    )
    return {"executions": items}


def execution_detail(store: TraceStore, exec_id: str) -> dict | None:
    data = store.get(exec_id)
    if data is None:
        return None
    for src in data.get("sources", {}).values():
        src["html"] = list(highlight(src["code"]))
    data["watched"] = store.watched()
    return data


def set_watch(store: TraceStore, body: bytes) -> dict | None:
    """POST api/watch {"name": "module.qualname", "on": true}: record that
    function step by step (variable history) from its next run on."""
    try:
        data = json.loads(body or b"{}")
        name, on = data["name"], bool(data["on"])
    except (ValueError, KeyError, TypeError):
        return None
    if type(name) is not str or not name or len(name) > 300:
        return None
    return {"watched": store.set_watched(name, on)}
