"""Offline tests: cloud discovery fields, XM over PPCS, wake, transport choice."""
from __future__ import annotations

import json
import os
import stat
import struct

import pytest

from baseus_bridge import bridge, cloud_p2p, orchestrator
from baseus_bridge import protocol as P
from baseus_bridge.cloud import BaseusCloud
from baseus_bridge.ppcs import PpcsError, ReceiveTimeout
from baseus_bridge.wake import WakeError, wake_message, wake_reply, wants_tls

P2P_PW = "synthetic-p2p-pw"
CAM = {
    "slug": "garden", "host": "192.168.1.20", "device_sn": "SYNSOLO0001",
    "camera_sn": "SYNSOLO0001", "channel": 0, "p2p_password": P2P_PW,
    "device_did": "ABCD-12345-WXYZ", "service_string": "AAAA",
    "wake_key": "synthetic-wake-key", "product_id": "synthetic-product",
    "is_homebase_child": False,
}


def av_packet(payload: bytes, *, fn=1, vfm=1) -> bytes:
    h = bytearray(24)
    h[0:4] = struct.pack("<I", P.MAGIC_TO_APP)
    h[4] = 0x10
    h[5] = vfm
    h[6:8] = struct.pack("<H", fn)
    h[8:10] = struct.pack("<H", 1)
    h[10:12] = struct.pack("<H", 1)
    h[12:14] = struct.pack("<H", len(payload))
    return bytes(h) + payload


def reply_frame(cmd: int, obj: dict, key: bytes) -> bytes:
    frame = bytearray(P.build_command(cmd, json.dumps(obj).encode(), key=key))
    frame[0:4] = struct.pack("<I", P.MAGIC_TO_APP)
    return bytes(frame)


class FakeSession:
    def __init__(self, script):
        self.script = list(script)
        self.sent = []
        self.budget = None

    def wait_until_ready(self, _timeout):
        return "alive"

    def set_ack_budget(self, **kw):
        self.budget = kw

    def pending(self, _ch=0):
        return 0

    def retry_unacked(self, _ch=0):
        return 0

    def send(self, channel, data):
        self.sent.append((channel, data))

    def recv(self, _deadline):
        if not self.script:
            raise ReceiveTimeout("idle")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def sent_commands(self, key):
        out = []
        for _ch, data in self.sent:
            cmd, entype, body = P.parse_command_response(data)
            out.append((cmd, json.loads(P.aes_decrypt(key, body)) if entype and body else None))
        return out


# --- protocol -------------------------------------------------------------
def test_build_command_default_is_unchanged_and_key_encrypts():
    plain = P.build_command(P.CMD_LOGIN, b"{}")
    assert plain[4] == 0x10 and plain[5] == 210 and plain[24:] == b"{}"
    key = P.aes_key(P2P_PW)
    enc = P.build_command(P.CMD_LOGIN, b'{"a":1}', key=key)
    cmd, entype, body = P.parse_command_response(enc)
    assert (cmd, entype) == (P.CMD_LOGIN, 1)
    assert P.aes_decrypt(key, body) == b'{"a":1}'
    hb = P.build_command(P.CMD_HEARTBEAT, b"", model=0xE0)
    assert hb[5] == 0xE0 and len(hb) == 24


# --- XM over PPCS ---------------------------------------------------------
def test_xm_login_sends_encrypted_login_and_accepts_reply():
    key = P.aes_key(P2P_PW)
    session = FakeSession([(0, b"junk" + reply_frame(P.CMD_LOGIN, {"result": "ok"}, key))])
    assert cloud_p2p.xm_login(session, CAM) is True
    (cmd, obj), = session.sent_commands(key)
    assert cmd == P.CMD_LOGIN and obj["username"] == CAM["device_sn"]
    assert obj["auth"] == P.login_auth(CAM["device_sn"], obj["random"], P2P_PW)
    assert P2P_PW.encode() not in session.sent[0][1]
    # video-ack-budget.py: login restores the patched default budget
    # instead of clearing it.
    assert session.budget == {"interval": 0.5, "max_attempts": 24}


def test_xm_login_rejected_and_closed_session():
    key = P.aes_key(P2P_PW)
    assert cloud_p2p.xm_login(FakeSession([(0, reply_frame(1, {"result": "fail"}, key))]), CAM) is False
    assert cloud_p2p.xm_login(FakeSession([PpcsError("PPCS peer closed the session")]), CAM) is False


def test_stream_opens_video_and_emits_annexb_frames():
    key = P.aes_key(P2P_PW)
    sps = b"\x00\x00\x00\x01\x27" + b"\x42" * 12
    session = FakeSession([
        (0, reply_frame(P.CMD_LOGIN, {"result": "ok"}, key)),
        (2, av_packet(b"\x00" * 8, vfm=0)),          # audio channel ignored
        (1, av_packet(sps, fn=7)),
    ])
    got = []

    def sink(frame):
        got.append(frame)
        raise BrokenPipeError

    assert cloud_p2p.stream(session, CAM, sink) == "sink_closed"
    assert [f.data for f in got] == [sps]
    cmds = [c for c, _ in session.sent_commands(key)]
    assert cmds[:2] == [P.CMD_LOGIN, P.CMD_OPENVIDEO]


def test_open_video_enables_homebase_child_first():
    key = P.aes_key(P2P_PW)
    session = FakeSession([])
    cloud_p2p.open_video(session, dict(CAM, is_homebase_child=True, channel=1, camera_sn="SYNCAM"))
    (c1, o1), (c2, o2) = session.sent_commands(key)
    assert c1 == P.CMD_HOMEBASE_LIVE_ENABLE and o1["list"][0]["sn"] == "SYNCAM"
    assert c2 == P.CMD_OPENVIDEO
    _cmd, entype, body = P.parse_command_response(session.sent[1][1])
    assert entype == 0 and json.loads(body)["channel"] == 1


def test_connect_starts_requests_before_wake_and_closes_discovery():
    order = []

    class FakeDisc:
        error = None

        def __init__(self, *a, **k):
            order.append("init")

        def start(self):
            order.append("start")

        def mark_wake(self):
            order.append("mark")

        def wait(self):
            return ("192.168.1.20", 1)

        def take_session(self):
            return "session"

        def close(self):
            order.append("close")

    assert cloud_p2p.connect(CAM, wake=lambda cam: order.append("wake"),
                             discovery_cls=FakeDisc) == "session"
    assert order == ["init", "start", "wake", "mark", "close"]


def test_connect_raises_discovery_error_when_no_peer():
    class NoPeer:
        error = PpcsError("PPCS: direct peer not established")

        def __init__(self, *a, **k): pass
        def start(self): pass
        def mark_wake(self): pass
        def wait(self): return None
        def close(self): pass

    with pytest.raises(PpcsError, match="direct peer"):
        cloud_p2p.connect(CAM, wake=lambda cam: "skipped", discovery_cls=NoPeer)


def test_maybe_wake_skips_without_inputs_or_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud_p2p, "MQTT_FILE", tmp_path / "missing.json")
    assert cloud_p2p.maybe_wake(dict(CAM, wake_key="")) == "skipped"
    assert cloud_p2p.maybe_wake(CAM) == "skipped"


# --- wake -----------------------------------------------------------------
def test_wake_message_and_reply_correlation():
    msg = wake_message("SN1", "PID", "WK", "42", 123)
    assert msg["actionId"] == "WatchDevice" and msg["method"] == "AppAction"
    assert msg["expands"]["productId"] == "PID"
    assert msg["expands"]["sn"] == "SN1"
    assert msg["expands"]["wake_key"] == "WK"
    assert msg["expands"]["expire"] > 0
    assert wake_reply({"seq": "42", "actionId": "WatchDevice", "result": True}, "42", False) is True
    assert wake_reply({"seq": "42", "actionId": "WatchDevice", "result": True}, "42", True) is None
    assert wake_reply({"seq": "41", "actionId": "WatchDevice", "result": True}, "42", False) is None
    with pytest.raises(WakeError):
        wake_message("SN1", "", "WK", "1", 1)


def test_wants_tls():
    assert wants_tls({"port": 8883}) and not wants_tls({"port": 1883})
    assert not wants_tls({"port": 8883, "ssl": False}) and wants_tls({"port": 1883, "tls": "yes"})


# --- cloud discovery ------------------------------------------------------
def _device_list():
    return {"payload": {"device_list": [{
        "device_sn": "SYNSOLO0001", "device_name": "Garden", "device_model": "X1",
        "online_status": 1, "product_id": "synthetic-product",
        "device_extend": {"platform": {
            "p2p_password": P2P_PW, "device_did": "ABCD-12345-WXYZ",
            "service_string": "SVC-SECRET", "wake_key": "synthetic-wake-key"}},
        "device_info": {"lan": "192.168.1.20"},
    }]}}


def test_discover_cameras_carries_ppcs_fields_and_redacts_them(monkeypatch):
    c = BaseusCloud("a", "b")
    monkeypatch.setattr(c, "raw_device_list", _device_list)
    cam, = c.discover_cameras()
    assert (cam.service_string, cam.wake_key, cam.product_id) == (
        "SVC-SECRET", "synthetic-wake-key", "synthetic-product")
    red = json.dumps(cam.redacted())
    assert "SVC-SECRET" not in red and "synthetic-wake-key" not in red and P2P_PW not in red


def test_mqtt_settings_file_is_mode_600(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(orchestrator, "MQTT_FILE", tmp_path / "mqtt.json")
    monkeypatch.delenv("BASEUS_TRANSPORT", raising=False)

    class FakeCloud:
        def mqtt_config(self):
            return {"host": "mqtt.example.invalid", "password": "pw"}

    class Cam:
        wake_key = "wk"

    orchestrator._write_mqtt_file(FakeCloud(), [Cam()])
    path = tmp_path / "mqtt.json"
    assert json.loads(path.read_text())["host"] == "mqtt.example.invalid"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_mqtt_settings_not_fetched_for_lan_transport(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator, "MQTT_FILE", tmp_path / "mqtt.json")
    monkeypatch.setenv("BASEUS_TRANSPORT", "lan")

    class Boom:
        def mqtt_config(self):
            raise AssertionError("must not be called")

    class Cam:
        wake_key = "wk"

    orchestrator._write_mqtt_file(Boom(), [Cam()])
    assert not (tmp_path / "mqtt.json").exists()


# --- transport selection --------------------------------------------------
@pytest.mark.parametrize("mode,cam,monitor,expected", [
    ("auto", CAM, False, "auto"),
    ("cloud", CAM, False, "cloud"),
    ("lan", CAM, False, "lan"),
    ("cloud", dict(CAM, service_string=""), False, "lan"),
    ("auto", dict(CAM, device_did=""), False, "lan"),
    ("cloud", CAM, True, "lan"),
    ("bogus", CAM, False, "auto"),
])
def test_transport_for(monkeypatch, mode, cam, monitor, expected):
    monkeypatch.setattr(bridge, "TRANSPORT", mode)
    assert bridge._transport_for(cam, monitor) == expected


def test_auto_tries_lan_once_then_cloud(monkeypatch):
    import asyncio
    calls = []

    async def fake_find(cam, attempts):
        calls.append(("lan", attempts))
        return None

    monkeypatch.setattr(bridge, "TRANSPORT", "auto")
    monkeypatch.setattr(bridge, "_find_on_lan", fake_find)
    monkeypatch.setattr(cloud_p2p, "run",
                        lambda cam, *a, **k: calls.append(("cloud",)) or "sink_closed")
    asyncio.run(bridge._main(dict(CAM)))
    assert calls == [("lan", 1), ("cloud",)]


def test_lan_mode_keeps_original_retries_and_never_uses_cloud(monkeypatch):
    import asyncio
    calls = []

    async def fake_find(cam, attempts):
        calls.append(attempts)
        return None

    monkeypatch.setattr(bridge, "TRANSPORT", "lan")
    monkeypatch.setattr(bridge, "_find_on_lan", fake_find)
    monkeypatch.setattr(cloud_p2p, "run", lambda cam, *a, **k: pytest.fail("cloud used"))
    with pytest.raises(SystemExit, match="discovery failed"):
        asyncio.run(bridge._main(dict(CAM)))
    assert calls == [3]


def test_cloud_mode_skips_lan(monkeypatch):
    import asyncio
    monkeypatch.setattr(bridge, "TRANSPORT", "cloud")

    async def no_lan(cam, attempts):
        pytest.fail("LAN used")

    monkeypatch.setattr(bridge, "_find_on_lan", no_lan)

    def boom(cam, *a, **k):
        raise PpcsError("PPCS: direct peer not established")

    monkeypatch.setattr(cloud_p2p, "run", boom)
    with pytest.raises(SystemExit, match="cloud PPCS connect failed"):
        asyncio.run(bridge._main(dict(CAM)))


class _Reason:
    is_failure = False


class FakeMqtt:
    """Drives paho-style VERSION2 callbacks synchronously."""

    def __init__(self, answer=True):
        self.answer = answer
        self.published = []

    def username_pw_set(self, *_a):
        pass

    def tls_set(self, **_k):
        self.tls = True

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
        self.published.append(topic)
        msg = json.loads(payload)

        class M:
            retain = False
            payload = json.dumps({"seq": msg["seq"], "actionId": "WatchDevice",
                                  "result": self.answer}).encode()
        self.on_message(self, None, M())


MQTT = {"host": "mqtt.example.invalid", "port": 8883, "client_id": "c", "username": "u",
        "password": "p", "publish": "pub/topic", "subscribe": "sub/topic"}


def test_wake_camera_waits_for_correlated_reply():
    from baseus_bridge.wake import wake_camera
    fake = FakeMqtt()
    wake_camera(MQTT, "SN1", "PID", "WK", timeout=2, client_factory=lambda s: fake)
    assert fake.published == ["pub/topic"] and fake.tls


def test_wake_camera_rejected_and_bad_config():
    from baseus_bridge.wake import wake_camera
    with pytest.raises(WakeError, match="rejected"):
        wake_camera(MQTT, "SN1", "PID", "WK", timeout=2, client_factory=lambda s: FakeMqtt(False))
    with pytest.raises(WakeError, match="missing field"):
        wake_camera(dict(MQTT, username=""), "SN1", "PID", "WK", timeout=1)
    with pytest.raises(WakeError, match="not a URL"):
        wake_camera(dict(MQTT, host="mqtts://x"), "SN1", "PID", "WK", timeout=1)


def test_xm_login_over_real_udp_session():
    """End-to-end on the PPCS session class with a scripted socket."""
    from baseus_bridge.ppcs import UdpSession, ack_frame, data_frame, frame
    from tests.test_ppcs import Clock, FakeSock
    peer = ("192.168.1.20", 55555)
    key = P.aes_key(P2P_PW)
    sock = FakeSock([
        (frame(0xE0), peer),
        *[None] * 10,  # quiet until the login is on the wire
        (ack_frame(0, [0]), peer),
        (data_frame(0, 0, reply_frame(P.CMD_LOGIN, {"result": "ok"}, key)), peer),
    ])
    session = UdpSession(sock, peer, b"", did=CAM["device_did"], clock=Clock())
    assert cloud_p2p.xm_login(session, CAM, clock=session._clock) is True
    assert session.pending(0) == 0


# --- dual-lens on the cloud transport ---------------------------------------
def test_cloud_stream_feeds_hub_both_lenses_and_stops_when_idle():
    """Right-lens frames (command bit 0x4000) reach the hub sink as VideoFrames."""
    from baseus_bridge.demux import LEFT, RIGHT, LensDemux
    key = P.aes_key(P2P_PW)
    vps = b"\x00\x00\x00\x01\x40\x01" + b"\x0c" * 10     # HEVC VPS starts output
    left = P.build_av_packet(vps, fn=1, command=0x8000)
    right = P.build_av_packet(vps, fn=1, command=0x8000 | 0x4000)
    session = FakeSession([
        (0, reply_frame(P.CMD_LOGIN, {"result": "ok"}, key)),
        (1, left + right),
    ])
    demux = LensDemux()
    lenses = []

    def sink(frame):
        lenses.append(demux.push(frame))

    stop = {"n": 0}

    def idle():
        stop["n"] += 1
        return len(lenses) >= 2

    assert cloud_p2p.stream(session, CAM, sink, should_stop=idle) == "stopped"
    assert lenses == [LEFT, RIGHT]


def test_hub_main_passes_on_frame_and_idle_check_to_cloud(monkeypatch):
    import asyncio
    seen = {}

    def fake_run(cam, sink=None, *, should_stop=None):
        seen["sink"], seen["stop"] = sink, should_stop
        return "stopped"

    monkeypatch.setattr(bridge, "TRANSPORT", "cloud")
    monkeypatch.setattr(cloud_p2p, "run", fake_run)
    marker_sink, marker_stop = object(), object()
    asyncio.run(bridge._main(dict(CAM), on_frame=marker_sink, idle_check=marker_stop))
    assert seen == {"sink": marker_sink, "stop": marker_stop}


def test_action_message_keepalive_and_reboot_payloads():
    from baseus_bridge.wake import action_message, action_reply, keepalive_payload, reboot_payload
    msg = action_message("KeepAlive", "SN1", "PID", "WK", {"enabled": True}, "7")
    assert msg["actionId"] == "KeepAlive" and msg["method"] == "AppAction"
    assert msg["expands"]["sn"] == "SN1" and msg["expands"]["expire"] > 0
    assert keepalive_payload(1) == {"enabled": 1, "duration": 5}
    assert keepalive_payload(999) == {"enabled": 1, "duration": 100}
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
    assert fake.published[0]["payload"] == {"enabled": 1, "duration": 60}
    assert fake.published[1]["payload"] == {"action": 1}


def test_maybe_keepalive_and_reboot_use_mqtt_file(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud_p2p, "MQTT_FILE", tmp_path / "mqtt.json")
    assert cloud_p2p.maybe_keepalive(CAM) == "skipped"
    assert cloud_p2p.maybe_reboot(CAM) == "skipped"
    (tmp_path / "mqtt.json").write_text(json.dumps(MQTT))
    calls = []
    monkeypatch.setattr("baseus_bridge.wake.keepalive_camera",
                        lambda *a, **k: calls.append("ka") or True)
    monkeypatch.setattr("baseus_bridge.wake.wake_camera",
                        lambda *a, **k: calls.append("wk") or None)
    monkeypatch.setattr("baseus_bridge.wake.reboot_camera",
                        lambda *a, **k: calls.append(("rb", k.get("wait_reply"))) or True)
    assert cloud_p2p.maybe_keepalive(CAM) == "ok"
    assert cloud_p2p.maybe_reboot(CAM) == "ok"
    assert calls == ["ka", "wk", ("rb", True)]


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
    sps = b"\x00\x00\x00\x01\x27" + b"\x42" * 12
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
    sps = b"\x00\x00\x00\x01\x27" + b"\x42" * 12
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


def test_reboot_camera_can_wait_for_device_reply(monkeypatch):
    import baseus_bridge.wake as wake
    seen = {}

    def fake_send(*a, **k):
        seen.update(k)
        return True

    monkeypatch.setattr(wake, "send_action", fake_send)
    assert wake.reboot_camera(MQTT, "SN1", "PID", "WK", timeout=2,
                              wait_reply=True) is True
    assert seen["wait_reply"] is True


def test_maybe_reboot_retries_once_after_wake_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud_p2p, "MQTT_FILE", tmp_path / "mqtt.json")
    (tmp_path / "mqtt.json").write_text(json.dumps(MQTT))
    calls = []
    attempts = {"wake": 0}

    def fake_wake(*a, **k):
        attempts["wake"] += 1
        calls.append("wk")
        if attempts["wake"] == 1:
            raise RuntimeError("WatchDevice reply not confirmed")

    monkeypatch.setattr("baseus_bridge.wake.wake_camera", fake_wake)
    monkeypatch.setattr("baseus_bridge.wake.reboot_camera",
                        lambda *a, **k: calls.append(("rb", k.get("wait_reply"))) or True)
    assert cloud_p2p.maybe_reboot(CAM) == "ok"
    assert calls == ["wk", "wk", ("rb", True)]



def test_run_reconnects_with_fresh_session_after_stall(monkeypatch):
    events = []

    class FakeSess:
        def __init__(self, n):
            self.n = n

        def close(self):
            events.append(("close", self.n))

    sessions = [FakeSess(1), FakeSess(2)]

    def fake_connect(cam):
        events.append("connect")
        return sessions.pop(0)

    def fake_stream(session, cam, sink, *, should_stop=None,
                    stall_sec=None, max_stalls=3):
        events.append(("stream", session.n, stall_sec, max_stalls))
        return "stall" if session.n == 1 else "stopped"

    monkeypatch.setattr(cloud_p2p, "connect", fake_connect)
    monkeypatch.setattr(cloud_p2p, "stream", fake_stream)
    monkeypatch.setenv("BASEUS_STALL_SEC", "3")
    monkeypatch.setenv("BASEUS_RECONNECT_DELAY", "0")
    assert cloud_p2p.run(CAM, sink=lambda f: None,
                         should_stop=lambda: False) == "stopped"
    assert events == [
        "connect", ("stream", 1, 3.0, 1), ("close", 1),
        "connect", ("stream", 2, 3.0, 1), ("close", 2),
    ]


def test_run_does_not_connect_when_idle(monkeypatch):
    calls = []
    monkeypatch.setattr(cloud_p2p, "connect",
                        lambda cam: calls.append("connect"))
    assert cloud_p2p.run(CAM, sink=lambda f: None,
                         should_stop=lambda: True) == "stopped"
    assert calls == []


def test_run_stops_when_demand_ends_after_stall(monkeypatch):
    events = []
    state = {"stop": False}

    class FakeSess:
        def close(self):
            events.append("close")

    def fake_connect(cam):
        events.append("connect")
        return FakeSess()

    def fake_stream(session, cam, sink, **kwargs):
        state["stop"] = True
        return "stall"

    monkeypatch.setattr(cloud_p2p, "connect", fake_connect)
    monkeypatch.setattr(cloud_p2p, "stream", fake_stream)
    monkeypatch.setenv("BASEUS_RECONNECT_DELAY", "0")
    assert cloud_p2p.run(CAM, sink=lambda f: None,
                         should_stop=lambda: state["stop"]) == "stopped"
    assert events == ["connect", "close"]


def test_stream_can_return_after_one_stall():
    key = P.aes_key(P2P_PW)
    session = FakeSession([
        (0, reply_frame(P.CMD_LOGIN, {"result": "ok"}, key)),
    ])
    assert cloud_p2p.stream(session, CAM, lambda f: None,
                            keepalive=lambda: None,
                            stall_sec=0, max_stalls=1) == "stall"
    cmds = [c for c, _ in session.sent_commands(key)]
    assert cmds.count(P.CMD_OPENVIDEO) == 1
    assert cmds.count(P.CMD_CLOSEVIDEO) == 1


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
    sps = b"\x00\x00\x00\x01\x27" + b"\x42" * 12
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
