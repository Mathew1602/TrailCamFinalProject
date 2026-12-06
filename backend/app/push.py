"""Web Push (VAPID) notifications to subscribed phones and browsers.

The VAPID key pair is generated once into data/vapid_private.pem and must never
change: every subscription is tied to its public key. Delivery goes through the
browser vendor's push service (Apple / Google / Mozilla), so the Pi needs internet.
"""
import base64
import json
import logging
import threading
from datetime import datetime

from . import config, db

log = logging.getLogger(__name__)
KEY_PATH = config.DATA / "vapid_private.pem"
# Push services want a contact in the token; a generic address is fine.
CLAIMS_SUB = "mailto:trailcam@example.com"
_lock = threading.Lock()
_vapid = None


def _load():
    global _vapid
    from py_vapid import Vapid01

    with _lock:
        if _vapid is None:
            if KEY_PATH.exists():
                _vapid = Vapid01.from_file(str(KEY_PATH))
            else:
                KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
                _vapid = Vapid01()
                _vapid.generate_keys()
                _vapid.save_key(str(KEY_PATH))
                KEY_PATH.chmod(0o600)
                log.info("Generated VAPID keys in %s", KEY_PATH)
        return _vapid


def public_key() -> str:
    """Application server key for PushManager.subscribe (base64url, uncompressed P-256 point)."""
    from cryptography.hazmat.primitives import serialization

    raw = _load().public_key.public_bytes(serialization.Encoding.X962,
                                          serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def send(sub: dict, payload: dict, ttl=3600, urgency="high") -> int:
    """Send to one subscription row. Returns the HTTP status (0 if no response)."""
    from pywebpush import WebPushException, webpush

    info = {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}}
    try:
        resp = webpush(info, data=json.dumps(payload), vapid_private_key=_load(),
                       vapid_claims={"sub": CLAIMS_SUB}, ttl=ttl, headers={"Urgency": urgency}, timeout=10)
        return resp.status_code
    except WebPushException as exc:
        return exc.response.status_code if exc.response is not None else 0
    except Exception as exc:  # noqa: BLE001 - network errors etc.
        log.warning("Push to %s failed: %s", sub["endpoint"][:60], exc)
        return 0


def send_all(payload: dict) -> dict:
    """Send to every subscription; drop the ones the push service says are gone (404/410)."""
    sent = failed = removed = 0
    for sub in db.list_subscriptions():
        status = send(sub, payload)
        if 200 <= status < 300:
            sent += 1
        elif status in (404, 410):
            db.delete_subscription(sub["endpoint"])
            removed += 1
        else:
            failed += 1
            log.warning("Push to %s returned %s", sub["endpoint"][:60], status)
    if sent or failed or removed:
        log.info("Push sent=%d failed=%d removed=%d", sent, failed, removed)
    return {"sent": sent, "failed": failed, "removed": removed}


def event_payload(event: dict, refined=False) -> dict:
    label = event.get("refined_label") or event["label"]
    when = datetime.fromtimestamp(event["ts"]).strftime("%H:%M:%S")
    parts = [when]
    if event.get("conf") is not None:
        parts.append(f"{event['conf']:.0%}")
    if event.get("zone"):
        parts.append(f"zone {event['zone']}")
    if event.get("direction"):
        parts.append(event["direction"])
    if refined:
        parts.append(f"(was {event['label']})")
    return {
        "title": (f"Update: {label} identified" if refined else
                  label if event.get("source") == "pir" and label != config.MOTION_LABEL else
                  f"⚠ {label} detected"),
        "body": " · ".join(parts),
        "url": f"/#/event/{event['id']}",
        "image": f"/media/snapshots/{event['snapshot']}" if event.get("snapshot") else None,
        "tag": f"event-{event['id']}",
    }


def on_event(event: dict, alert: bool):
    """EventManager notifier: push alert events when push is enabled."""
    if alert and config.load_settings().get("push_enabled", True):
        send_all(event_payload(event))


def on_refined(event: dict):
    """Follow-up push when SpeciesNet changes the label."""
    if event.get("alerted") and config.load_settings().get("push_enabled", True):
        send_all(event_payload(event, refined=True))


def setup(events):
    _load()                     # create the keys at startup, not on the first subscribe
    events.add_notifier(on_event)
