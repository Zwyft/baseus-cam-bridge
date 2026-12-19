"""Keep the MediaMTX publisher fed when the camera stops sending.

Both this bridge and the official iPad app receive only a short burst (about
0.6 s) from the X1 Pro per P2P session; the camera then goes silent for
several seconds and resets P2P.  MediaMTX kills a publisher after 20 s
without packets, and the dashboard viewer freezes as soon as the FIFO stops.

While no live frame has arrived for ``BASEUS_LOOP_AFTER`` seconds (default
1.0, 0 disables), replay the newest burst (IDR + its frames) at the configured
framerate.  As soon as a live frame arrives the loop stops and the new burst
takes over.  The dashboard therefore shows the latest view as a short loop,
and updates whenever the bridge gets a fresh burst from the camera.
"""
import pathlib

p = pathlib.Path("baseus_bridge/lens_session.py")
s = p.read_text()
marker = "# live-loop"
if marker in s:
    print("live-loop: already applied")
    raise SystemExit(0)

old = '''        self._cv = threading.Condition()
        self._stop = False
        self._thread = None
        self.readers = 0  # publishers served so far (diagnostics/tests)
'''
new = '''        self._cv = threading.Condition()
        self._stop = False
        self._thread = None
        self.readers = 0  # publishers served so far (diagnostics/tests)
        # live-loop: replay the latest burst while the camera is silent
        self._last_live = time.monotonic()
        try:
            self.loop_after = float(os.environ.get("BASEUS_LOOP_AFTER", "1.0") or 0)
        except ValueError:
            self.loop_after = 1.0
        try:
            self.framerate = max(1.0, float(os.environ.get("BASEUS_FRAMERATE", "25") or 25))
        except ValueError:
            self.framerate = 25.0
'''
if old not in s:
    raise SystemExit("live-loop: init anchor not found")
s = s.replace(old, new, 1)

old = '''        with self._cv:
            self._bootstrap = data
            self._gop = []
            self._gop_bytes = 0
            self._enqueue(data)
'''
new = '''        with self._cv:
            self._last_live = time.monotonic()
            self._bootstrap = data
            self._gop = []
            self._gop_bytes = 0
            self._enqueue(data)
'''
if old not in s:
    raise SystemExit("live-loop: bootstrap anchor not found")
s = s.replace(old, new, 1)

old = '''        with self._cv:
            if self._bootstrap:
                if (len(self._gop) < self.MAX_GOP_FRAMES
'''
new = '''        with self._cv:
            self._last_live = time.monotonic()
            if self._bootstrap:
                if (len(self._gop) < self.MAX_GOP_FRAMES
'''
if old not in s:
    raise SystemExit("live-loop: push anchor not found")
s = s.replace(old, new, 1)

old = '''            while ok:
                with self._cv:
                    while not self._stop and not self._q:
                        self._cv.wait(timeout=0.5)
                    if self._stop:
                        break
                    chunk = self._q.pop(0)
                ok = self._write_all(fd, chunk)
'''
new = '''            while ok:
                chunk = None
                replay: list[bytes] = []
                with self._cv:
                    while not self._stop and not self._q:
                        idle = time.monotonic() - self._last_live
                        if (self.loop_after > 0 and idle >= self.loop_after
                                and self._bootstrap):
                            replay = [self._bootstrap] + list(self._gop)
                            break
                        self._cv.wait(timeout=0.05)
                    if self._stop:
                        break
                    if self._q:
                        chunk = self._q.pop(0)
                if chunk is not None:
                    ok = self._write_all(fd, chunk)
                    continue
                if not replay:
                    continue
                # camera silent: replay the newest burst at the stream rate
                for item in replay:
                    with self._cv:
                        if self._stop or self._q:
                            break
                    if not self._write_all(fd, item):
                        ok = False
                        break
                    time.sleep(1.0 / self.framerate)
'''
if old not in s:
    raise SystemExit("live-loop: run loop anchor not found")
s = s.replace(old, new, 1)

p.write_text(s)
print("live-loop: applied")
