"""Retry the direct-link punch before giving up.

A battery camera often refuses the first rendezvous, then answers on a later
one. The original code makes a single attempt and raises.
"""
import pathlib

p = pathlib.Path("baseus_bridge/cloud_p2p.py")
s = p.read_text()
if "_connect_once" in s:
    print("punch retry: already applied")
    raise SystemExit(0)

old_head = ('def connect(cam: dict, *, wake=maybe_wake, discovery_cls=PpcsDiscovery):\n'
            '    """Hello before wake, then wait for the punched peer. Returns a UdpSession."""\n')
new_head = ('def _connect_once(cam: dict, *, wake=maybe_wake, discovery_cls=PpcsDiscovery):\n'
            '    """One rendezvous attempt. Returns a UdpSession or raises PpcsError."""\n')
if old_head not in s:
    raise SystemExit("connect() header not found")
s = s.replace(old_head, new_head, 1)

wrapper = '''

def connect(cam: dict, *, wake=maybe_wake, discovery_cls=PpcsDiscovery):
    """Punch a few times before giving up: the first try is often refused."""
    import os as _os
    attempts = max(1, int(_os.environ.get("BASEUS_PPCS_ATTEMPTS", "3")))
    delay = max(0.0, float(_os.environ.get("BASEUS_PPCS_RETRY_DELAY", "5")))
    last = None
    for attempt in range(1, attempts + 1):
        try:
            return _connect_once(cam, wake=wake, discovery_cls=discovery_cls)
        except PpcsError as exc:
            last = exc
            log(f"PPCS attempt {attempt}/{attempts} failed ({exc})")
            if attempt < attempts:
                time.sleep(delay)
    raise last if last is not None else PpcsError("PPCS: no peer")

'''
marker = "\n\ndef _send_cmd("
if marker not in s:
    raise SystemExit("insert point not found")
s = s.replace(marker, wrapper + marker, 1)
p.write_text(s)
print("punch retry: applied")
