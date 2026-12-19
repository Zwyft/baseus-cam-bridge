"""MQTT actions for battery cameras: wake, keep-alive and reboot.

Battery cameras sleep and drop off the P2P servers. Before live view the
official app publishes a ``WatchDevice`` action on the account's MQTT broker
(credentials come from the XM ``GetUserMQTTS`` call) and waits for the
correlated reply. During live view it sends ``KeepAlive`` so the camera stays
awake; when P2P is stuck it can send ``Reboot`` instead of a power cycle.

Credentials, topics and device identifiers are never logged.
"""
from __future__ import annotations

import json
import secrets
import ssl
import threading
import time

import paho.mqtt.client as mqtt

REQUIRED_FIELDS = ("host", "port", "client_id", "username", "password", "publish", "subscribe")


class WakeError(RuntimeError):
    pass


def wants_tls(settings: dict) -> bool:
    """Honor an explicit ssl/tls flag; otherwise TLS unless the port is 1883."""
    for key in ("ssl", "tls", "use_ssl", "use_tls", "is_ssl", "enable_ssl"):
        if key in settings:
            value = settings[key]
            if isinstance(value, str):
                return value.strip().lower() in {"1", "true", "yes", "ssl", "tls"}
            return bool(value)
    try:
        return int(settings.get("port")) != 1883
    except (TypeError, ValueError):
        return True


def action_message(action_id: str, sn: str, product_id: str, wake_key: str,
                   payload: dict, seq: str) -> dict:
    if not sn or not product_id or not wake_key:
        raise WakeError("action requires sn, product_id and wake_key")
    # appaction-wake: match the app's AppAction envelope and expiry.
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


def wake_message(sn: str, product_id: str, wake_key: str, seq: str, timestamp_ms: int) -> dict:
    return action_message("WatchDevice", sn, product_id, wake_key,
                          {"timestamp": timestamp_ms, "mode": 1}, seq)


def action_reply(value, action_id: str, seq: str, retained: bool):
    """Return the bool result of *our* correlated device action reply, else None.

    The broker first sends an ActionReply (status only); the camera's real
    answer is an AppActionReply with payload {"result": 1}. Ignore the
    broker status reply so wake waits for the camera itself.
    """
    if retained or not isinstance(value, dict) or str(value.get("seq")) != str(seq):
        return None
    if value.get("actionId") != action_id or not isinstance(value.get("result"), bool):
        return None
    method = value.get("method")
    if method is not None and method != "AppActionReply":
        return None
    payload = value.get("payload")
    if isinstance(payload, dict) and "result" in payload:
        try:
            return bool(value["result"] and int(payload["result"]) == 1)
        except (TypeError, ValueError):
            return False
    return value["result"]


def wake_reply(value, seq: str, retained: bool):
    """Return the bool result of *our* WatchDevice reply, else None."""
    return action_reply(value, "WatchDevice", seq, retained)


def keepalive_payload(duration: int = 60) -> dict:
    """KeepAlive payload; the app clamps duration to 5..100 seconds."""
    try:
        seconds = int(duration)
    except (TypeError, ValueError):
        seconds = 60
    # The app sends an integer flag, not a JSON boolean.
    return {"enabled": 1, "duration": max(5, min(100, seconds))}


def reboot_payload() -> dict:
    return {"action": 1}


def send_action(settings: dict, sn: str, product_id: str, wake_key: str,
                action_id: str, payload: dict, timeout: float = 10,
                abort=None, client_factory=None, *, wait_reply: bool = False) -> bool:
    """Publish one MQTT action and optionally wait for its device reply.

    Raises :class:`WakeError` on transport/config/rejection failure. Without
    ``wait_reply`` the call returns after the publish is handed to the broker.
    """
    for key in REQUIRED_FIELDS:
        if key == "port":
            continue
        if not isinstance(settings.get(key), str) or not settings[key]:
            raise WakeError(f"MQTT config missing field {key}")
    host = settings["host"]
    if "://" in host or "/" in host:
        raise WakeError("MQTT host must be a hostname, not a URL")
    try:
        port = int(settings["port"])
    except (KeyError, TypeError, ValueError) as exc:
        raise WakeError("MQTT port is invalid") from exc

    seq = str(secrets.randbelow(1_000_000_000))
    message = action_message(action_id, sn, product_id, wake_key, payload, seq)
    connected, subscribed, replied = threading.Event(), threading.Event(), threading.Event()
    result = {"connect": False, "subscribe": False, "wake": False}

    if client_factory is None:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=settings["client_id"],
                             clean_session=True, protocol=mqtt.MQTTv311,
                             reconnect_on_failure=False)
    else:
        client = client_factory(settings)
    client.username_pw_set(settings["username"], settings["password"])
    if wants_tls(settings):
        client.tls_set(cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)

    def on_connect(_c, _u, _f, reason, _p):
        result["connect"] = not reason.is_failure
        connected.set()

    def on_subscribe(_c, _u, _mid, reasons, _p):
        result["subscribe"] = bool(reasons) and all(not r.is_failure for r in reasons)
        subscribed.set()

    def on_message(_c, _u, message_obj):
        try:
            value = json.loads(message_obj.payload)
        except (ValueError, UnicodeError):
            return
        answer = action_reply(value, action_id, seq, message_obj.retain)
        if answer is not None:
            result["wake"] = answer
            replied.set()

    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    deadline = time.monotonic() + timeout

    def wait_for(event, what: str) -> None:
        while True:
            if abort is not None and abort():
                raise WakeError("aborted")
            left = deadline - time.monotonic()
            if left <= 0:
                raise WakeError(f"{what} not confirmed")
            if event.wait(min(0.2, left)):
                return

    try:
        client.connect(host, port, keepalive=60)
        client.loop_start()
        wait_for(connected, "MQTT connect")
        if not result["connect"]:
            raise WakeError("MQTT connect refused")
        rc, _mid = client.subscribe(settings["subscribe"], qos=1)
        if rc != mqtt.MQTT_ERR_SUCCESS:
            raise WakeError("MQTT subscribe failed")
        wait_for(subscribed, "MQTT subscribe")
        if not result["subscribe"]:
            raise WakeError("MQTT subscribe refused")
        info = client.publish(settings["publish"],
                              json.dumps(message, separators=(",", ":")).encode(),
                              qos=2, retain=False)
        if wait_reply:
            wait_for(replied, f"{action_id} reply")
            if not result["wake"]:
                raise WakeError(f"{action_id} rejected")
        else:
            try:
                if info is not None and hasattr(info, "wait_for_publish"):
                    info.wait_for_publish(timeout=min(2.0, max(0.1, timeout)))
            except (RuntimeError, ValueError):
                pass
        return True
    except (OSError, ValueError) as exc:
        raise WakeError(f"MQTT transport: {type(exc).__name__}") from None
    finally:
        try:
            client.disconnect()
        finally:
            client.loop_stop()


def wake_camera(settings: dict, sn: str, product_id: str, wake_key: str,
                timeout: float = 30, abort=None, client_factory=None) -> None:
    """Publish WatchDevice and wait for the correlated reply (PUBACK is not enough)."""
    send_action(settings, sn, product_id, wake_key, "WatchDevice",
                {"timestamp": int(time.time() * 1000), "mode": 1},
                timeout=timeout, abort=abort, client_factory=client_factory,
                wait_reply=True)


def keepalive_camera(settings: dict, sn: str, product_id: str, wake_key: str,
                     *, duration: int = 60, timeout: float = 5, abort=None,
                     client_factory=None) -> bool:
    """Publish KeepAlive; the camera stays awake for ``duration`` seconds."""
    return send_action(settings, sn, product_id, wake_key, "KeepAlive",
                       keepalive_payload(duration), timeout=timeout,
                       abort=abort, client_factory=client_factory)


def reboot_camera(settings: dict, sn: str, product_id: str, wake_key: str,
                  *, timeout: float = 10, abort=None, client_factory=None,
                  wait_reply: bool = False) -> bool:
    """Ask the camera to reboot; used when P2P is stuck.

    With ``wait_reply`` the call waits for the camera's AppActionReply.
    """
    return send_action(settings, sn, product_id, wake_key, "Reboot",
                       reboot_payload(), timeout=timeout, abort=abort,
                       client_factory=client_factory, wait_reply=wait_reply)
