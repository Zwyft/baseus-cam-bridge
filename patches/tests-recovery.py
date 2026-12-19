"""Tests for MQTT KeepAlive/Reboot, clean video close and P2P recovery."""
import pathlib

p = pathlib.Path("tests/test_cloud_p2p.py")
s = p.read_text()
old_open_test = '    assert c2 == P.CMD_OPENVIDEO and o2["channel"] == 1\n'
new_open_test = ('    assert c2 == P.CMD_OPENVIDEO\n'
                 '    _cmd, entype, body = P.parse_command_response(session.sent[1][1])\n'
                 '    assert entype == 0 and json.loads(body)["channel"] == 1\n')
if old_open_test in s:
    s = s.replace(old_open_test, new_open_test, 1)
marker = "def test_action_message_keepalive_and_reboot_payloads"
if marker not in s:
    s += '''

def test_action_message_keepalive_and_reboot_payloads():
    from baseus_bridge.wake import action_message, action_reply, keepalive_payload, reboot_payload
    msg = action_message("KeepAlive", "SN1", "PID", "WK", {"enabled": True}, "7")
    assert msg["actionId"] == "KeepAlive" and msg["expands"]["sn"] == "SN1"
    assert keepalive_payload(1) == {"enabled": True, "duration": 5}
    assert keepalive_payload(999) == {"enabled": True, "duration": 100}
    assert reboot_payload() == {"action": 1}
    assert action_reply({"seq": "7", "actionId": "WatchDevice", "method": "ActionReply",
                         "result": True, "payload": {"status": 1}},
                        "WatchDevice", "7", False) is None
    assert action_reply({"seq": "7", "actionId": "WatchDevice", "method": "AppActionReply",
                         "result": True, "payload": {"result": 1}},
                        "WatchDevice", "7", False) is True
    assert action_reply({"seq": "7", "actionId": "WatchDevice", "method": "AppActionReply",
                         "result": True, "payload": {"result": 0}},
                        "WatchDevice", "7", False) is False
    assert action_reply({"seq": "7", "actionId": "Reboot", "result": True},
                        "KeepAlive", "7", False) is None


class ActionMqtt:
    """Minimal fake paho client that records published actions."""

    def __init__(self):
        self.published = []

    def username_pw_set(self, *_a):
        pass

    def tls_set(self, **_k):
        pass

    def connect(self, *_a, **_k):
        self.on_connect(self, None, None, _Reason(), None)

    def loop_start(self):
        pass

    def loop_stop(self):
        pass

    def disconnect(self):
        pass

    def subscribe(self, *_a, **_k):
        self.on_subscribe(self, None, 1, [_Reason()], None)
        return 0, 1

    def publish(self, topic, payload, **_k):
        self.published.append(json.loads(payload))
        return None


def test_keepalive_and_reboot_camera_publish_actions():
    from baseus_bridge.wake import keepalive_camera, reboot_camera
    fake = ActionMqtt()
    keepalive_camera(MQTT, "SN1", "PID", "WK", timeout=2, client_factory=lambda s: fake)
    reboot_camera(MQTT, "SN1", "PID", "WK", timeout=2, client_factory=lambda s: fake)
    assert [m["actionId"] for m in fake.published] == ["KeepAlive", "Reboot"]
    assert fake.published[0]["payload"] == {"enabled": True, "duration": 60}
    assert fake.published[1]["payload"] == {"action": 1}


def test_maybe_keepalive_and_reboot_use_mqtt_file(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud_p2p, "MQTT_FILE", tmp_path / "mqtt.json")
    assert cloud_p2p.maybe_keepalive(CAM) == "skipped"
    assert cloud_p2p.maybe_reboot(CAM) == "skipped"
    (tmp_path / "mqtt.json").write_text(json.dumps(MQTT))
    calls = []
    monkeypatch.setattr("baseus_bridge.wake.keepalive_camera",
                        lambda *a, **k: calls.append("ka") or True)
    monkeypatch.setattr("baseus_bridge.wake.reboot_camera",
                        lambda *a, **k: calls.append("rb") or True)
    assert cloud_p2p.maybe_keepalive(CAM) == "ok"
    assert cloud_p2p.maybe_reboot(CAM) == "ok"
    assert calls == ["ka", "rb"]


def test_connect_reboot_fallback_after_p2p_failure(monkeypatch):
    monkeypatch.setenv("BASEUS_PPCS_ATTEMPTS", "1")
    monkeypatch.setenv("BASEUS_PPCS_RETRY_DELAY", "0")
    monkeypatch.setattr(cloud_p2p, "REBOOT_WAIT_SEC", 7.0)
    events = []

    class FakeDisc:
        calls = 0

        def __init__(self, *a, **k):
            self.error = None

        def start(self):
            pass

        def mark_wake(self):
            pass

        def wait(self):
            FakeDisc.calls += 1
            if FakeDisc.calls == 1:
                self.error = PpcsError("PPCS: direct peer not established")
                return None
            return ("192.168.1.20", 1)

        def take_session(self):
            return "session"

        def close(self):
            pass

    def sleep(sec):
        events.append(("sleep", sec))

    assert cloud_p2p.connect(
        CAM, wake=lambda cam: None, discovery_cls=FakeDisc,
        reboot=lambda cam: events.append("reboot") or "ok", sleep=sleep) == "session"
    assert events == ["reboot", ("sleep", 7.0)]


def test_stream_keepalive_close_video_and_no_stale_2003():
    import threading
    key = P.aes_key(P2P_PW)
    sps = b"\\x00\\x00\\x00\\x01\\x27" + b"\\x42" * 12
    session = FakeSession([
        (0, reply_frame(P.CMD_LOGIN, {"result": "ok"}, key)),
        (1, av_packet(sps, fn=7)),
        (1, av_packet(sps, fn=8)),
    ])
    got, ka = [], []
    ev = threading.Event()

    def sink(frame):
        got.append(frame)
        if len(got) >= 2:
            raise BrokenPipeError

    def keep():
        ka.append(True)
        ev.set()

    assert cloud_p2p.stream(session, CAM, sink, keepalive=keep) == "sink_closed"
    assert ev.wait(1.0) and ka == [True]
    cmds = [c for c, _ in session.sent_commands(key)]
    assert P.CMD_CLOSEVIDEO in cmds and 8 in cmds and 2003 not in cmds
    close_frames = [data for _ch, data in session.sent
                    if P.parse_command_response(data)
                    and P.parse_command_response(data)[0] == P.CMD_CLOSEVIDEO]
    assert close_frames
    cmd, entype, body = P.parse_command_response(close_frames[0])
    assert cmd == P.CMD_CLOSEVIDEO and entype == 0
    assert json.loads(body) == {"channel": 0, "camera_sn": CAM["camera_sn"]}


def test_stream_stall_closes_before_reopen(monkeypatch):
    monkeypatch.setattr(cloud_p2p, "STALL_SEC", 0)
    key = P.aes_key(P2P_PW)
    sps = b"\\x00\\x00\\x00\\x01\\x27" + b"\\x42" * 12
    session = FakeSession([
        (0, reply_frame(P.CMD_LOGIN, {"result": "ok"}, key)),
        (1, av_packet(sps, fn=7)),
    ])

    def sink(frame):
        raise BrokenPipeError

    assert cloud_p2p.stream(session, CAM, sink, keepalive=lambda: None) == "sink_closed"
    cmds = [c for c, _ in session.sent_commands(key)]
    assert cmds.count(P.CMD_OPENVIDEO) == 2
    assert cmds.count(P.CMD_CLOSEVIDEO) == 2
'''
    p.write_text(s)
print("tests-recovery: applied")
