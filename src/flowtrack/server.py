"""Standalone explorer server (stdlib only), for traces recorded outside Django.

    python -m flowtrack serve --db .flowtrack/traces.sqlite3
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

from . import api
from .storage import get_store


def make_handler(db_path: str):
    store = get_store(db_path)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # quieter
            pass

        def _send(self, body: bytes, ctype: str, status: int = 200):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, status=200):
            self._send(json.dumps(obj, default=str).encode(), "application/json", status)

        def do_GET(self):
            url = urlsplit(self.path)
            parts = [p for p in url.path.split("/") if p]
            params = dict(parse_qsl(url.query))
            if not parts:
                asset = api.ui_asset("index.html")
                return self._send(*asset)
            if parts[0] == "static" and len(parts) == 2:
                asset = api.ui_asset(parts[1])
                return self._send(*asset) if asset else self._json({"error": "not found"}, 404)
            if parts[:2] == ["api", "executions"]:
                if len(parts) == 2:
                    return self._json(api.list_executions(store, params))
                data = api.execution_detail(store, parts[2])
                return self._json(data) if data else self._json({"error": "not found"}, 404)
            self._json({"error": "not found"}, 404)

        def do_POST(self):
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self._json({"error": "send application/json"}, 415)
            path = urlsplit(self.path).path.rstrip("/")
            if path == "/api/clear":
                store.clear()
                return self._json({"ok": True})
            if path == "/api/watch":
                n = min(int(self.headers.get("Content-Length") or 0), 10_000)
                out = api.set_watch(store, self.rfile.read(n))
                return self._json(out) if out else self._json({"error": "expected {name, on}"}, 400)
            self._json({"error": "not found"}, 404)

    return Handler


def serve(db_path: str, host: str = "127.0.0.1", port: int = 8765) -> None:
    httpd = ThreadingHTTPServer((host, port), make_handler(db_path))
    print(f"Flow Explorer: http://{host}:{port}/  (traces: {db_path})")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
