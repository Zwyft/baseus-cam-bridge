"""Live stream over a cloud-brokered PPCS session (no LAN search).

Sequence (matches the official app for battery cameras):

  1. start the P2P server request loop (``ppcs.PpcsDiscovery``)
  2. MQTT ``WatchDevice`` wake, if the camera record has wake inputs
  3. wait for the hole-punched peer
  4. XM login (cmd 1) -> open video (cmd 2) -> heartbeat every few seconds
  5. reassemble/decrypt the video channel and hand each ``VideoFrame`` to
     ``sink`` (the dual-lens hub demuxes left/right from it)

Runs in a plain thread (the PPCS session is blocking). All logs are redacted.
"""
from __future__ import annotations

import json
import os
import secrets
import sys
import threading
import time
from pathlib import Path

from . import protocol as P
from .ppcs import PpcsDiscovery, PpcsError, ReceiveTimeout

RUNTIME_DIR = Path(os.environ.get("BASEUS_RUNTIME_DIR", "/run/baseus"))
MQTT_FILE = Path(os.environ.get("BASEUS_MQTT_FILE", str(RUNTIME_DIR / "mqtt.json")))
STREAM_TYPE = int(os.environ.get("BASEUS_STREAM_TYPE", "0"))
PPCS_TIMEOUT = float(os.environ.get("BASEUS_PPCS_TIMEOUT", "45"))
PPCS_POST_WAKE = float(os.environ.get("BASEUS_PPCS_POST_WAKE", "30"))
# Same knob name as the aiopppp path's heartbeat, 0 = off.
HEARTBEAT_SEC = float(os.environ.get("BASEUS_HEARTBEAT_SEC", "3") or 0)
STALL_SEC = 20
# first-frame-grace: extra time for frame 1 after a cold wake (0 = normal).
try:
    FIRST_FRAME_SEC = max(0.0, float(
        os.environ.get("BASEUS_FIRST_FRAME_SEC", "8") or 8))
except ValueError:
    FIRST_FRAME_SEC = 8.0
VIDEO_CHANNEL = 1

LOGIN_WAIT_READY_SEC = 6.0
# The camera can be punched before it ACKs DRW on a cold wake. Give the login
# ~8 s of retransmits (default budget is ~1.8 s) and one same-index resend.
LOGIN_ACK_INTERVAL = 0.5
LOGIN_ACK_MAX_ATTEMPTS = 32
LOGIN_ATTEMPTS = 2
# Video command budget: the waking camera is slow to acknowledge.
OPEN_ACK_INTERVAL = float(__import__("os").environ.get("BASEUS_OPEN_ACK_INTERVAL", "0.5"))
OPEN_ACK_ATTEMPTS = int(__import__("os").environ.get("BASEUS_OPEN_ACK_ATTEMPTS", "24"))
# MQTT KeepAlive keeps the battery camera awake while live video is open.
KEEPALIVE_SEC = float(os.environ.get("BASEUS_KEEPALIVE_SEC", "30") or 0)
KEEPALIVE_DURATION = int(os.environ.get("BASEUS_KEEPALIVE_DURATION", "60"))
# Reboot fallback recovers a stuck P2P daemon without a physical power cycle.
REBOOT_WAIT_SEC = float(os.environ.get("BASEUS_REBOOT_WAIT_SEC", "30"))


def log(*a):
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
    return bool(cam.get("device_did") and cam.get("service_string"))


def maybe_wake(cam: dict, *, timeout: float = 30) -> str:
    """Wake a battery camera over MQTT. Returns ok / skipped / failed. Never raises."""
    if not (cam.get("device_sn") and cam.get("product_id") and cam.get("wake_key")):
        return "skipped"
    try:
        settings = json.loads(MQTT_FILE.read_text())
    except (OSError, ValueError):
        log("wake skipped (no MQTT settings)")
        return "skipped"
    try:
        from .wake import wake_camera
        wake_camera(settings, cam["device_sn"], cam["product_id"], cam["wake_key"],
                    timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - camera may already be awake
        log(f"wake failed ({exc}); connecting anyway")
        return "failed"
    log("WatchDevice wake confirmed")
    return "ok"


def _mqtt_settings():
    try:
        settings = json.loads(MQTT_FILE.read_text())
    except (OSError, ValueError):
        return None
    return settings if isinstance(settings, dict) else None


def _has_action_inputs(cam: dict) -> bool:
    return bool(cam.get("device_sn") and cam.get("product_id") and cam.get("wake_key"))


def maybe_keepalive(cam: dict, *, duration: int | None = None,
                    timeout: float = 3) -> str:
    """Send MQTT KeepAlive. Returns ok / skipped / failed. Never raises."""
    if not _has_action_inputs(cam):
        return "skipped"
    settings = _mqtt_settings()
    if settings is None:
        return "skipped"
    try:
        from .wake import keepalive_camera
        keepalive_camera(settings, cam["device_sn"], cam["product_id"], cam["wake_key"],
                         duration=KEEPALIVE_DURATION if duration is None else duration,
                         timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - keepalive must not stop video
        log(f"KeepAlive failed ({exc})")
        return "failed"
    log("KeepAlive sent")
    return "ok"


def maybe_reboot(cam: dict, *, timeout: float = 15) -> str:
    """Wake and reboot the camera; retry once; return failed unless both replies arrive."""
    if not _has_action_inputs(cam):
        return "skipped"
    settings = _mqtt_settings()
    if settings is None:
        return "skipped"
    from .wake import reboot_camera, wake_camera
    last_err = None
    for attempt in range(2):
        try:
            wake_camera(settings, cam["device_sn"], cam["product_id"], cam["wake_key"],
                        timeout=timeout)
            reboot_camera(settings, cam["device_sn"], cam["product_id"], cam["wake_key"],
                          timeout=timeout, wait_reply=True)
        except Exception as exc:  # noqa: BLE001 - fallback is best effort
            last_err = exc
            if attempt == 0:
                log(f"Reboot retry after {type(exc).__name__}")
                continue
            break
        log("Reboot confirmed")
        return "ok"
    log(f"Reboot recovery failed ({last_err})")
    return "failed"


def _connect_once(cam: dict, *, wake=maybe_wake, discovery_cls=PpcsDiscovery):
    """One rendezvous attempt. Returns a UdpSession or raises PpcsError."""
    disc = discovery_cls(cam["device_did"], cam["service_string"],
                         expected_lan=cam.get("host") or "",
                         timeout=PPCS_TIMEOUT, post_wake=PPCS_POST_WAKE, log=log)
    disc.start()
    try:
        # appaction-wake: keep the camera awake while the hole punch runs.
        if KEEPALIVE_SEC > 0:
            try:
                maybe_keepalive(cam)
            except Exception:
                pass
        wake(cam)
        disc.mark_wake()
        if disc.wait() is None:
            raise disc.error or PpcsError("PPCS: no peer")
        session = disc.take_session()
        if session is None:
            raise PpcsError("PPCS: no peer")
        return session
    finally:
        disc.close()


def connect(cam: dict, *, wake=maybe_wake, discovery_cls=PpcsDiscovery,
            reboot=None, sleep=time.sleep):
    """Punch a few times; reboot only when enabled or passed explicitly."""
    attempts = max(1, int(os.environ.get("BASEUS_PPCS_ATTEMPTS", "3")))
    delay = max(0.0, float(os.environ.get("BASEUS_PPCS_RETRY_DELAY", "5")))
    # no-auto-reboot: automatic camera reboots must be opt-in.
    if reboot is None and os.environ.get("BASEUS_REBOOT_ON_FAIL", "0") == "1":
        reboot = maybe_reboot
    last = None
    for retry in range(2 if reboot is not None else 1):
        for attempt in range(1, attempts + 1):
            try:
                return _connect_once(cam, wake=wake, discovery_cls=discovery_cls)
            except PpcsError as exc:
                last = exc
                log(f"PPCS attempt {attempt}/{attempts} failed ({exc})")
                if attempt < attempts:
                    sleep(delay)
        if retry == 0 and reboot is not None and reboot(cam) == "ok":
            log(f"waiting {REBOOT_WAIT_SEC:.0f}s after camera reboot")
            sleep(REBOOT_WAIT_SEC)
            continue
        break
    raise last if last is not None else PpcsError("PPCS: no peer")



def _send_cmd(session, key: bytes, cmd: int, obj: dict, *, encrypt: bool = True) -> None:
    # app-style commands: model 0xE0 (the app uses it for every command).
    payload = json.dumps(obj, separators=(",", ":")).encode()
    session.send(0, P.build_command(cmd, payload, key=key if encrypt else None, model=0xE0))


def _login_reply(chunk: bytes, key: bytes):
    """Find an XM cmd-1 reply in a command-channel chunk; return its JSON dict."""
    off = 0
    while True:
        parsed = P.parse_command_response(chunk[off:])
        if parsed:
            cmd, entype, body = parsed
            if cmd == P.CMD_LOGIN:
                if entype:
                    body = P.aes_decrypt(key, body)
                try:
                    reply = json.loads(body.decode("utf-8", "replace"))
                except ValueError:
                    reply = None
                if isinstance(reply, dict):
                    return reply
        nxt = min((i for i in (chunk.find(b"\xaa\x55\xaa\x55", off + 1),
                               chunk.find(b"\xbb\x55\xbb\x55", off + 1)) if i >= 0),
                  default=-1)
        if nxt < 0:
            return None
        off = nxt


def xm_login(session, cam: dict, *, clock=time.monotonic) -> bool:
    user = cam["device_sn"]
    password = cam["p2p_password"]
    key = P.aes_key(password)
    reason = session.wait_until_ready(LOGIN_WAIT_READY_SEC)
    log(f">>> PPCS session ready ({reason}); logging in")
    session.set_ack_budget(interval=LOGIN_ACK_INTERVAL, max_attempts=LOGIN_ACK_MAX_ATTEMPTS)
    try:
        for attempt in range(1, LOGIN_ATTEMPTS + 1):
            if attempt == 1 or session.pending(0) == 0:
                rnd = "".join(str(secrets.randbelow(10)) for _ in range(6))
                _send_cmd(session, key, P.CMD_LOGIN, {
                    "username": user, "timestamp": int(time.time() * 1000), "random": rnd,
                    "channel": cam.get("channel", 0),
                    "camera_sn": cam.get("camera_sn") or user,
                    "user_id": "", "auth": P.login_auth(user, rnd, password),
                    "video": 0, "mic": 0, "res": 1})
            else:
                session.retry_unacked(0)  # same DRW index, fresh retry budget
            deadline = clock() + LOGIN_ACK_INTERVAL * LOGIN_ACK_MAX_ATTEMPTS + 2
            try:
                while clock() < deadline:
                    try:
                        channel, chunk = session.recv(min(deadline, clock() + 0.5))
                    except ReceiveTimeout:
                        continue
                    if channel == 0:
                        reply = _login_reply(chunk, key)
                        if reply is not None:
                            # Treat any cmd-1 reply as accepted unless it says otherwise.
                            ok = str(reply.get("result", "ok")).lower() in (
                                "ok", "success", "true", "0")
                            log(">>> login ok" if ok else ">>> login rejected")
                            return ok
            except PpcsError as exc:
                log(f">>> login attempt {attempt} failed ({exc})")
                if "closed" in str(exc):
                    return False
        log(">>> login timeout")
        return False
    finally:
        # Do not fall back to the 1.8 s default: the camera is still waking.
        session.set_ack_budget(interval=OPEN_ACK_INTERVAL,
                               max_attempts=OPEN_ACK_ATTEMPTS)


def open_video(session, cam: dict) -> None:
    key = P.aes_key(cam["p2p_password"])
    ch, sn = cam.get("channel", 0), cam.get("camera_sn") or cam["device_sn"]
    if cam.get("is_homebase_child"):
        _send_cmd(session, key, P.CMD_HOMEBASE_LIVE_ENABLE,
                  {"channel": ch, "list": [{"sn": sn, "streamType": STREAM_TYPE}],
                   "videoKeepAlive_2": 1})
    # open-keepalive: old-app encrypted OPENVIDEO for standalone cameras.
    if cam.get("is_homebase_child"):
        _send_cmd(session, key, P.CMD_OPENVIDEO, {"channel": ch, "camera_sn": sn},
                  encrypt=False)
    else:
        _send_cmd(session, key, P.CMD_OPENVIDEO,
                  {"channel": ch, "camera_sn": sn, "streamType": STREAM_TYPE,
                   "videoKeepAlive_2": 1})


def close_video(session, cam: dict) -> None:
    """Tell the camera to close the live video stream (app cmd 3)."""
    key = P.aes_key(cam["p2p_password"])
    ch, sn = cam.get("channel", 0), cam.get("camera_sn") or cam["device_sn"]
    try:
        _send_cmd(session, key, P.CMD_CLOSEVIDEO, {"channel": ch, "camera_sn": sn},
                  encrypt=False)
    except Exception as exc:  # noqa: BLE001 - cleanup is best effort
        log(f"close video failed ({type(exc).__name__})")


def stream(session, cam: dict, sink, *, should_stop=None, clock=time.monotonic,
           keepalive=None, stall_sec=None, max_stalls=3) -> str:
    """Login, open video and push frames to ``sink`` until the session ends.

    Returns a short status: ``login_failed``, ``stall``, ``sink_closed``,
    ``stopped`` or ``ppcs_error``.
    """
    if not xm_login(session, cam, clock=clock):
        return "login_failed"
    # control-api: expose this logged-in session to the hub control socket.
    set_active_session(session, cam)
    open_video(session, cam)
    reasm = P.VideoReassembler(P.aes_key(cam["p2p_password"]))
    log(">>> video requested over cloud PPCS")
    now = clock()
    next_hb = now + HEARTBEAT_SEC if HEARTBEAT_SEC > 0 else float("inf")
    raw_reopen = os.environ.get("BASEUS_OPEN_KEEPALIVE_SEC", "0.5")
    try:
        reopen_sec = max(0.0, float(raw_reopen)) if raw_reopen != "" else 0.5
    except (TypeError, ValueError):
        reopen_sec = 0.5
    next_open = now + reopen_sec if reopen_sec > 0 else float("inf")  # open-keepalive: re-open timer
    last_progress = now
    last_emitted = 0
    stalls = 0
    if stall_sec is None:
        stall_sec = STALL_SEC
    stall_limit = max(1, int(max_stalls))
    first_frame_sec = max(stall_sec, FIRST_FRAME_SEC) if stall_sec > 0 else stall_sec
    sent_cmd8 = False  # cmd8-after-frame
    ka_fn = keepalive if keepalive is not None else (lambda: maybe_keepalive(cam))
    ka_thread = None

    def trigger_keepalive() -> None:
        nonlocal ka_thread
        if ka_thread is not None and ka_thread.is_alive():
            return
        ka_thread = threading.Thread(target=ka_fn, daemon=True)
        ka_thread.start()

    next_keepalive = float("inf")
    if KEEPALIVE_SEC > 0:
        trigger_keepalive()
        next_keepalive = clock() + KEEPALIVE_SEC
    try:
        while True:
            if should_stop is not None and should_stop():
                return "stopped"
            now = clock()
            # open-keepalive: old app repeats OPENVIDEO every ~0.5 s.  Keep one
            # open in flight; a dead camera must not collect queued retries.
            if now >= next_open:
                next_open = now + reopen_sec
                if not cam.get("is_homebase_child") and session.pending(0) == 0:
                    open_video(session, cam)
            if now >= next_keepalive:
                trigger_keepalive()
                next_keepalive = now + KEEPALIVE_SEC
            if now >= next_hb:
                hb = json.dumps({"channel": cam.get("channel", 0)}, separators=(",", ":")).encode()
                session.send_unreliable(0, P.build_command(P.CMD_HEARTBEAT, hb,
                                                           key=P.aes_key(cam["p2p_password"]),
                                                           model=0xE0))
                next_hb = now + HEARTBEAT_SEC
            progress_limit = first_frame_sec if last_emitted == 0 else stall_sec
            if now - last_progress >= progress_limit:
                stalls += 1
                if stalls >= stall_limit:
                    log(">>> video stalled; reconnecting")
                    return "stall"
                log(f">>> stall #{stalls}; re-opening")
                close_video(session, cam)
                open_video(session, cam)
                sent_cmd8 = False
                last_progress = now
            try:
                channel, chunk = session.recv(min(next_hb, now + 1.0))
            except ReceiveTimeout:
                continue
            except PpcsError as exc:
                log(f">>> PPCS session error ({exc})")
                return "ppcs_error"
            if channel != VIDEO_CHANNEL:
                continue
            try:
                for frame in reasm.feed_frames(chunk, drw_channel=channel):
                    sink(frame)
                    if not sent_cmd8:
                        sent_cmd8 = True
                        _send_cmd(session, P.aes_key(cam["p2p_password"]), 8,
                                  {"channel": cam.get("channel", 0),
                                   "camera_sn": cam.get("camera_sn") or cam["device_sn"]})
            except (BrokenPipeError, ValueError):
                return "sink_closed"
            if reasm.emitted != last_emitted:
                last_emitted = reasm.emitted
                last_progress = clock()
                stalls = 0
    finally:
        # control-api: stop PTZ/talk commands as soon as this session ends.
        clear_active_session(session)
        close_video(session, cam)


def run(cam: dict, sink=None, *, should_stop=None) -> str:
    """Keep a fresh P2P session streaming to ``sink`` while demand exists.

    A short camera burst ends with a stall; close that session, reconnect,
    and continue feeding the same sink.  ``should_stop`` lets the dual-lens
    hub end the loop when nobody is watching.
    """
    if sink is None:
        out = sys.stdout.buffer

        def sink(frame):
            out.write(frame.data)
            out.flush()
    try:
        stall_sec = float(os.environ.get("BASEUS_STALL_SEC", "3") or 3)
    except (TypeError, ValueError):
        stall_sec = 3.0
    if stall_sec <= 0:
        stall_sec = 3.0
    try:
        reconnect_delay = max(0.0, float(
            os.environ.get("BASEUS_RECONNECT_DELAY", "1") or 1))
    except (TypeError, ValueError):
        reconnect_delay = 1.0
    log("connecting via cloud PPCS (P2P server rendezvous + hole punch)")
    while True:
        if should_stop is not None and should_stop():
            log(">>> hub idle; closing")
            return "stopped"
        session = None
        try:
            session = connect(cam)
            status = stream(session, cam, sink, should_stop=should_stop,
                            stall_sec=stall_sec, max_stalls=1)
        except PpcsError as exc:
            log(f">>> PPCS connect/stream error ({exc})")
            status = "ppcs_error"
        finally:
            if session is not None:
                try:
                    session.close()
                except Exception:
                    pass
                log(">>> PPCS session closed")
        if status in ("stopped", "sink_closed"):
            return status
        if should_stop is not None and should_stop():
            log(">>> hub idle; closing")
            return "stopped"
        log(f">>> stream ended ({status}); reconnecting fresh P2P session")
        deadline = time.monotonic() + reconnect_delay
        while time.monotonic() < deadline:
            if should_stop is not None and should_stop():
                log(">>> hub idle; closing")
                return "stopped"
            time.sleep(min(0.2, max(0.0, deadline - time.monotonic())))
