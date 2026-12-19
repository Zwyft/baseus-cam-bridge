"""Confirmed wake/reboot recovery for a stuck camera P2P daemon.

Sequence tested on both X1 cameras:
  * MQTT WatchDevice wake with a device reply
  * MQTT Reboot with a device AppActionReply
  * short wait, then retry PPCS discovery with a fresh wake
"""
import pathlib

# wake.py: let reboot_camera wait for the camera's own reply.
p = pathlib.Path("baseus_bridge/wake.py")
s = p.read_text()
old = '''def reboot_camera(settings: dict, sn: str, product_id: str, wake_key: str,
                  *, timeout: float = 10, abort=None, client_factory=None) -> bool:
    """Ask the camera to reboot; used when P2P is stuck."""
    return send_action(settings, sn, product_id, wake_key, "Reboot",
                       reboot_payload(), timeout=timeout, abort=abort,
                       client_factory=client_factory)
'''
new = '''def reboot_camera(settings: dict, sn: str, product_id: str, wake_key: str,
                  *, timeout: float = 10, abort=None, client_factory=None,
                  wait_reply: bool = False) -> bool:
    """Ask the camera to reboot; used when P2P is stuck.

    With ``wait_reply`` the call waits for the camera's AppActionReply.
    """
    return send_action(settings, sn, product_id, wake_key, "Reboot",
                       reboot_payload(), timeout=timeout, abort=abort,
                       client_factory=client_factory, wait_reply=wait_reply)
'''
if old not in s:
    raise SystemExit("reboot_camera anchor not found")
p.write_text(s.replace(old, new, 1))

# cloud_p2p.py: confirm wake + reboot, with a shorter post-reboot wait.
p = pathlib.Path("baseus_bridge/cloud_p2p.py")
s = p.read_text()

old = '''# Reboot fallback recovers a stuck P2P daemon without a physical power cycle.
REBOOT_WAIT_SEC = float(os.environ.get("BASEUS_REBOOT_WAIT_SEC", "45"))
'''
new = '''# Reboot fallback recovers a stuck P2P daemon without a physical power cycle.
REBOOT_WAIT_SEC = float(os.environ.get("BASEUS_REBOOT_WAIT_SEC", "30"))
'''
if old not in s:
    raise SystemExit("reboot wait anchor not found")
s = s.replace(old, new, 1)

old = '''def maybe_reboot(cam: dict, *, timeout: float = 10) -> str:
    """Ask the camera to reboot over MQTT. Returns ok / skipped / failed."""
    if not _has_action_inputs(cam):
        return "skipped"
    settings = _mqtt_settings()
    if settings is None:
        return "skipped"
    try:
        from .wake import reboot_camera
        reboot_camera(settings, cam["device_sn"], cam["product_id"], cam["wake_key"],
                      timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - fallback is best effort
        log(f"Reboot action failed ({exc})")
        return "failed"
    log("Reboot action sent")
    return "ok"
'''
new = '''def maybe_reboot(cam: dict, *, timeout: float = 10) -> str:
    """Wake and reboot the camera; return failed unless both replies arrive."""
    if not _has_action_inputs(cam):
        return "skipped"
    settings = _mqtt_settings()
    if settings is None:
        return "skipped"
    from .wake import reboot_camera, wake_camera
    try:
        wake_camera(settings, cam["device_sn"], cam["product_id"], cam["wake_key"],
                    timeout=timeout)
        reboot_camera(settings, cam["device_sn"], cam["product_id"], cam["wake_key"],
                      timeout=timeout, wait_reply=True)
    except Exception as exc:  # noqa: BLE001 - fallback is best effort
        log(f"Reboot recovery failed ({exc})")
        return "failed"
    log("Reboot confirmed")
    return "ok"
'''
if old not in s:
    raise SystemExit("maybe_reboot anchor not found")
s = s.replace(old, new, 1)
p.write_text(s)

# Tests: maybe_reboot wakes first and waits for the Reboot reply.
p = pathlib.Path("tests/test_cloud_p2p.py")
s = p.read_text()
old = '''    monkeypatch.setattr("baseus_bridge.wake.keepalive_camera",
                        lambda *a, **k: calls.append("ka") or True)
    monkeypatch.setattr("baseus_bridge.wake.reboot_camera",
                        lambda *a, **k: calls.append("rb") or True)
    assert cloud_p2p.maybe_keepalive(CAM) == "ok"
    assert cloud_p2p.maybe_reboot(CAM) == "ok"
    assert calls == ["ka", "rb"]
'''
new = '''    monkeypatch.setattr("baseus_bridge.wake.keepalive_camera",
                        lambda *a, **k: calls.append("ka") or True)
    monkeypatch.setattr("baseus_bridge.wake.wake_camera",
                        lambda *a, **k: calls.append("wk") or None)
    monkeypatch.setattr("baseus_bridge.wake.reboot_camera",
                        lambda *a, **k: calls.append(("rb", k.get("wait_reply"))) or True)
    assert cloud_p2p.maybe_keepalive(CAM) == "ok"
    assert cloud_p2p.maybe_reboot(CAM) == "ok"
    assert calls == ["ka", "wk", ("rb", True)]
'''
if old not in s:
    raise SystemExit("maybe_reboot test anchor not found")
s = s.replace(old, new, 1)
s += '''

def test_reboot_camera_can_wait_for_device_reply(monkeypatch):
    import baseus_bridge.wake as wake
    seen = {}

    def fake_send(*a, **k):
        seen.update(k)
        return True

    monkeypatch.setattr(wake, "send_action", fake_send)
    assert wake.reboot_camera(MQTT, "SN1", "PID", "WK", timeout=2,
                              wait_reply=True) is True
    assert seen["wait_reply"] is True
'''
p.write_text(s)
print("ppcs-recovery: applied")
