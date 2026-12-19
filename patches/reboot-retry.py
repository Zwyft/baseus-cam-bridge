"""Retry the MQTT wake/reboot fallback once before giving up."""
import pathlib

p = pathlib.Path("baseus_bridge/cloud_p2p.py")
s = p.read_text()
old = '''def maybe_reboot(cam: dict, *, timeout: float = 10) -> str:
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
new = '''def maybe_reboot(cam: dict, *, timeout: float = 15) -> str:
    """Wake and reboot the camera; retry once; return failed unless both replies arrive."""
    if not _has_action_inputs(cam):
        return "skipped"
    settings = _mqtt_settings()
    if settings is None:
        return "skipped"
    from .wake import reboot_camera, wake_camera
    last_err = None
    for attempt in range(2):
        try:
            wake_camera(settings, cam["device_sn"], cam["product_id"], cam["wake_key"],
                        timeout=timeout)
            reboot_camera(settings, cam["device_sn"], cam["product_id"], cam["wake_key"],
                          timeout=timeout, wait_reply=True)
        except Exception as exc:  # noqa: BLE001 - fallback is best effort
            last_err = exc
            if attempt == 0:
                log(f"Reboot retry after {type(exc).__name__}")
                continue
            break
        log("Reboot confirmed")
        return "ok"
    log(f"Reboot recovery failed ({last_err})")
    return "failed"
'''
if new in s:
    print("reboot-retry: already applied")
    raise SystemExit(0)
if old not in s:
    raise SystemExit("reboot-retry: maybe_reboot anchor not found")
p.write_text(s.replace(old, new, 1))

p = pathlib.Path("tests/test_cloud_p2p.py")
s = p.read_text()
marker = "def test_maybe_reboot_retries_once_after_wake_timeout"
if marker not in s:
    s += '''

def test_maybe_reboot_retries_once_after_wake_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud_p2p, "MQTT_FILE", tmp_path / "mqtt.json")
    (tmp_path / "mqtt.json").write_text(json.dumps(MQTT))
    calls = []
    attempts = {"wake": 0}

    def fake_wake(*a, **k):
        attempts["wake"] += 1
        calls.append("wk")
        if attempts["wake"] == 1:
            raise RuntimeError("WatchDevice reply not confirmed")

    monkeypatch.setattr("baseus_bridge.wake.wake_camera", fake_wake)
    monkeypatch.setattr("baseus_bridge.wake.reboot_camera",
                        lambda *a, **k: calls.append(("rb", k.get("wait_reply"))) or True)
    assert cloud_p2p.maybe_reboot(CAM) == "ok"
    assert calls == ["wk", "wk", ("rb", True)]
'''
    p.write_text(s)
print("reboot-retry: applied")
