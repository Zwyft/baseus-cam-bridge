"""Match the official app's cloud-PPCS commands.

Capture of the iPad app (working LAN stream) shows:

* LOGIN, OPENVIDEO, CMD 8 and HEARTBEAT all use model byte 0xE0.
* OPENVIDEO is unencrypted and carries only {"channel": 0, "camera_sn": ...}.
* CMD 8 follows OPENVIDEO (encrypted, same JSON body); the camera replies ok.
* HEARTBEAT is encrypted {"channel": 0}, not an empty body.
* P2PReq uses sockaddr family 0x0000 (PUNCH_TO uses 0x0002).
"""
import pathlib

p = pathlib.Path("baseus_bridge/cloud_p2p.py")
s = p.read_text()
marker = "# app-style commands: model 0xE0"
if marker in s:
    print("app-style cloud commands: already applied")
else:
    old_send = '''def _send_cmd(session, key: bytes, cmd: int, obj: dict) -> None:
    payload = json.dumps(obj, separators=(",", ":")).encode()
    session.send(0, P.build_command(cmd, payload, key=key))
'''
    new_send = '''def _send_cmd(session, key: bytes, cmd: int, obj: dict, *, encrypt: bool = True) -> None:
    # app-style commands: model 0xE0 (the app uses it for every command).
    payload = json.dumps(obj, separators=(",", ":")).encode()
    session.send(0, P.build_command(cmd, payload, key=key if encrypt else None, model=0xE0))
'''
    if old_send not in s:
        raise SystemExit("_send_cmd anchor not found")
    s = s.replace(old_send, new_send, 1)

    old_open = '''def open_video(session, cam: dict) -> None:
    key = P.aes_key(cam["p2p_password"])
    ch, sn = cam.get("channel", 0), cam.get("camera_sn") or cam["device_sn"]
    if cam.get("is_homebase_child"):
        _send_cmd(session, key, P.CMD_HOMEBASE_LIVE_ENABLE,
                  {"channel": ch, "list": [{"sn": sn, "streamType": STREAM_TYPE}],
                   "videoKeepAlive_2": 1})
    _send_cmd(session, key, P.CMD_OPENVIDEO,
              {"channel": ch, "camera_sn": sn, "streamType": STREAM_TYPE,
               "videoKeepAlive_2": 1})
'''
    new_open = '''def open_video(session, cam: dict) -> None:
    key = P.aes_key(cam["p2p_password"])
    ch, sn = cam.get("channel", 0), cam.get("camera_sn") or cam["device_sn"]
    if cam.get("is_homebase_child"):
        _send_cmd(session, key, P.CMD_HOMEBASE_LIVE_ENABLE,
                  {"channel": ch, "list": [{"sn": sn, "streamType": STREAM_TYPE}],
                   "videoKeepAlive_2": 1})
    # The app sends OPENVIDEO unencrypted with only channel + camera_sn.
    _send_cmd(session, key, P.CMD_OPENVIDEO, {"channel": ch, "camera_sn": sn},
              encrypt=False)
    # The app then sends CMD 8 (encrypted, same body); camera replies ok.
    time.sleep(0.25)
    _send_cmd(session, key, 8, {"channel": ch, "camera_sn": sn})
'''
    if old_open not in s:
        raise SystemExit("open_video anchor not found")
    s = s.replace(old_open, new_open, 1)

    old_hb = '''        if now >= next_hb:
            session.send_unreliable(0, P.build_command(P.CMD_HEARTBEAT, b"", model=0xE0))
            next_hb = now + HEARTBEAT_SEC
'''
    new_hb = '''        if now >= next_hb:
            hb = json.dumps({"channel": cam.get("channel", 0)}, separators=(",", ":")).encode()
            session.send_unreliable(0, P.build_command(P.CMD_HEARTBEAT, hb,
                                                       key=P.aes_key(cam["p2p_password"]),
                                                       model=0xE0))
            next_hb = now + HEARTBEAT_SEC
'''
    if old_hb not in s:
        raise SystemExit("heartbeat anchor not found")
    s = s.replace(old_hb, new_hb, 1)
    p.write_text(s)
    print("app-style cloud commands: applied")

# Cold wake can take longer than 8 s to ACK login.
s2 = p.read_text()
if "LOGIN_ACK_MAX_ATTEMPTS = 16" in s2:
    s2 = s2.replace("LOGIN_ACK_MAX_ATTEMPTS = 16", "LOGIN_ACK_MAX_ATTEMPTS = 32", 1)
    s2 = s2.replace("LOGIN_WAIT_READY_SEC = 4.0", "LOGIN_WAIT_READY_SEC = 6.0", 1)
    p.write_text(s2)
    print("longer login budget: applied")

q = pathlib.Path("baseus_bridge/ppcs.py")
qs = q.read_text()
new_marker = "# app-style P2PReq"
if new_marker in qs:
    print("app-style P2PReq: already applied")
else:
    old_req = '    return frame(MSG_P2P_REQ, device_id_to_bytes(did) + address_to_bytes(local_ip, local_port))'
    new_req = '''    # app-style P2PReq: family 0x0000, then port LE and IPv4 octets reversed.
    sockaddr = (b"\\0\\0" + struct.pack("<H", local_port)
                + ipaddress.IPv4Address(local_ip).packed[::-1] + b"\\0" * 8)
    return frame(MSG_P2P_REQ, device_id_to_bytes(did) + sockaddr)'''
    if old_req not in qs:
        raise SystemExit("p2p_request anchor not found")
    q.write_text(qs.replace(old_req, new_req, 1))
    print("app-style P2PReq: applied")
