"""Tiny local HTTP server: JSON API + one static page. Bound to 127.0.0.1 only."""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .core import Index

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "index.html")
MAX_BODY = 64 * 1024


def make_server(index: Index, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        # Defence against DNS-rebinding and cross-site requests to a localhost server.
        def _host_ok(self) -> bool:
            p = self.server.server_address[1]
            return self.headers.get("Host", "") in (f"127.0.0.1:{p}", f"localhost:{p}")

        def _origin_ok(self) -> bool:
            origin = self.headers.get("Origin")
            p = self.server.server_address[1]
            return origin is None or origin in (f"http://127.0.0.1:{p}", f"http://localhost:{p}")

        def _send(self, code, body, ctype="application/json"):
            data = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text") else ""))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj))

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, "bad host", "text/plain")
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if u.path == "/":
                with open(STATIC, "rb") as f:
                    return self._send(200, f.read(), "text/html")
            if u.path == "/api/sources":
                index.refresh()
                return self._json(index.source_info)
            if u.path == "/api/sessions":
                if qs.get("refresh"):
                    index.refresh(force=True)
                return self._json({"sessions": index.search(qs.get("q", [""])[0]),
                                   "total": len(index.sessions), "sources": index.source_info,
                                   "tags": index.tags.counts()})
            if u.path == "/api/session":
                key = qs.get("key", [""])[0]
                msgs = index.conversation(key)
                if msgs is None:
                    return self._json({"error": "not found"}, 404)
                return self._json({"session": index.view(index.sessions[key]), "messages": msgs})
            self._send(404, "not found", "text/plain")

        def do_POST(self):
            if not (self._host_ok() and self._origin_ok()):
                return self._send(403, "forbidden", "text/plain")
            if urlparse(self.path).path != "/api/tags":
                return self._send(404, "not found", "text/plain")
            if "application/json" not in self.headers.get("Content-Type", ""):
                return self._send(415, "json only", "text/plain")
            try:
                n = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(min(n, MAX_BODY)) or b"{}")
                key = str(body["key"])
            except (ValueError, KeyError, TypeError):
                return self._json({"error": "bad request"}, 400)
            if key not in index.sessions:
                return self._json({"error": "unknown session"}, 404)
            lists = {k: [str(x) for x in body.get(k, [])][:20] for k in ("add", "remove", "dismiss", "restore")}
            index.tags.update(key, **lists)
            return self._json(index.view(index.sessions[key]))

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
