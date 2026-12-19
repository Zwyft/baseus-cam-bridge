"""Replay cache survives hub restarts (no cameras or ffmpeg)."""
from __future__ import annotations

import os
import time

from baseus_bridge import lens_session as S

HEVC_IDR = (b"\x00\x00\x00\x01\x40\x01\x0c" + b"\x00\x00\x00\x01\x42\x01\x01"
            + b"\x00\x00\x00\x01\x44\x01\xc1" + b"\x00\x00\x00\x01\x26\x01" + b"I" * 32)
P_FRAME = b"\x00\x00\x00\x01\x02\x01" + b"p" * 16


def _read_fifo(path, want, timeout=2.0):
    fd = os.open(str(path), os.O_RDONLY | os.O_NONBLOCK)
    buf = b""
    deadline = time.monotonic() + timeout
    try:
        while len(buf) < want and time.monotonic() < deadline:
            try:
                chunk = os.read(fd, 65536)
            except BlockingIOError:
                chunk = b""
            if chunk:
                buf += chunk
            else:
                time.sleep(0.02)
        return buf
    finally:
        os.close(fd)


def test_replay_cache_roundtrip_and_fast_replay(tmp_path, monkeypatch):
    monkeypatch.setenv("BASEUS_RUNTIME_DIR", str(tmp_path))
    pump = S.FifoPump("cam-a", "left")
    pump.set_bootstrap(HEVC_IDR, codec="hevc")
    pump.push(P_FRAME)
    pump.close()

    assert S.replay_cache_path("cam-a", "left").exists()
    restored = S.FifoPump("cam-a", "left")
    try:
        assert restored.restore_cached() is True
        assert restored.codec == "hevc"
        want = len(HEVC_IDR) + len(P_FRAME)
        buf = _read_fifo(S.fifo_path("cam-a", "left"), want * 2)
        assert buf.startswith(HEVC_IDR + P_FRAME)
        assert len(buf) >= want * 2, "cached burst must replay without the camera"
    finally:
        restored.close()


def test_replay_cache_rejects_stale_or_bad_file(tmp_path, monkeypatch):
    monkeypatch.setenv("BASEUS_RUNTIME_DIR", str(tmp_path))
    path = S.replay_cache_path("cam-b", "left")
    path.write_bytes(b"not a replay file")
    pump = S.FifoPump("cam-b", "left")
    try:
        assert pump.restore_cached() is False
        assert not path.exists()
        pump.set_bootstrap(HEVC_IDR, codec="hevc")
    finally:
        pump.close()
    monkeypatch.setenv("BASEUS_REPLAY_CACHE_MAX_AGE", "0")
    stale = S.FifoPump("cam-b", "left")
    try:
        assert stale.restore_cached() is False
        assert not S.replay_cache_path("cam-b", "left").exists()
    finally:
        stale.close()
