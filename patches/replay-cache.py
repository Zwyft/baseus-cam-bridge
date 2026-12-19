"""Cache the newest video burst on disk so a new hub shows video at once.

The camera answers P2P slowly after a hub closes.  The hub already keeps the
last burst in memory (FifoPump) and replays it while the camera is silent, but
that memory disappears when the hub exits.  Save the burst under
``<slug>.<lens>.replay`` and load it in the next hub as soon as it takes the
lease.  The publisher starts immediately from the cached burst; the hub keeps
trying P2P in the background and replaces the cache when live frames arrive.
"""
import pathlib

p = pathlib.Path("baseus_bridge/lens_session.py")
s = p.read_text()
marker = "# replay-cache"
if marker in s:
    print("replay-cache: already applied")
    raise SystemExit(0)

old = '''def get_bootstrap(slug: str, lens: str) -> bytes:
    try:
        return bootstrap_path(slug, lens).read_bytes()
    except OSError:
        return b""


class FifoPump:
'''
new = '''def get_bootstrap(slug: str, lens: str) -> bytes:
    try:
        return bootstrap_path(slug, lens).read_bytes()
    except OSError:
        return b""


# replay-cache: newest burst for fast cold starts
def replay_cache_path(slug: str, lens: str) -> Path:
    return runtime_dir() / f"{safe_slug(slug)}.{_lens_name(lens)}.replay"


class FifoPump:
'''
if old not in s:
    raise SystemExit("replay-cache: helper anchor not found")
s = s.replace(old, new, 1)

old = '''        try:
            self.framerate = max(1.0, float(os.environ.get("BASEUS_FRAMERATE", "25") or 25))
        except ValueError:
            self.framerate = 25.0

    def start(self) -> None:
'''
new = '''        try:
            self.framerate = max(1.0, float(os.environ.get("BASEUS_FRAMERATE", "25") or 25))
        except ValueError:
            self.framerate = 25.0
        self.codec = ""
        self.cache_age = 0.0
        self._last_persist = 0.0

    def start(self) -> None:
'''
if old not in s:
    raise SystemExit("replay-cache: init anchor not found")
s = s.replace(old, new, 1)

old = '''    def set_bootstrap(self, data: bytes) -> None:
        """Record a parameter-set/IDR frame and send it in stream order."""
        if not data:
            return
        set_bootstrap(self.slug, self.lens, data)
        with self._cv:
            self._last_live = time.monotonic()
            self._bootstrap = data
            self._gop = []
            self._gop_bytes = 0
            self._enqueue(data)
        self.start()

    def push(self, data: bytes) -> None:
        if not data:
            return
        with self._cv:
            self._last_live = time.monotonic()
            if self._bootstrap:
                if (len(self._gop) < self.MAX_GOP_FRAMES
                        and self._gop_bytes + len(data) <= self.MAX_GOP_BYTES):
                    self._gop.append(data)
                    self._gop_bytes += len(data)
                # else: very long GOP; a late reader resyncs at the next IDR
            self._enqueue(data)
        self.start()
'''
new = '''    def set_bootstrap(self, data: bytes, codec: str | None = None) -> None:
        """Record a parameter-set/IDR frame and send it in stream order."""
        if not data:
            return
        if codec:
            self.codec = codec
        set_bootstrap(self.slug, self.lens, data)
        with self._cv:
            self._last_live = time.monotonic()
            self._bootstrap = data
            self._gop = []
            self._gop_bytes = 0
            self._enqueue(data)
            blob = self._replay_blob_locked()
            self._last_persist = time.monotonic()
        self._write_replay(blob)
        self.start()

    def push(self, data: bytes) -> None:
        if not data:
            return
        blob = None
        with self._cv:
            self._last_live = time.monotonic()
            if self._bootstrap:
                if (len(self._gop) < self.MAX_GOP_FRAMES
                        and self._gop_bytes + len(data) <= self.MAX_GOP_BYTES):
                    self._gop.append(data)
                    self._gop_bytes += len(data)
                # else: very long GOP; a late reader resyncs at the next IDR
            self._enqueue(data)
            now = time.monotonic()
            # replay-cache: save short bursts fully, throttle a very long GOP
            if self._bootstrap and (len(self._gop) <= 48
                                    or now - self._last_persist >= 0.25):
                blob = self._replay_blob_locked()
                self._last_persist = now
        if blob is not None:
            self._write_replay(blob)
        self.start()
'''
if old not in s:
    raise SystemExit("replay-cache: set_bootstrap/push anchor not found")
s = s.replace(old, new, 1)

old = '''    def close(self) -> None:
        with self._cv:
            self._stop = True
            self._cv.notify()
        if self._thread is not None:
            self._thread.join(timeout=2)
'''
new = '''    def _replay_blob_locked(self) -> bytes | None:
        if not self._bootstrap:
            return None
        codec = self.codec if self.codec in ("hevc", "h264") else "hevc"
        parts = [f"BRS1 {codec}\\n".encode()]
        for item in [self._bootstrap] + self._gop:
            if item:
                parts.append(len(item).to_bytes(4, "big"))
                parts.append(item)
        return b"".join(parts)

    def _write_replay(self, blob: bytes | None) -> None:
        if not blob:
            return
        path = replay_cache_path(self.slug, self.lens)
        tmp = path.with_name(path.name + ".tmp")
        try:
            tmp.write_bytes(blob)
            os.chmod(tmp, 0o600)
            tmp.replace(path)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass

    def restore_cached(self) -> bool:
        """Load the last burst from disk so a new reader sees video at once."""
        try:
            max_age = float(os.environ.get("BASEUS_REPLAY_CACHE_MAX_AGE", "1800") or 0)
        except ValueError:
            max_age = 1800.0
        path = replay_cache_path(self.slug, self.lens)
        try:
            st = path.stat()
            if max_age <= 0 or time.time() - st.st_mtime > max_age:
                path.unlink()
                return False
            raw = path.read_bytes()
        except OSError:
            return False
        try:
            nl = raw.index(b"\\n")
            header = raw[:nl].decode("ascii", "replace").split()
            if len(header) != 2 or header[0] != "BRS1" or header[1] not in ("hevc", "h264"):
                raise ValueError
            codec = header[1]
            off = nl + 1
            frames = []
            while off + 4 <= len(raw):
                n = int.from_bytes(raw[off:off + 4], "big")
                off += 4
                if n <= 0 or off + n > len(raw):
                    raise ValueError
                frames.append(raw[off:off + n])
                off += n
            if off != len(raw) or not frames or len(frames) > self.MAX_GOP_FRAMES + 1:
                raise ValueError
        except (ValueError, UnicodeDecodeError):
            try:
                path.unlink()
            except OSError:
                pass
            return False
        bootstrap, gop = frames[0], frames[1:]
        total = sum(len(item) for item in gop)
        if total > self.MAX_GOP_BYTES:
            return False
        with self._cv:
            self._bootstrap = bootstrap
            self._gop = gop
            self._gop_bytes = total
            self.codec = codec
            # Replay at once when the publisher opens the FIFO.
            self._last_live = time.monotonic() - max(self.loop_after, 0.0) - 1.0
        self.cache_age = max(0.0, time.time() - st.st_mtime)
        self.start()
        return True

    def close(self) -> None:
        with self._cv:
            blob = self._replay_blob_locked()
            self._stop = True
            self._cv.notify()
        self._write_replay(blob)
        if self._thread is not None:
            self._thread.join(timeout=2)
'''
if old not in s:
    raise SystemExit("replay-cache: close anchor not found")
s = s.replace(old, new, 1)
p.write_text(s)

p = pathlib.Path("baseus_bridge/bridge.py")
s = p.read_text()
if marker in s:
    print("replay-cache: already applied")
    raise SystemExit(0)

old = '''    # hub-state: clear old output state only after holding the lease.
    S.clear_stream_state(slug)
    S.write_hub_pid(slug)
    S.ensure_fifos(slug)
'''
new = '''    # hub-state: clear old output state only after holding the lease.
    S.clear_stream_state(slug)
    S.ensure_fifos(slug)
    # replay-cache: drop any old PID before the slow/restore part of startup.
    try:
        S.hub_pid_path(slug).unlink()
    except OSError:
        pass
'''
if old not in s:
    raise SystemExit("replay-cache: run_hub start anchor not found")
s = s.replace(old, new, 1)

old = '''    pumps = {LEFT: S.FifoPump(slug, LEFT, log=log), RIGHT: S.FifoPump(slug, RIGHT, log=log)}
    demux = LensDemux(log=log)
'''
new = '''    pumps = {LEFT: S.FifoPump(slug, LEFT, log=log), RIGHT: S.FifoPump(slug, RIGHT, log=log)}
    # replay-cache: serve the last burst at once while P2P connects.
    restored = [lens for lens, pump in pumps.items() if pump.restore_cached()]
    if restored:
        cached_codec = next((p.codec for lens, p in pumps.items()
                             if lens in restored and p.codec), "")
        if cached_codec:
            S.set_codec(slug, cached_codec)
        for lens in restored:
            S.set_ready(slug, lens)
        age = min(getattr(pumps[lens], "cache_age", 0.0) for lens in restored)
        log(f"[hub] cached replay loaded slug={slug} "
            f"lenses={','.join(restored)} age={age:.0f}s")
    S.write_hub_pid(slug)
    demux = LensDemux(log=log)
'''
if old not in s:
    raise SystemExit("replay-cache: pumps anchor not found")
s = s.replace(old, new, 1)

old = '''        if annexb_has_parameter_set(frame.data):
            pump.set_bootstrap(frame.data)
            S.set_ready(slug, lens)
'''
new = '''        if annexb_has_parameter_set(frame.data):
            pump.set_bootstrap(frame.data, codec=hint)
            S.set_ready(slug, lens)
'''
if old not in s:
    raise SystemExit("replay-cache: on_frame anchor not found")
s = s.replace(old, new, 1)
p.write_text(s)

test = pathlib.Path("tests/test_replay_cache.py")
test.write_text('''"""Replay cache survives hub restarts (no cameras or ffmpeg)."""
from __future__ import annotations

import os
import time

from baseus_bridge import lens_session as S

HEVC_IDR = (b"\\x00\\x00\\x00\\x01\\x40\\x01\\x0c" + b"\\x00\\x00\\x00\\x01\\x42\\x01\\x01"
            + b"\\x00\\x00\\x00\\x01\\x44\\x01\\xc1" + b"\\x00\\x00\\x00\\x01\\x26\\x01" + b"I" * 32)
P_FRAME = b"\\x00\\x00\\x00\\x01\\x02\\x01" + b"p" * 16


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
''')
print("replay-cache: applied")
