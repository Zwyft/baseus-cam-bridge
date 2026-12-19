"""Clean stale hub state and stop hubs cleanly.

- _pid_alive treats zombies as dead, so stale demand markers are removed.
- hub_pid uses the hub lease (session_held) instead of parsing /proc cmdline.
  A dead hub releases the lease, so its stale PID file is removed safely.
- clear_stream_state clears ready flags and codec hint.  The hub calls it
  after taking the lease and on exit.  FIFOs are reused, not deleted.
- SIGTERM/SIGINT set a stop flag; idle_check asks cloud_p2p.run to stop, then
  the hub's normal cleanup runs.
"""
import pathlib

p = pathlib.Path("baseus_bridge/lens_session.py")
s = p.read_text()
marker = "# hub-state"
if marker in s:
    print("hub-state: already applied")
    raise SystemExit(0)

old = '''def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
'''
new = '''def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    except OSError:
        return False
    # hub-state: a zombie still accepts signal 0 but cannot serve a stream.
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
        state = raw.rsplit(")", 1)[1].split()[0]
        if state in ("Z", "X", "x"):
            return False
    except (OSError, IndexError):
        pass
    return True
'''
if old not in s:
    raise SystemExit("hub-state: pid_alive anchor not found")
s = s.replace(old, new, 1)

old = '''def hub_pid(slug: str) -> int | None:
    try:
        pid = int(hub_pid_path(slug).read_text().strip())
    except (OSError, ValueError):
        return None
    if _pid_alive(pid):
        return pid
    try:
        hub_pid_path(slug).unlink()
    except OSError:
        pass
    return None
'''
new = '''def clear_stream_state(slug: str) -> None:
    """Clear ready flags and codec hint before or after a hub run."""
    clear_ready(slug)
    try:
        codec_path(slug).unlink()
    except OSError:
        pass


def hub_pid(slug: str) -> int | None:
    if session_held(slug):
        try:
            return int(hub_pid_path(slug).read_text().strip())
        except (OSError, ValueError):
            return None
    # hub-state: no live hub holds the lease; remove its stale PID file.
    try:
        hub_pid_path(slug).unlink()
    except OSError:
        pass
    return None
'''
if old not in s:
    raise SystemExit("hub-state: hub_pid anchor not found")
s = s.replace(old, new, 1)
p.write_text(s)

p = pathlib.Path("baseus_bridge/bridge.py")
s = p.read_text()
if marker in s:
    print("hub-state: already applied")
    raise SystemExit(0)

old = '''    if not S.acquire_lease(slug, timeout=3.0):
        log(f"[hub] lease busy slug={slug}; exiting")
        return
    S.write_hub_pid(slug)
    S.ensure_fifos(slug)
'''
new = '''    if not S.acquire_lease(slug, timeout=3.0):
        log(f"[hub] lease busy slug={slug}; exiting")
        return
    # hub-state: clear old output state only after holding the lease.
    S.clear_stream_state(slug)
    S.write_hub_pid(slug)
    S.ensure_fifos(slug)

    stop_requested = False

    # hub-state: SIGTERM/SIGINT ask the stream loop to stop, then cleanup runs.
    # Raising KeyboardInterrupt inside asyncio.run hangs while to_thread is in
    # cloud_p2p.run, so only set a flag here.
    import signal

    def stop_hub(signum, frame):
        nonlocal stop_requested
        stop_requested = True

    try:
        signal.signal(signal.SIGTERM, stop_hub)
        signal.signal(signal.SIGINT, stop_hub)
    except (ValueError, OSError):
        pass
'''
if old not in s:
    raise SystemExit("hub-state: run_hub start anchor not found")
s = s.replace(old, new, 1)

old = '''    def idle_check():
        nonlocal last_demand
        if S.demand_pending(slug):
            last_demand = time.monotonic()
            return False
        return (time.monotonic() - last_demand) >= close_after
'''
new = '''    def idle_check():
        nonlocal last_demand
        if stop_requested:
            return True
        if S.demand_pending(slug):
            last_demand = time.monotonic()
            return False
        return (time.monotonic() - last_demand) >= close_after
'''
if old not in s:
    raise SystemExit("hub-state: idle_check anchor not found")
s = s.replace(old, new, 1)

old = '''    finally:
        for pump in pumps.values():
            pump.close()
        S.clear_ready(slug)
        S.clear_hub_pid(slug)
        S.release_lease(slug)
        log(f"[hub] stopped slug={slug}")
'''
new = '''    finally:
        for pump in pumps.values():
            pump.close()
        S.clear_stream_state(slug)
        S.clear_hub_pid(slug)
        S.release_lease(slug)
        log(f"[hub] stopped slug={slug}")
'''
if old not in s:
    raise SystemExit("hub-state: run_hub finally anchor not found")
s = s.replace(old, new, 1)
p.write_text(s)
print("hub-state: applied")
