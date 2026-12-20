"""Command line:

    python -m flowtrace run script.py [args...]   record a script
    python -m flowtrace serve                      open the explorer
"""

from __future__ import annotations

import argparse
import os
import runpy
import sys

from . import DEFAULT_DB, TraceConfig, trace
from .server import serve


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="flowtrace")
    p.add_argument("--db", default=DEFAULT_DB, help="trace database (default: %(default)s)")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run and record a Python script")
    r.add_argument("--track-vars", action="store_true", help="record variable changes per line")
    r.add_argument("--include", action="append", default=[], help="extra source roots to trace")
    r.add_argument("script")
    r.add_argument("args", nargs=argparse.REMAINDER)

    s = sub.add_parser("serve", help="serve the explorer UI")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)

    ns = p.parse_args(argv)
    if ns.cmd == "serve":
        serve(ns.db, ns.host, ns.port)
        return 0

    script = os.path.abspath(ns.script)
    sys.argv = [script, *ns.args]
    sys.path.insert(0, os.path.dirname(script))
    cfg = TraceConfig(include=[os.path.dirname(script), *ns.include],
                      track_variable_changes=ns.track_vars)
    if os.path.exists(ns.db):  # functions switched to step-by-step in the UI
        from .storage import get_store
        cfg.set_watch(get_store(ns.db).watched())
    with trace(os.path.basename(script), config=cfg, db=ns.db) as t:
        runpy.run_path(script, run_name="__main__")
    print(f"flowtrace: recorded {len(t.calls) - 1} calls -> {ns.db} (id {t.id})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
