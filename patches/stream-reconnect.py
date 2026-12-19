"""Reconnect a fresh P2P session when the camera video burst stalls.

The camera sends a short burst after each P2P session and then stops sending
video.  The old stream loop waited 20 s, then tried to re-open video on the
same dead session, waited another 20 s twice, and exited.  MediaMTX closes an
RTSP publisher after 20 s without packets, so the publisher and the Ring Off
viewer were torn down before any recovery could happen.

Now a stall returns promptly, and the hub/run layer closes that session and
connects a fresh P2P session (with the normal wake/reboot recovery) while
demand still exists.  The reconnect cycle stays below MediaMTX's 20 s publisher
timeout, so the publisher FIFO and the go2rtc reader stay attached.
"""
import pathlib

p = pathlib.Path("baseus_bridge/cloud_p2p.py")
s = p.read_text()
marker = "# stream-reconnect"
if marker in s:
    print("stream-reconnect: already applied")
    raise SystemExit(0)

old = '''def stream(session, cam: dict, sink, *, should_stop=None, clock=time.monotonic,
           keepalive=None) -> str:
'''
new = '''def stream(session, cam: dict, sink, *, should_stop=None, clock=time.monotonic,
           keepalive=None, stall_sec=None, max_stalls=3) -> str:
'''
if old not in s:
    raise SystemExit("stream-reconnect: stream signature anchor not found")
s = s.replace(old, new, 1)

old = '''    last_progress = now
    last_emitted = 0
    stalls = 0
    sent_cmd8 = False  # cmd8-after-frame
'''
new = '''    last_progress = now
    last_emitted = 0
    stalls = 0
    if stall_sec is None:
        stall_sec = STALL_SEC
    stall_limit = max(1, int(max_stalls))
    sent_cmd8 = False  # cmd8-after-frame
'''
if old not in s:
    raise SystemExit("stream-reconnect: stream state anchor not found")
s = s.replace(old, new, 1)

old = '''            if now - last_progress >= STALL_SEC:
                stalls += 1
                if stalls >= 3:
                    log(">>> persistent stall; exiting")
                    return "stall"
                log(f">>> stall #{stalls}; re-opening")
                close_video(session, cam)
                open_video(session, cam)
                sent_cmd8 = False
                last_progress = now
'''
new = '''            if now - last_progress >= stall_sec:
                stalls += 1
                if stalls >= stall_limit:
                    log(">>> video stalled; reconnecting")
                    return "stall"
                log(f">>> stall #{stalls}; re-opening")
                close_video(session, cam)
                open_video(session, cam)
                sent_cmd8 = False
                last_progress = now
'''
if old not in s:
    raise SystemExit("stream-reconnect: stall loop anchor not found")
s = s.replace(old, new, 1)

old_run = s[s.index("def run(cam: dict, sink=None, *, should_stop=None) -> str:"):]
new_run = '''def run(cam: dict, sink=None, *, should_stop=None) -> str:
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
'''
s = s.replace(old_run, new_run, 1)
p.write_text(s)
print("stream-reconnect: applied")
