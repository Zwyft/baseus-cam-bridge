"""Send CMD 8 after the first video frame, like the official app.

The iPad capture shows the app sends OPENVIDEO, receives the first IDR frame,
then sends CMD 8 (encrypted, model 0xE0).  Sending CMD 8 before the first
frame made the camera stop after one frame.  Also add channel/camera_sn to
LOGIN, matching the app payload.
"""
import pathlib

p = pathlib.Path("baseus_bridge/cloud_p2p.py")
s = p.read_text()
marker = "# cmd8-after-frame"
if marker in s:
    print("cmd8-after-frame: already applied")
    raise SystemExit(0)

old_open = '''    # The app sends OPENVIDEO unencrypted with only channel + camera_sn.
    _send_cmd(session, key, P.CMD_OPENVIDEO, {"channel": ch, "camera_sn": sn},
              encrypt=False)
    # The app then sends CMD 8 (encrypted, same body); camera replies ok.
    time.sleep(0.25)
    _send_cmd(session, key, 8, {"channel": ch, "camera_sn": sn})
'''
new_open = '''    # The app sends OPENVIDEO unencrypted with only channel + camera_sn.
    _send_cmd(session, key, P.CMD_OPENVIDEO, {"channel": ch, "camera_sn": sn},
              encrypt=False)
'''
if old_open not in s:
    raise SystemExit("open_video CMD8 anchor not found")
s = s.replace(old_open, new_open, 1)

old_login = '''                _send_cmd(session, key, P.CMD_LOGIN, {
                    "username": user, "timestamp": int(time.time() * 1000), "random": rnd,
                    "user_id": "", "auth": P.login_auth(user, rnd, password),
                    "video": 0, "mic": 0, "res": 1})
'''
new_login = '''                _send_cmd(session, key, P.CMD_LOGIN, {
                    "username": user, "timestamp": int(time.time() * 1000), "random": rnd,
                    "channel": cam.get("channel", 0),
                    "camera_sn": cam.get("camera_sn") or user,
                    "user_id": "", "auth": P.login_auth(user, rnd, password),
                    "video": 0, "mic": 0, "res": 1})
'''
if old_login not in s:
    raise SystemExit("login anchor not found")
s = s.replace(old_login, new_login, 1)

old_loop = '''    last_progress = now
    last_emitted = 0
    stalls = 0
'''
new_loop = '''    last_progress = now
    last_emitted = 0
    stalls = 0
    sent_cmd8 = False  # cmd8-after-frame
'''
if old_loop not in s:
    raise SystemExit("stream loop anchor not found")
s = s.replace(old_loop, new_loop, 1)

old_sink = '''            for frame in reasm.feed_frames(chunk, drw_channel=channel):
                sink(frame)
'''
new_sink = '''            for frame in reasm.feed_frames(chunk, drw_channel=channel):
                sink(frame)
                if not sent_cmd8:
                    sent_cmd8 = True
                    _send_cmd(session, P.aes_key(cam["p2p_password"]), 8,
                              {"channel": cam.get("channel", 0),
                               "camera_sn": cam.get("camera_sn") or cam["device_sn"]})
'''
if old_sink not in s:
    raise SystemExit("sink anchor not found")
s = s.replace(old_sink, new_sink, 1)

p.write_text(s)
print("cmd8-after-frame: applied")
