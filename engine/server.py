from __future__ import annotations

import argparse
import json
import mimetypes
import os
import secrets
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import api        # noqa: E402
from api import ApiError, ROUTES  # noqa: E402,F401
import backup     # noqa: E402
import engines    # noqa: E402
import patterns   # noqa: E402
import play       # noqa: E402
import repertoire  # noqa: E402
import store      # noqa: E402
import study      # noqa: E402
import system     # noqa: E402
import routes.library, routes.review, routes.openings, routes.insights, routes.training, routes.coach  # noqa: E402,F401


def web_dir() -> str:
    frozen = getattr(sys, "_MEIPASS", None)
    for c in (os.environ.get("CHESS_REVIEW_WEB"),
              frozen and os.path.join(frozen, "web"),
              os.path.join(HERE, "..", "web"),
              os.path.join(HERE, "web")):
        if c and os.path.isfile(os.path.join(c, "index.html")):
            return os.path.abspath(c)
    raise SystemExit("web/ folder not found")


MAX_BODY = 50_000_000


class Handler(BaseHTTPRequestHandler):
    token = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, status: int, data: bytes, ctype: str, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status: int, obj):
        self._send(status, json.dumps(obj).encode(), "application/json")

    def _refuse(self, status: int, error: str):
        self._send(status, json.dumps({"error": error}).encode(), "application/json", {"Connection": "close"})

    def _handle(self, method: str):
        port = self.server.server_address[1]
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return self._refuse(403, "bad host")
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/"):
            if not secrets.compare_digest(self.headers.get("X-Token", "").encode(), self.token.encode()):
                return self._json(403, {"error": "bad token"})
            body = None
            length = (self.headers.get("Content-Length") or "0").strip()
            if not (length.isascii() and length.isdigit() and len(length) <= 18):
                return self._refuse(400, "bad Content-Length")
            n = int(length)
            if n > MAX_BODY:
                return self._refuse(413, "request too large")
            if n:
                try:
                    body = json.loads(self.rfile.read(n).decode("utf-8"))
                except ValueError:
                    return self._json(400, {"error": "bad JSON"})
            q = urllib.parse.parse_qs(parsed.query)
            for m, rx, fn in ROUTES:
                if m != method:
                    continue
                mt = rx.match(path)
                if mt:
                    try:
                        kw = {k: urllib.parse.unquote(v) for k, v in mt.groupdict().items()}
                        return self._json(200, fn(body, q, **kw))
                    except ApiError as e:
                        return self._json(e.status, {"error": str(e)})
                    except (BrokenPipeError, ConnectionResetError):
                        return
                    except Exception as e:
                        traceback.print_exc()
                        return self._json(500, {"error": f"{e.__class__.__name__}: {e}"})
            return self._json(404, {"error": "no such endpoint"})
        if method != "GET":
            return self._json(405, {"error": "method not allowed"})
        return self._static(path)

    def _static(self, path: str):
        root = web_dir()
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        full = os.path.abspath(os.path.join(root, rel))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return self._send(404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            self._send(200, f.read(), ctype)

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_DELETE(self):
        self._handle("DELETE")


def _watch_parent():
    try:
        while sys.stdin.read(1024):
            pass
    except Exception:
        pass
    _quiet(play.close_all)
    os._exit(0)


def _quiet(fn):
    try:
        fn()
    except Exception:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--token", default="")
    ap.add_argument("--parent-pipe", action="store_true", help="exit when stdin closes")
    a = ap.parse_args()
    for d in system.engine_dirs():
        if d not in os.environ.get("PATH", ""):
            os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + d
    backup.apply_pending()
    store.refresh_grading()
    store.compress_old_reviews()
    with store.db() as con:
        need_lines = (con.execute("SELECT COUNT(*) FROM rep_lines").fetchone()[0] == 0
                      and con.execute("SELECT COUNT(*) FROM repertoire").fetchone()[0] > 0)
    if need_lines:
        study.sync_all()
    repertoire.INDEXER.start()
    backup.auto_in_background()
    threading.Thread(target=lambda: _quiet(patterns.build), daemon=True, name="patterns").start()
    api.ANALYSER = engines.Analyser()
    Handler.token = a.token or secrets.token_urlsafe(24)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    srv.daemon_threads = True
    port = srv.server_address[1]
    try:
        info = os.path.join(store.data_dir(), "server.json")
        with open(info, "w", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
            os.chmod(info, 0o600)
            json.dump({"port": port, "token": Handler.token, "pid": os.getpid(), "started": time.time()}, f)
    except OSError:
        pass
    print(f"LISTENING {port} {Handler.token}", flush=True)
    if a.parent_pipe:
        threading.Thread(target=_watch_parent, daemon=True).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
