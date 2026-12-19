"""Tests for the fresh-session reconnect loop after a camera video stall."""
import pathlib

p = pathlib.Path("tests/test_cloud_p2p.py")
s = p.read_text()
marker = "def test_run_reconnects_with_fresh_session_after_stall"
if marker not in s:
    s += '''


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
'''
    p.write_text(s)
print("tests-reconnect: applied")
