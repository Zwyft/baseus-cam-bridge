"""Do not block the hub's P2P receive loop while decoding a still frame.

``cache_from_live`` runs ffmpeg synchronously.  The hub called it from the
UDP receive callback at the first keyframe, so for the whole decode the hub
sent no DRW ACKs and read no packets.  A short camera burst fell into that
gap and the camera stopped sending.  Decode stills on a single daemon worker
and drop any overlapping request instead.
"""
import pathlib

p = pathlib.Path("baseus_bridge/bridge.py")
s = p.read_text()
marker = "# async-still"
if marker in s:
    print("async-still: already applied")
    raise SystemExit(0)

old = '''    demux = LensDemux(log=log)
    started: set[str] = set()
'''
new = '''    demux = LensDemux(log=log)
    started: set[str] = set()
    # async-still: keep the receive/ACK loop free while ffmpeg decodes a still.
    import threading
    still_lock = threading.Lock()
    still_busy = False

    def cache_still_async(path_slug: str, data: bytes) -> None:
        nonlocal still_busy
        with still_lock:
            if still_busy:
                return
            still_busy = True

        def work() -> None:
            nonlocal still_busy
            try:
                cache_from_live(path_slug, data, log=log)
            except Exception as exc:
                log(f"still cache failed: {type(exc).__name__}")
            finally:
                with still_lock:
                    still_busy = False

        threading.Thread(target=work, name="still-cache", daemon=True).start()
'''
if old not in s:
    raise SystemExit("async-still: run_hub anchor not found")
s = s.replace(old, new, 1)

old = '''        cache_from_live(path_for_lens(slug, lens), frame.data, log=log)
'''
new = '''        cache_still_async(path_for_lens(slug, lens), frame.data)
'''
if old not in s:
    raise SystemExit("async-still: cache call anchor not found")
s = s.replace(old, new, 1)
p.write_text(s)
print("async-still: applied")
