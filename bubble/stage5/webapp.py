"""Local-only HTTP bridge for the portable Bubble.v0.1 desktop window.

Used by the packaged exe so the UI can run in a chromeless Edge app window
without any native WebView2/pythonnet dependency.  Binds 127.0.0.1 only.
"""

from __future__ import annotations

import json
import mimetypes
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from bubble.stage5.service import Stage5Service

__all__ = ["start_server"]

ALLOWED = {
    "state", "bootstrap", "run_simulation", "import_stage_text",
    "manual_approve", "set_pool", "account", "logs",
    "promote_stage",
    "set_priority", "set_category", "set_initial_cash",
    "run_research", "research_runs",
    "run_local_backtest",
    "run_local_backtest_multi",
    "shutdown",
    "log_client",
    "delete_stage",
    "research_ide_state", "research_list", "research_read", "research_save", "research_run",
    "set_research_project", "set_research_python",
    "manual_real_get", "manual_real_summary", "manual_real_save", "manual_real_clear",
    "xingbuxing_state", "xingbuxing_start", "xingbuxing_status", "xingbuxing_data", "xingbuxing_curve",
    "chart_data",
}


def _handler(service: Stage5Service, ui_dir: Path):
    class Handler(BaseHTTPRequestHandler):
        server_version = "BubbleV01/0.1"

        def log_message(self, fmt: str, *args: Any) -> None:  # silence stderr
            return

        def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path in ("/", "/index.html"):
                path = "/index.html"
            target = (ui_dir / path.lstrip("/")).resolve()
            if ui_dir.resolve() not in target.parents and target != ui_dir.resolve():
                service._log("http", f"GET {path} -> 403 forbidden")
                self._send(403, b"forbidden", "text/plain")
                return
            if not target.exists() or not target.is_file():
                service._log("http", f"GET {path} -> 404 not found")
                self._send(404, b"not found", "text/plain")
                return
            ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            self._send(200, target.read_bytes(), ctype)
            service._log("http", f"GET {path} -> 200 ({target.stat().st_size} bytes)")

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            if not path.startswith("/api/"):
                service._log("http", f"POST {path} -> 404 not api")
                self._send(404, b"not found", "text/plain")
                return
            # local-only bridge: reject cross-origin / non-JSON simple posts.
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                service._log("http", f"POST {path} -> 415 bad content-type")
                self._send(415, b'{"error":"Content-Type must be application/json"}', "application/json")
                return
            host = (self.headers.get("Host") or "").lower()
            port = self.server.server_address[1]
            if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                service._log("http", f"POST {path} -> 403 bad host {host!r}")
                self._send(403, b'{"error":"bad host"}', "application/json")
                return
            origin = self.headers.get("Origin")
            if origin and origin.lower() not in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
                service._log("http", f"POST {path} -> 403 bad origin {origin!r}")
                self._send(403, b'{"error":"bad origin"}', "application/json")
                return
            name = path[len("/api/"):]
            if name not in ALLOWED:
                service._log("http", f"POST {path} -> 404 unknown api")
                self._send(404, json.dumps({"error": "unknown api"}).encode(), "application/json")
                return
            try:
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length) if length else b"[]"
                args = json.loads(raw.decode("utf-8")) if raw else []
                if not isinstance(args, list):
                    args = [args]
                result = getattr(service, name)(*args)
                self._send(200, json.dumps(result, ensure_ascii=False, default=str).encode("utf-8"))
                service._log("http", f"POST /api/{name} -> 200")
            except Exception as exc:  # noqa: BLE001
                service._log("api-error", f"POST /api/{name} failed: {type(exc).__name__}: {exc}\n{traceback.format_exc()}")
                self._send(500, json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False).encode("utf-8"))

    return Handler


def start_server(service: Stage5Service, ui_dir: Path, host: str = "127.0.0.1", port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer((host, port), _handler(service, ui_dir))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://{host}:{server.server_address[1]}/"
