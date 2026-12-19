"""Add a token-protected control API and per-hub control sockets.

PTZ, calibration, aim and push-to-talk must travel through the one live P2P
session a hub already owns (the camera allows one viewer).  This adds:

- a send lock on UdpSession so the stream thread and control thread can share it
- an active-session registry in cloud_p2p.stream()
- a Unix socket in each hub (baseus_bridge/control_ops.py)
- a token-protected HTTP API in the orchestrator (baseus_bridge/control_http.py)

Only controls are added; the video path is unchanged.
"""
import pathlib

MARK = "# control-api"

# --- ppcs.py: lock UdpSession transmissions ---------------------------------
p = pathlib.Path("baseus_bridge/ppcs.py")
s = p.read_text()
if MARK not in s:
    old = """        self.peer_types: list[int] = []

    def _write(self, wire: bytes) -> None:
"""
    new = """        self.peer_types: list[int] = []
        # control-api: serialize writes from the stream and control threads.
        self._tx_lock = threading.RLock()

    def _write(self, wire: bytes) -> None:
"""
    if old not in s:
        raise SystemExit("control-api: ppcs init anchor not found")
    s = s.replace(old, new, 1)

    old = """    def _write(self, wire: bytes) -> None:
        if self._closed:
            raise PpcsError("PPCS session is closed")
        try:
            self._socket.sendto(protect(wire, self._key), self._peer)
        except OSError as exc:
            raise PpcsError("PPCS UDP send failed") from exc

    def send(self, channel: int, data: bytes) -> None:
        for wire in self._send[channel].queue(data, self._clock()):
            self._write(wire)

    def send_unreliable(self, channel: int, data: bytes) -> None:
        \"\"\"Send without tracking it; a keep-alive must not close the session.\"\"\"
        window = self._send[channel]
        for start in range(0, len(data), 1024):
            seq = window.next_sequence
            window.next_sequence = (seq + 1) & 65535
            self._write(data_frame(channel, seq, data[start:start + 1024]))
"""
    new = """    def _write(self, wire: bytes) -> None:
        # control-api: one lock around the shared UDP socket and send windows.
        with self._tx_lock:
            if self._closed:
                raise PpcsError("PPCS session is closed")
            try:
                self._socket.sendto(protect(wire, self._key), self._peer)
            except OSError as exc:
                raise PpcsError("PPCS UDP send failed") from exc

    def send(self, channel: int, data: bytes) -> None:
        with self._tx_lock:
            for wire in self._send[channel].queue(data, self._clock()):
                self._write(wire)

    def send_unreliable(self, channel: int, data: bytes) -> None:
        \"\"\"Send without tracking it; a keep-alive must not close the session.\"\"\"
        with self._tx_lock:
            window = self._send[channel]
            for start in range(0, len(data), 1024):
                seq = window.next_sequence
                window.next_sequence = (seq + 1) & 65535
                self._write(data_frame(channel, seq, data[start:start + 1024]))
"""
    if old not in s:
        raise SystemExit("control-api: ppcs send anchor not found")
    s = s.replace(old, new, 1)

    old = """    def retry_unacked(self, channel: int = 0) -> int:
        wires = self._send[channel].retry_unacked(self._clock())
        for wire in wires:
            self._write(wire)
        return len(wires)
"""
    new = """    def retry_unacked(self, channel: int = 0) -> int:
        with self._tx_lock:
            wires = self._send[channel].retry_unacked(self._clock())
            for wire in wires:
                self._write(wire)
        return len(wires)
"""
    if old not in s:
        raise SystemExit("control-api: ppcs retry anchor not found")
    s = s.replace(old, new, 1)

    old = """        if msg_type == MSG_DRW_ACK:
            channel, seqs = parse_ack(payload)
            self._send[channel].acknowledge(seqs)
"""
    new = """        if msg_type == MSG_DRW_ACK:
            channel, seqs = parse_ack(payload)
            with self._tx_lock:
                self._send[channel].acknowledge(seqs)
"""
    if old not in s:
        raise SystemExit("control-api: ppcs ack anchor not found")
    s = s.replace(old, new, 1)

    old = """        while self._clock() < deadline:
            now = self._clock()
            for window in self._send:
                for wire in window.retransmit(now, interval=self._ack_interval,
                                              max_attempts=self._ack_max_attempts):
                    self._write(wire)
"""
    new = """        while self._clock() < deadline:
            now = self._clock()
            with self._tx_lock:
                for window in self._send:
                    for wire in window.retransmit(now, interval=self._ack_interval,
                                                  max_attempts=self._ack_max_attempts):
                        self._write(wire)
"""
    if old not in s:
        raise SystemExit("control-api: ppcs recv anchor not found")
    s = s.replace(old, new, 1)
    # marker comment is already present on the lock line.
    p.write_text(s)
    print("control-api: ppcs.py patched")
else:
    print("control-api: ppcs.py already applied")

# --- cloud_p2p.py: active session registry ----------------------------------
p = pathlib.Path("baseus_bridge/cloud_p2p.py")
s = p.read_text()
if MARK not in s:
    old = """def log(*a):
    print(*a, file=sys.stderr, flush=True)


def can_use(cam: dict) -> bool:
"""
    new = """def log(*a):
    print(*a, file=sys.stderr, flush=True)


# control-api: the logged-in session a hub control socket sends through.
_ACTIVE_LOCK = threading.Lock()
_ACTIVE: dict = {"session": None, "cam": None}


def set_active_session(session, cam: dict) -> None:
    with _ACTIVE_LOCK:
        _ACTIVE["session"] = session
        _ACTIVE["cam"] = cam


def clear_active_session(session=None) -> None:
    with _ACTIVE_LOCK:
        if session is None or _ACTIVE["session"] is session:
            _ACTIVE["session"] = None
            _ACTIVE["cam"] = None


def get_active_session():
    with _ACTIVE_LOCK:
        session, cam = _ACTIVE["session"], _ACTIVE["cam"]
    if session is None or cam is None:
        return None
    return session, cam


def can_use(cam: dict) -> bool:
"""
    if old not in s:
        raise SystemExit("control-api: cloud_p2p registry anchor not found")
    s = s.replace(old, new, 1)

    old = """    if not xm_login(session, cam, clock=clock):
        return "login_failed"
    open_video(session, cam)
"""
    new = """    if not xm_login(session, cam, clock=clock):
        return "login_failed"
    # control-api: expose this logged-in session to the hub control socket.
    set_active_session(session, cam)
    open_video(session, cam)
"""
    if old not in s:
        raise SystemExit("control-api: cloud_p2p stream anchor not found")
    s = s.replace(old, new, 1)

    old = """    finally:
        close_video(session, cam)


def run(cam: dict, sink=None, *, should_stop=None) -> str:
"""
    new = """    finally:
        # control-api: stop PTZ/talk commands as soon as this session ends.
        clear_active_session(session)
        close_video(session, cam)


def run(cam: dict, sink=None, *, should_stop=None) -> str:
"""
    if old not in s:
        raise SystemExit("control-api: cloud_p2p finally anchor not found")
    s = s.replace(old, new, 1)
    p.write_text(s)
    print("control-api: cloud_p2p.py patched")
else:
    print("control-api: cloud_p2p.py already applied")

# --- bridge.py: start/stop the hub control socket in run_hub ----------------
p = pathlib.Path("baseus_bridge/bridge.py")
s = p.read_text()
if MARK not in s:
    old = """    S.write_hub_pid(slug)
    demux = LensDemux(log=log)
"""
    new = """    S.write_hub_pid(slug)
    # control-api: Unix socket for PTZ/talk through this hub's P2P session.
    from .control_ops import start_hub_control
    hub_control = start_hub_control(slug, log=log)
    demux = LensDemux(log=log)
"""
    if old not in s:
        raise SystemExit("control-api: bridge hub anchor not found")
    s = s.replace(old, new, 1)

    old = """    finally:
        for pump in pumps.values():
            pump.close()
        S.clear_stream_state(slug)
"""
    new = """    finally:
        hub_control.close()
        for pump in pumps.values():
            pump.close()
        S.clear_stream_state(slug)
"""
    if old not in s:
        raise SystemExit("control-api: bridge cleanup anchor not found")
    s = s.replace(old, new, 1)
    p.write_text(s)
    print("control-api: bridge.py patched")
else:
    print("control-api: bridge.py already applied")

# --- orchestrator.py: start HTTP control server -----------------------------
p = pathlib.Path("baseus_bridge/orchestrator.py")
s = p.read_text()
if MARK not in s:
    old = """    if still_port > 0:
        # Must not exec MediaMTX: that would kill this process and the still thread.
        from .still_http import start_still_server
        start_still_server(still_bind, still_port, log=log)
"""
    new = """    if still_port > 0:
        # Must not exec MediaMTX: that would kill this process and the still thread.
        from .still_http import start_still_server
        start_still_server(still_bind, still_port, log=log)
    # control-api: token-protected HTTP endpoint for PTZ, talk and callbacks.
    control_port = int(os.environ.get("BASEUS_CONTROL_PORT", "8099") or 0)
    control_bind = os.environ.get("BASEUS_CONTROL_BIND", "0.0.0.0")
    control_token = os.environ.get("BASEUS_CONTROL_TOKEN", "").strip()
    if control_port > 0 and control_token:
        from .control_http import start_control_server
        start_control_server(control_bind, control_port, control_token, log=log)
    elif control_port > 0:
        log("[control] disabled: BASEUS_CONTROL_TOKEN is not set")
"""
    if old not in s:
        raise SystemExit("control-api: orchestrator anchor not found")
    s = s.replace(old, new, 1)
    p.write_text(s)
    print("control-api: orchestrator.py patched")
else:
    print("control-api: orchestrator.py already applied")

# --- new module: hub control socket -----------------------------------------
pathlib.Path("baseus_bridge/control_ops.py").write_text(r'''"""Hub control socket: PTZ, talkback and talk audio over the live P2P session."""
from __future__ import annotations

import base64
import json
import os
import queue
import socket
import struct
import threading
import time
from pathlib import Path

from . import cloud_p2p
from . import protocol as P

PTZ_CONTROL = 387          # APPToDevS.XMP2P_CMD_PTZ_CONTROL
TALK_START = 10
TALK_STOP = 11
AUDIO_CHANNEL = 2
AUDIO_CODEC_G711A = 16     # XMStreamComCtrl.sendTalkBackAudioData (frameType != 3)
AUDIO_FRAME_BYTES = 320    # 20 ms at 16 kHz G.711 A-law
MAX_AUDIO_CHUNK = 32000


def _runtime_dir() -> Path:
    path = Path(os.environ.get("BASEUS_RUNTIME_DIR", "/run/baseus"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def control_socket_path(slug: str) -> Path:
    value = str(slug or "").strip()
    if not value or "/" in value or "\\" in value or ".." in value:
        raise ValueError("invalid slug")
    return _runtime_dir() / f"{value}.control.sock"


def _send_command(session, cam: dict, cmd: int, body: dict) -> None:
    key = P.aes_key(cam["p2p_password"])
    payload = json.dumps(body, separators=(",", ":")).encode()
    session.send(0, P.build_command(cmd, payload, key=key, model=0xE0))


def _sn(cam: dict) -> str:
    return str(cam.get("camera_sn") or cam.get("device_sn") or "")


def send_ptz(session, cam: dict, req: dict) -> None:
    action = str(req.get("action") or "")
    try:
        lens = int(req.get("channel", 0))
    except (TypeError, ValueError):
        raise ValueError("invalid lens channel")
    if lens not in (0, 1):
        raise ValueError("invalid lens channel")
    body = {"channel": lens, "camera_sn": _sn(cam), "version": "1.0"}
    if action == "stop":
        body["cmdId"] = 10001
    elif action == "calibrate":
        body["cmdId"] = 10005
    elif action == "direction":
        try:
            direction = int(req.get("direction", req.get("type", 0)))
        except (TypeError, ValueError):
            raise ValueError("invalid direction")
        if direction not in (1, 3, 5, 7):  # right, down, left, up (app values)
            raise ValueError("invalid direction")
        body["cmdId"] = 10000
        body["type"] = direction
    elif action == "aim":
        try:
            x, y = int(req.get("x", -1)), int(req.get("y", -1))
        except (TypeError, ValueError):
            raise ValueError("invalid aim coordinates")
        if x < 0 or y < 0:
            raise ValueError("invalid aim coordinates")
        body["cmdId"] = 10008
        body["x"] = x
        body["y"] = y
        body["coordinateSpace"] = 1
    else:
        raise ValueError("unknown PTZ action")
    _send_command(session, cam, PTZ_CONTROL, body)


def send_talk_start(session, cam: dict) -> None:
    body = {"channel": int(cam.get("channel", 0) or 0), "camera_sn": _sn(cam)}
    _send_command(session, cam, TALK_START, body)


def send_talk_stop(session, cam: dict) -> None:
    body = {"channel": int(cam.get("channel", 0) or 0), "camera_sn": _sn(cam)}
    _send_command(session, cam, TALK_STOP, body)


def audio_packet(seq: int, payload: bytes, timestamp_ms: int | None = None) -> bytes:
    """24-byte XM AV header + G.711 A-law audio (matches q.sendTalkbackAudioData)."""
    if timestamp_ms is None:
        timestamp_ms = int(time.time() * 1000)
    header = struct.pack(
        ">IBBHHHHHQ",
        0x55AA55AA,              # magic
        0x10,                    # flags
        AUDIO_CODEC_G711A,       # codec
        seq & 0xFFFF,            # sequence
        1, 1,                    # stream flags
        len(payload) & 0xFFFF,   # payload length
        0,                       # command
        timestamp_ms & 0xFFFFFFFFFFFFFFFF,
    )
    return header + payload


class HubControlServer:
    """One Unix socket per hub, bound to the active P2P session in this process."""

    def __init__(self, slug: str, *, log=None):
        self.slug = slug
        self.log = log
        self.path = control_socket_path(slug)
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._audio_q: queue.Queue[bytes | None] = queue.Queue(maxsize=50)
        self._talk_lock = threading.Lock()
        self._talk_active = False
        self._thread = threading.Thread(target=self._serve, name="hub-control", daemon=True)
        self._audio_thread = threading.Thread(target=self._audio_loop, name="talk-audio", daemon=True)
        self._seq = 0

    def start(self) -> None:
        try:
            self.path.unlink()
        except OSError:
            pass
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(self.path))
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        sock.listen(16)
        sock.settimeout(0.5)
        self._sock = sock
        self._audio_thread.start()
        self._thread.start()
        if self.log:
            self.log(f"[control] hub socket ready slug={self.slug}")

    def close(self) -> None:
        self._stop.set()
        self._talk_active = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        try:
            self._audio_q.put_nowait(None)
        except queue.Full:
            pass
        self._thread.join(timeout=1.0)
        self._audio_thread.join(timeout=0.5)
        try:
            self.path.unlink()
        except OSError:
            pass
        if self.log:
            self.log(f"[control] hub socket closed slug={self.slug}")

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _handle_conn(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(3.0)
            buf = bytearray()
            while b"\n" not in buf and len(buf) < 200000:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf.extend(chunk)
            line = bytes(buf).split(b"\n", 1)[0]
            try:
                req = json.loads(line.decode("utf-8"))
                if not isinstance(req, dict):
                    raise ValueError("request must be an object")
                resp = self._dispatch(req)
            except (ValueError, UnicodeError):
                resp = {"ok": False, "error": "bad_request"}
            conn.sendall((json.dumps(resp, separators=(",", ":")) + "\n").encode("utf-8"))
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _dispatch(self, req: dict) -> dict:
        op = str(req.get("op") or "")
        if op == "ping":
            active = cloud_p2p.get_active_session() is not None
            return {"ok": True, "session": active}
        active = cloud_p2p.get_active_session()
        if active is None:
            return {"ok": False, "error": "no_session",
                    "message": "The camera live session is not connected yet."}
        session, cam = active
        try:
            if op == "ptz":
                send_ptz(session, cam, req)
                return {"ok": True}
            if op == "talk_start":
                with self._talk_lock:
                    while True:
                        try:
                            self._audio_q.get_nowait()
                        except queue.Empty:
                            break
                    send_talk_start(session, cam)
                    self._talk_active = True
                return {"ok": True}
            if op == "talk_stop":
                with self._talk_lock:
                    self._talk_active = False
                    while True:
                        try:
                            self._audio_q.get_nowait()
                        except queue.Empty:
                            break
                    send_talk_stop(session, cam)
                return {"ok": True}
            if op == "talk_audio":
                if not self._talk_active:
                    return {"ok": False, "error": "not_talking"}
                data = base64.b64decode(str(req.get("data") or ""), validate=True)
                if not data or len(data) > MAX_AUDIO_CHUNK:
                    return {"ok": False, "error": "bad_audio"}
                try:
                    self._audio_q.put_nowait(data)
                except queue.Full:
                    try:
                        self._audio_q.get_nowait()
                    except queue.Empty:
                        pass
                    try:
                        self._audio_q.put_nowait(data)
                    except queue.Full:
                        pass
                return {"ok": True}
            return {"ok": False, "error": "unknown_op"}
        except ValueError as exc:
            return {"ok": False, "error": "bad_request", "message": str(exc)}
        except Exception as exc:  # noqa: BLE001 - keep socket alive
            if self.log:
                self.log(f"[control] {op} failed slug={self.slug} ({type(exc).__name__})")
            return {"ok": False, "error": "send_failed"}

    def _audio_loop(self) -> None:
        while not self._stop.is_set():
            try:
                chunk = self._audio_q.get(timeout=0.2)
            except queue.Empty:
                continue
            if not chunk:
                continue
            view = memoryview(chunk)
            for off in range(0, len(view), AUDIO_FRAME_BYTES):
                if self._stop.is_set() or not self._talk_active:
                    break
                active = cloud_p2p.get_active_session()
                if active is None:
                    break
                session, _cam = active
                part = bytes(view[off:off + AUDIO_FRAME_BYTES])
                self._seq = (self._seq + 1) & 0xFFFF
                try:
                    session.send_unreliable(AUDIO_CHANNEL, audio_packet(self._seq, part))
                except Exception as exc:  # noqa: BLE001 - video must keep running
                    if self.log:
                        self.log(f"[control] talk audio send failed ({type(exc).__name__})")
                    break
                time.sleep(0.02)


def start_hub_control(slug: str, *, log=None) -> HubControlServer:
    server = HubControlServer(slug, log=log)
    server.start()
    return server
''')

# --- new module: orchestrator HTTP control API ------------------------------
pathlib.Path("baseus_bridge/control_http.py").write_text(r'''"""Token-protected HTTP control API in the bridge orchestrator.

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
''')

print("control-api: applied")
