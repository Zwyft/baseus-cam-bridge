"""Send OPENVIDEO the old Android app way, for standalone cameras.

Capture cap-oe.pcap (decrypted with the camera's p2p password) shows the app's
OPENVIDEO body is:

    {"channel":0,"camera_sn":"...","streamType":0,"videoKeepAlive_2":1}

and it is encrypted (EnType 1, model 0xE0).  The app repeats OPENVIDEO about
every 0.5 s while live view is open.  The newer iPad capture sends only a plain
{"channel":...,"camera_sn":...} OPENVIDEO, which the camera answers ok but often
starts no video at all.  Restore the old app's encrypted body for standalone
cameras and repeat it at the app cadence (one command in flight at a time).
Homebase children keep their existing plain OPENVIDEO path until a capture
confirms otherwise.
"""
import pathlib

p = pathlib.Path("baseus_bridge/cloud_p2p.py")
s = p.read_text()
changed = False

body_old = '''    # The app sends OPENVIDEO unencrypted with only channel + camera_sn.
    _send_cmd(session, key, P.CMD_OPENVIDEO, {"channel": ch, "camera_sn": sn},
              encrypt=False)
'''
body_new = '''    # open-keepalive: old-app encrypted OPENVIDEO for standalone cameras.
    if cam.get("is_homebase_child"):
        _send_cmd(session, key, P.CMD_OPENVIDEO, {"channel": ch, "camera_sn": sn},
                  encrypt=False)
    else:
        _send_cmd(session, key, P.CMD_OPENVIDEO,
                  {"channel": ch, "camera_sn": sn, "streamType": STREAM_TYPE,
                   "videoKeepAlive_2": 1})
'''
if body_old in s:
    s = s.replace(body_old, body_new, 1)
    changed = True
elif "# open-keepalive: old-app encrypted OPENVIDEO" not in s:
    raise SystemExit("open-keepalive: open_video anchor not found")

timer_old = '''    now = clock()
    next_hb = now + HEARTBEAT_SEC if HEARTBEAT_SEC > 0 else float("inf")
    last_progress = now
'''
timer_new = '''    now = clock()
    next_hb = now + HEARTBEAT_SEC if HEARTBEAT_SEC > 0 else float("inf")
    raw_reopen = os.environ.get("BASEUS_OPEN_KEEPALIVE_SEC", "0.5")
    try:
        reopen_sec = max(0.0, float(raw_reopen)) if raw_reopen != "" else 0.5
    except (TypeError, ValueError):
        reopen_sec = 0.5
    next_open = now + reopen_sec if reopen_sec > 0 else float("inf")  # open-keepalive: re-open timer
    last_progress = now
'''
if timer_old in s:
    s = s.replace(timer_old, timer_new, 1)
    changed = True
elif "# open-keepalive: re-open timer" not in s:
    raise SystemExit("open-keepalive: stream timer anchor not found")

loop_old = '''            now = clock()
            if now >= next_keepalive:
'''
loop_new = '''            now = clock()
            # open-keepalive: old app repeats OPENVIDEO every ~0.5 s.  Keep one
            # open in flight; a dead camera must not collect queued retries.
            if now >= next_open:
                next_open = now + reopen_sec
                if not cam.get("is_homebase_child") and session.pending(0) == 0:
                    open_video(session, cam)
            if now >= next_keepalive:
'''
if loop_old in s:
    s = s.replace(loop_old, loop_new, 1)
    changed = True
elif "# open-keepalive: old app repeats" not in s:
    raise SystemExit("open-keepalive: stream loop anchor not found")

if changed:
    p.write_text(s)
    print("open-keepalive: applied")
else:
    print("open-keepalive: already applied")

t = pathlib.Path("tests/test_cloud_p2p.py")
ts = t.read_text()
if "def test_open_video_standalone_uses_old_app_body" not in ts:
    ts = ts.rstrip() + '''


def test_open_video_standalone_uses_old_app_body():
    key = P.aes_key(P2P_PW)
    session = FakeSession([])
    cloud_p2p.open_video(session, CAM)
    (cmd, _obj), = session.sent_commands(key)
    assert cmd == P.CMD_OPENVIDEO
    _cmd, entype, body = P.parse_command_response(session.sent[0][1])
    obj = json.loads(P.aes_decrypt(key, body))
    assert entype == 1
    assert obj["channel"] == CAM["channel"]
    assert obj["camera_sn"] == CAM["camera_sn"]
    assert obj["streamType"] == 0
    assert obj["videoKeepAlive_2"] == 1


def test_stream_repeats_open_but_keeps_one_in_flight(monkeypatch):
    monkeypatch.setattr(cloud_p2p, "KEEPALIVE_SEC", 0)
    monkeypatch.setenv("BASEUS_OPEN_KEEPALIVE_SEC", "0.5")
    monkeypatch.setattr(cloud_p2p, "xm_login", lambda *a, **k: True)

    for child, expected_opens in ((False, 2), (True, 1)):
        clock = [10.0]
        stop = [False]
        state = {"pending": 0, "calls": 0}

        class Session(FakeSession):
            def pending(self, _ch=0):
                return state["pending"]

            def recv(self, _deadline):
                state["calls"] += 1
                if state["calls"] == 1:
                    clock[0] = 10.4
                elif state["calls"] == 2:
                    clock[0] = 10.6
                elif state["calls"] == 3:
                    clock[0] = 11.2
                    state["pending"] = 1
                else:
                    stop[0] = True
                raise ReceiveTimeout("idle")

        session = Session([])
        cam = dict(CAM, is_homebase_child=child)
        assert cloud_p2p.stream(session, cam, lambda _f: None,
                                should_stop=lambda: stop[0],
                                clock=lambda: clock[0]) == "stopped"
        key = P.aes_key(P2P_PW)
        opens = [c for c, _ in session.sent_commands(key) if c == P.CMD_OPENVIDEO]
        assert len(opens) == expected_opens
'''
    t.write_text(ts)
    print("open-keepalive: tests added")
elif "def test_stream_repeats_open_but_keeps_one_in_flight" not in ts:
    raise SystemExit("open-keepalive: partial test patch")
