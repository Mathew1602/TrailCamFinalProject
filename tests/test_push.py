import base64

from backend.app import db, push


class FakeResp:
    def __init__(self, status):
        self.status_code = status


def test_vapid_key_is_stable(monkeypatch):
    push._vapid = None                               # earlier tests cached a key from a deleted folder
    k1 = push.public_key()
    raw = base64.urlsafe_b64decode(k1 + "=" * (-len(k1) % 4))
    assert len(raw) == 65 and raw[0] == 4            # uncompressed P-256 point
    assert push.KEY_PATH.exists()
    push._vapid = None                               # reload from disk
    assert push.public_key() == k1


def test_send_all_removes_gone_subscriptions(monkeypatch):
    for i, _ in enumerate(("ok", "gone", "fail")):
        db.add_subscription(f"https://push.example/{i}", "p", "a")
    statuses = {"https://push.example/0": 201, "https://push.example/1": 410, "https://push.example/2": 500}
    monkeypatch.setattr(push, "send", lambda sub, payload: statuses[sub["endpoint"]])
    assert push.send_all({"title": "t"}) == {"sent": 1, "failed": 1, "removed": 1}
    assert {s["endpoint"] for s in db.list_subscriptions()} == {"https://push.example/0", "https://push.example/2"}


def test_event_payload_and_push_disabled(monkeypatch):
    from backend.app import config
    ev = {"id": 7, "ts": 0, "label": "Dog", "conf": 0.8, "zone": "FAR", "direction": None,
          "snapshot": "a.jpg", "refined_label": "Coyote", "alerted": 1}
    p = push.event_payload(ev, refined=True)
    assert "Coyote" in p["title"] and p["url"] == "/#/event/7" and p["image"] == "/media/snapshots/a.jpg"
    calls = []
    monkeypatch.setattr(push, "send_all", lambda payload: calls.append(payload))
    config.save_settings({"push_enabled": False})
    push.on_event(ev, True)
    assert calls == []
    config.save_settings({"push_enabled": True})
    push.on_event(ev, False)                         # not an alert species
    assert calls == []
    push.on_event(ev, True)
    assert len(calls) == 1


def test_real_send_to_unreachable_endpoint_is_handled():
    """A real pywebpush call (encryption + VAPID signing) against a dead endpoint returns 0, no crash."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    import os

    key = ec.generate_private_key(ec.SECP256R1())
    p256dh = base64.urlsafe_b64encode(key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)).rstrip(b"=").decode()
    auth = base64.urlsafe_b64encode(os.urandom(16)).rstrip(b"=").decode()
    sub = {"endpoint": "https://127.0.0.1:9/push", "p256dh": p256dh, "auth": auth}
    assert push.send(sub, {"title": "x"}) == 0
