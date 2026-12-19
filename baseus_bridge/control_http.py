"""Token-protected HTTP control API in the bridge orchestrator.

POST /control/<slug>/ptz         JSON -> hub control socket
POST /control/<slug>/talk/start
POST /control/<slug>/talk/stop
POST /control/<slug>/talk/audio  raw G.711 A-law bytes
GET  /health
GET  /control/status
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
MAX_JSON = 16384
MAX_AUDIO = 32000
_log = print


class ControlError(RuntimeError):
    def __init__(self, status: int, code: str, message: str = ""):
        super().__init__(message or code)
        self.status = status
        self.code = code
        self.message = message


def _socket_for(slug: str) -> Path:
    runtime = Path(os.environ.get("BASEUS_RUNTIME_DIR", "/run/baseus"))
    return runtime / f"{slug}.control.sock"


def hub_request(slug: str, payload: dict, *, timeout: float = 3.0) -> dict:
    if not SLUG_RE.match(slug or ""):
        raise ControlError(400, "bad_slug", "Invalid camera name")
    path = _socket_for(slug)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        try:
            sock.connect(str(path))
        except OSError as exc:
            raise ControlError(409, "stream_inactive",
                               "The camera live view is not open yet.") from exc
        line = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        sock.sendall(line)
        buf = bytearray()
        while b"\n" not in buf and len(buf) < 200000:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buf.extend(chunk)
        raw = bytes(buf).split(b"\n", 1)[0]
        try:
            result = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError) as exc:
            raise ControlError(502, "hub_error", "The camera control socket failed.") from exc
        if not isinstance(result, dict):
            raise ControlError(502, "hub_error", "The camera control socket failed.")
        if not result.get("ok"):
            err = result.get("error")
            if err == "no_session":
                raise ControlError(409, "stream_connecting",
                                   "The camera stream is still connecting. Wait for the picture and try again.")
            if err == "not_talking":
                raise ControlError(409, "not_talking", "Push-to-talk is not active.")
            if err == "bad_request":
                raise ControlError(400, "bad_request", str(result.get("message") or "Invalid command"))
            raise ControlError(502, "send_failed", "The camera did not accept the command.")
        return result
    finally:
        try:
            sock.close()
        except OSError:
            pass


class ControlHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "BaseusControl/1"

    def log_message(self, fmt, *args):
        return

    def _send_json(self, status: int, obj: dict) -> None:
        body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, exc: ControlError) -> None:
        obj = {"error": exc.code}
        if exc.message:
            obj["message"] = exc.message
        self._send_json(exc.status, obj)

    def _authorized(self) -> bool:
        token = getattr(self.server, "control_token", "")
        header = self.headers.get("Authorization", "")
        supplied = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if not supplied:
            supplied = self.headers.get("X-Baseus-Token", "").strip()
        return bool(token and supplied) and secrets.compare_digest(supplied, token)

    def _read_body(self, limit: int) -> bytes:
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError as exc:
            raise ControlError(400, "bad_request", "Invalid content length") from exc
        if length < 0 or length > limit:
            raise ControlError(413, "too_large", "Request is too large")
        return self.rfile.read(length) if length else b""

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/health":
            self._send_json(200, {"ok": True})
            return
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return
        if path == "/control/status":
            runtime = Path(os.environ.get("BASEUS_RUNTIME_DIR", "/run/baseus"))
            hubs = []
            try:
                for item in runtime.glob("*.control.sock"):
                    hubs.append(item.name[:-len(".control.sock")])
            except OSError:
                pass
            self._send_json(200, {"ok": True, "hubs": sorted(hubs)})
            return
        self._send_json(404, {"error": "not_found"})

    def do_POST(self):
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return
        path = urlparse(self.path).path
        parts = path.strip("/").split("/")
        if len(parts) < 3 or parts[0] != "control":
            self._send_json(404, {"error": "not_found"})
            return
        slug = parts[1]
        op = "/".join(parts[2:])
        try:
            if op == "ptz":
                raw = self._read_body(MAX_JSON)
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else {}
                except (ValueError, UnicodeError) as exc:
                    raise ControlError(400, "bad_request", "Body must be JSON") from exc
                if not isinstance(body, dict):
                    raise ControlError(400, "bad_request", "Body must be an object")
                payload = {"op": "ptz", "action": body.get("action"),
                           "channel": body.get("channel", 0)}
                for key in ("type", "direction", "x", "y"):
                    if key in body:
                        payload[key] = body[key]
                hub_request(slug, payload)
            elif op == "talk/start":
                self._read_body(0)
                hub_request(slug, {"op": "talk_start"})
            elif op == "talk/stop":
                self._read_body(0)
                hub_request(slug, {"op": "talk_stop"})
            elif op == "talk/audio":
                raw = self._read_body(MAX_AUDIO)
                if not raw:
                    raise ControlError(400, "bad_request", "No audio data")
                hub_request(slug, {"op": "talk_audio",
                                   "data": base64.b64encode(raw).decode("ascii")})
            else:
                raise ControlError(404, "not_found")
            self._send_json(200, {"ok": True})
        except ControlError as exc:
            self._error(exc)
        except Exception as exc:  # noqa: BLE001 - never leak details
            if _log:
                _log(f"[control] request failed ({type(exc).__name__})")
            self._send_json(502, {"error": "hub_error",
                                  "message": "The camera control request failed."})


class ControlHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def start_control_server(host: str, port: int, token: str, *, log=None):
    global _log
    if log is not None:
        _log = log
    server = ControlHTTPServer((host, int(port)), ControlHandler)
    server.control_token = token
    thread = threading.Thread(target=server.serve_forever, name="control-http", daemon=True)
    thread.start()
    if log:
        log(f"[control] listening on {host}:{int(port)} (token required)")
    return server
