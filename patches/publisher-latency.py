"""Low-latency ffmpeg publisher settings for short camera bursts."""
import pathlib

p = pathlib.Path("baseus_bridge/bridge.py")
s = p.read_text()
old = '''        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "warning",
            "-fflags", "+genpts", "-analyzeduration", "3M", "-probesize", "3M",
            "-f", fmt, "-framerate", framerate, "-i", str(fifo),
            "-c:v", "copy", "-f", "rtsp", "-rtsp_transport", "tcp", url,
        ]
'''
new = '''        # Start publishing from the first keyframe instead of waiting for a
        # 3-second / 3 MB probe. Short camera bursts otherwise time out before
        # MediaMTX gets a publisher.
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "warning",
            "-fflags", "nobuffer+genpts", "-flags", "low_delay",
            "-fpsprobesize", "0",
            "-analyzeduration", "200000", "-probesize", "131072",
            "-f", fmt, "-framerate", framerate, "-i", str(fifo),
            "-c:v", "copy", "-muxdelay", "0", "-muxpreload", "0",
            "-f", "rtsp", "-rtsp_transport", "tcp", url,
        ]
'''
if new in s:
    print("publisher-latency: already applied")
    raise SystemExit(0)
if old not in s:
    raise SystemExit("publisher-latency: ffmpeg cmd anchor not found")
p.write_text(s.replace(old, new, 1))

test = pathlib.Path("tests/test_publisher.py")
test.write_text('''"""Publisher startup latency settings (no ffmpeg or cameras)."""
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
''')
print("publisher-latency: applied")
