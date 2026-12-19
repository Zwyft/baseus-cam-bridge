"""Do not reboot the camera automatically when P2P attempts fail.

Automatic reboots are off by default.  Set BASEUS_REBOOT_ON_FAIL=1 to restore
the old fallback.  A caller can still pass reboot=... explicitly.
"""
import pathlib

p = pathlib.Path("baseus_bridge/cloud_p2p.py")
s = p.read_text()
marker = "# no-auto-reboot"
if marker in s:
    print("no-auto-reboot: already applied")
    raise SystemExit(0)

old = '''def connect(cam: dict, *, wake=maybe_wake, discovery_cls=PpcsDiscovery,
            reboot=maybe_reboot, sleep=time.sleep):
    """Punch a few times; if P2P is stuck, reboot the camera and retry once."""
    attempts = max(1, int(os.environ.get("BASEUS_PPCS_ATTEMPTS", "3")))
    delay = max(0.0, float(os.environ.get("BASEUS_PPCS_RETRY_DELAY", "5")))
    last = None
    for retry in range(2):
        for attempt in range(1, attempts + 1):
            try:
                return _connect_once(cam, wake=wake, discovery_cls=discovery_cls)
            except PpcsError as exc:
                last = exc
                log(f"PPCS attempt {attempt}/{attempts} failed ({exc})")
                if attempt < attempts:
                    sleep(delay)
        if retry == 0 and reboot is not None and reboot(cam) == "ok":
            log(f"waiting {REBOOT_WAIT_SEC:.0f}s after camera reboot")
            sleep(REBOOT_WAIT_SEC)
            continue
        break
    raise last if last is not None else PpcsError("PPCS: no peer")
'''
new = '''def connect(cam: dict, *, wake=maybe_wake, discovery_cls=PpcsDiscovery,
            reboot=None, sleep=time.sleep):
    """Punch a few times; reboot only when enabled or passed explicitly."""
    attempts = max(1, int(os.environ.get("BASEUS_PPCS_ATTEMPTS", "3")))
    delay = max(0.0, float(os.environ.get("BASEUS_PPCS_RETRY_DELAY", "5")))
    # no-auto-reboot: automatic camera reboots must be opt-in.
    if reboot is None and os.environ.get("BASEUS_REBOOT_ON_FAIL", "0") == "1":
        reboot = maybe_reboot
    last = None
    for retry in range(2 if reboot is not None else 1):
        for attempt in range(1, attempts + 1):
            try:
                return _connect_once(cam, wake=wake, discovery_cls=discovery_cls)
            except PpcsError as exc:
                last = exc
                log(f"PPCS attempt {attempt}/{attempts} failed ({exc})")
                if attempt < attempts:
                    sleep(delay)
        if retry == 0 and reboot is not None and reboot(cam) == "ok":
            log(f"waiting {REBOOT_WAIT_SEC:.0f}s after camera reboot")
            sleep(REBOOT_WAIT_SEC)
            continue
        break
    raise last if last is not None else PpcsError("PPCS: no peer")
'''
if old not in s:
    raise SystemExit("no-auto-reboot: connect anchor not found")
p.write_text(s.replace(old, new, 1))
print("no-auto-reboot: applied")
