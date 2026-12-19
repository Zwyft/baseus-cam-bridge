"""Use the official app's MQTT action envelope and keep-alive payload.

The iPad capture sends ``method: AppAction`` with ``expands.expire`` and a
numeric ``enabled: 1`` KeepAlive payload.  With the old ``method: Action``
action the camera sometimes confirms the broker action but does not join its
P2P rendezvous, which makes the hub fall back to a long reboot recovery or
never connect at all.  Also send a pre-wake KeepAlive so the battery camera
stays awake during discovery, as the official app does.
"""
import pathlib

# --- wake.py ---------------------------------------------------------------
p = pathlib.Path("baseus_bridge/wake.py")
s = p.read_text()
marker = "# appaction-wake"
if marker in s:
    print("appaction-wake: already applied")
    raise SystemExit(0)

if "\nimport time\n" not in s:
    s = s.replace("import threading\n", "import threading\nimport time\n", 1)

old = '''    return {
        "method": "Action",
        "actionId": action_id,
        "expands": {"productId": product_id, "sn": sn, "wake_key": wake_key},
        "payload": payload,
        "seq": str(seq),
    }
'''
new = '''    # appaction-wake: match the app's AppAction envelope and expiry.
    return {
        "method": "AppAction",
        "actionId": action_id,
        "expands": {
            "productId": product_id,
            "sn": sn,
            "expire": int((time.time() + 120) * 1000),
            "wake_key": wake_key,
        },
        "payload": payload,
        "seq": str(seq),
    }
'''
if old not in s:
    raise SystemExit("appaction-wake: action_message anchor not found")
s = s.replace(old, new, 1)

old = '''    return {"enabled": True, "duration": max(5, min(100, seconds))}
'''
new = '''    # The app sends an integer flag, not a JSON boolean.
    return {"enabled": 1, "duration": max(5, min(100, seconds))}
'''
if old not in s:
    raise SystemExit("appaction-wake: keepalive payload anchor not found")
s = s.replace(old, new, 1)
p.write_text(s)

# --- cloud_p2p.py: send a KeepAlive before WatchDevice ---------------------
p = pathlib.Path("baseus_bridge/cloud_p2p.py")
s = p.read_text()
old = '''    disc.start()
    try:
        wake(cam)
        disc.mark_wake()
'''
new = '''    disc.start()
    try:
        # appaction-wake: keep the camera awake while the hole punch runs.
        if KEEPALIVE_SEC > 0:
            try:
                maybe_keepalive(cam)
            except Exception:
                pass
        wake(cam)
        disc.mark_wake()
'''
if old not in s:
    raise SystemExit("appaction-wake: connect anchor not found")
s = s.replace(old, new, 1)
p.write_text(s)

# --- tests -----------------------------------------------------------------
p = pathlib.Path("tests/test_cloud_p2p.py")
s = p.read_text()
old = '''    assert msg["actionId"] == "WatchDevice" and msg["expands"] == {
        "productId": "PID", "sn": "SN1", "wake_key": "WK"}
'''
new = '''    assert msg["actionId"] == "WatchDevice" and msg["method"] == "AppAction"
    assert msg["expands"]["productId"] == "PID"
    assert msg["expands"]["sn"] == "SN1"
    assert msg["expands"]["wake_key"] == "WK"
    assert msg["expands"]["expire"] > 0
'''
if old not in s:
    raise SystemExit("appaction-wake: test expands anchor not found")
s = s.replace(old, new, 1)
s = s.replace('{"enabled": True, "duration": 5}', '{"enabled": 1, "duration": 5}')
s = s.replace('{"enabled": True, "duration": 100}', '{"enabled": 1, "duration": 100}')
s = s.replace('{"enabled": True, "duration": 60}', '{"enabled": 1, "duration": 60}')
s = s.replace(
    '    assert msg["actionId"] == "KeepAlive" and msg["expands"]["sn"] == "SN1"\n',
    '    assert msg["actionId"] == "KeepAlive" and msg["method"] == "AppAction"\n'
    '    assert msg["expands"]["sn"] == "SN1" and msg["expands"]["expire"] > 0\n',
    1,
)
p.write_text(s)
print("appaction-wake: applied")
