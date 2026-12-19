"""Give the first video frame more time after OPENVIDEO.

A camera that just woke up can answer LOGIN, accept OPENVIDEO, then take
several seconds to send its first frame.  The normal 3 s stall limit closed
that session and started a fresh P2P punch (20-40 s).  Wait longer only until
the first frame arrives; after that the normal stall limit applies.
"""
import pathlib

p = pathlib.Path("baseus_bridge/cloud_p2p.py")
s = p.read_text()
marker = "# first-frame-grace"
if marker in s:
    print("first-frame-grace: already applied")
    raise SystemExit(0)

old = '''STALL_SEC = 20
VIDEO_CHANNEL = 1
'''
new = '''STALL_SEC = 20
# first-frame-grace: extra time for frame 1 after a cold wake (0 = normal).
try:
    FIRST_FRAME_SEC = max(0.0, float(
        os.environ.get("BASEUS_FIRST_FRAME_SEC", "8") or 8))
except ValueError:
    FIRST_FRAME_SEC = 8.0
VIDEO_CHANNEL = 1
'''
if old not in s:
    raise SystemExit("first-frame-grace: constant anchor not found")
s = s.replace(old, new, 1)

old = '''    last_progress = now
    last_emitted = 0
    stalls = 0
    if stall_sec is None:
        stall_sec = STALL_SEC
    stall_limit = max(1, int(max_stalls))
'''
new = '''    last_progress = now
    last_emitted = 0
    stalls = 0
    if stall_sec is None:
        stall_sec = STALL_SEC
    stall_limit = max(1, int(max_stalls))
    first_frame_sec = max(stall_sec, FIRST_FRAME_SEC) if stall_sec > 0 else stall_sec
'''
if old not in s:
    raise SystemExit("first-frame-grace: setup anchor not found")
s = s.replace(old, new, 1)

old = '''            if now - last_progress >= stall_sec:
                stalls += 1
'''
new = '''            progress_limit = first_frame_sec if last_emitted == 0 else stall_sec
            if now - last_progress >= progress_limit:
                stalls += 1
'''
if old not in s:
    raise SystemExit("first-frame-grace: stall anchor not found")
s = s.replace(old, new, 1)
p.write_text(s)

t = pathlib.Path("tests/test_cloud_p2p.py")
ts = t.read_text()
if "def test_first_frame_grace" not in ts:
    ts = ts.rstrip() + '''


def test_first_frame_grace_waits_past_normal_stall(monkeypatch):
    monkeypatch.setattr(cloud_p2p, "HEARTBEAT_SEC", 0)
    monkeypatch.setattr(cloud_p2p, "KEEPALIVE_SEC", 0)
    monkeypatch.setattr(cloud_p2p, "FIRST_FRAME_SEC", 8.0)
    monkeypatch.setenv("BASEUS_OPEN_KEEPALIVE_SEC", "0")
    key = P.aes_key(P2P_PW)
    clock = [0.0]
    ticks = [0]

    class SlowFirstFrameSession(FakeSession):
        def recv(self, deadline):
            if self.script:
                return super().recv(deadline)
            ticks[0] += 1
            clock[0] = 5.0 if ticks[0] == 1 else 8.0
            raise ReceiveTimeout("idle")

    session = SlowFirstFrameSession([(0, reply_frame(P.CMD_LOGIN, {"result": "ok"}, key))])
    assert cloud_p2p.stream(session, CAM, lambda _frame: None,
                            keepalive=lambda: None,
                            clock=lambda: clock[0],
                            stall_sec=3, max_stalls=1) == "stall"
    cmds = [c for c, _ in session.sent_commands(key)]
    assert cmds.count(P.CMD_OPENVIDEO) == 1
    assert cmds.count(P.CMD_CLOSEVIDEO) == 1
    assert ticks[0] == 2


def test_normal_stall_limit_applies_after_first_frame(monkeypatch):
    monkeypatch.setattr(cloud_p2p, "HEARTBEAT_SEC", 0)
    monkeypatch.setattr(cloud_p2p, "KEEPALIVE_SEC", 0)
    monkeypatch.setattr(cloud_p2p, "FIRST_FRAME_SEC", 8.0)
    monkeypatch.setenv("BASEUS_OPEN_KEEPALIVE_SEC", "0")
    key = P.aes_key(P2P_PW)
    sps = b"\\x00\\x00\\x00\\x01\\x27" + b"\\x42" * 12
    clock = [0.0]

    class OneFrameSession(FakeSession):
        def recv(self, deadline):
            if self.script:
                return super().recv(deadline)
            clock[0] = 3.0  # the normal 3 s limit, well below the 8 s grace
            raise ReceiveTimeout("idle")

    session = OneFrameSession([
        (0, reply_frame(P.CMD_LOGIN, {"result": "ok"}, key)),
        (1, av_packet(sps, fn=7)),
    ])
    got = []
    assert cloud_p2p.stream(session, CAM, got.append,
                            keepalive=lambda: None,
                            clock=lambda: clock[0],
                            stall_sec=3, max_stalls=1) == "stall"
    assert len(got) == 1
    cmds = [c for c, _ in session.sent_commands(key)]
    assert cmds.count(P.CMD_OPENVIDEO) == 1
    assert cmds.count(P.CMD_CLOSEVIDEO) == 1
'''
    t.write_text(ts)
print("first-frame-grace: applied")
