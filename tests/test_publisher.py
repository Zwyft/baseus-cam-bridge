"""Publisher startup latency settings (no ffmpeg or cameras)."""
from __future__ import annotations

from baseus_bridge import bridge
from baseus_bridge import lens_session as S


def test_run_publish_uses_low_latency_ffmpeg(monkeypatch):
    seen = {}
    monkeypatch.setattr(S, "mark_demand", lambda *a, **k: None)
    monkeypatch.setattr(S, "clear_demand", lambda *a, **k: None)
    monkeypatch.setattr(bridge, "ensure_hub", lambda cam: True)
    monkeypatch.setattr(S, "wait_until", lambda *a, **k: True)
    monkeypatch.setattr(S, "get_codec", lambda slug: "hevc")
    monkeypatch.setattr(S, "is_ready", lambda *a, **k: True)
    monkeypatch.setattr(S, "fifo_path", lambda slug, lens: f"/tmp/{slug}.{lens}.fifo")

    class Done:
        returncode = 0

    def fake_run(cmd, *a, **k):
        seen["cmd"] = list(cmd)
        return Done()

    monkeypatch.setattr("subprocess.run", fake_run)
    assert bridge.run_publish("cam-a", {"slug": "cam-a"}) == 0
    cmd = seen["cmd"]
    assert cmd[cmd.index("-analyzeduration") + 1] == "200000"
    assert cmd[cmd.index("-probesize") + 1] == "131072"
    assert cmd[cmd.index("-fpsprobesize") + 1] == "0"
    assert "nobuffer" in cmd[cmd.index("-fflags") + 1]
    assert cmd[cmd.index("-muxdelay") + 1] == "0"
    assert cmd[cmd.index("-muxpreload") + 1] == "0"
    assert "3M" not in cmd
    assert cmd[-1].endswith("/cam-a")
