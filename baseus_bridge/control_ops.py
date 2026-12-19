"""Hub control socket: PTZ, talkback and talk audio over the live P2P session."""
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
