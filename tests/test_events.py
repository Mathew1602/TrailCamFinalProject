import time
from datetime import datetime
from pathlib import Path

import numpy as np

from backend.app import bus, config, db, retention
from backend.app.deterrent import Deterrent, in_quiet_hours
from backend.app.events import EventManager


class FakeCamera:
    is_night = False

    def __init__(self):
        self.clips = []

    def latest_frame(self):
        return np.zeros((352, 640, 3), np.uint8)

    def wait_frame(self, last_seq=-1, timeout=1.0):
        time.sleep(0.05)
        return last_seq + 1, None

    def record_clip(self, name):
        path = config.CLIPS / f"{name}.mp4"
        path.write_bytes(b"fake mp4")
        self.clips.append(path)
        return path


class FakeDetector:
    fps = 0.0
    last_ms = 0.0

    def detect(self, frame):
        return []


class FakePirs:
    on_motion = None

    def zone(self):
        return None


def make_manager():
    return EventManager(FakeCamera(), FakeDetector(), FakePirs(), Deterrent())


# ---------- quiet hours ----------
def test_quiet_hours_cross_midnight():
    s = {"quiet_hours_enabled": True, "quiet_start": "22:00", "quiet_end": "07:00"}
    assert in_quiet_hours(s, datetime(2026, 1, 1, 23, 30))
    assert in_quiet_hours(s, datetime(2026, 1, 1, 3, 0))
    assert not in_quiet_hours(s, datetime(2026, 1, 1, 7, 0))
    assert not in_quiet_hours(s, datetime(2026, 1, 1, 12, 0))


def test_quiet_hours_same_day_and_disabled():
    s = {"quiet_hours_enabled": True, "quiet_start": "13:00", "quiet_end": "15:00"}
    assert in_quiet_hours(s, datetime(2026, 1, 1, 14, 0))
    assert not in_quiet_hours(s, datetime(2026, 1, 1, 16, 0))
    s["quiet_hours_enabled"] = False
    assert not in_quiet_hours(s, datetime(2026, 1, 1, 14, 0))


# ---------- db ----------
def test_db_round_trip():
    eid = db.add_event(label="Dog", conf=0.8, source="camera", snapshot="a.jpg")
    ev = db.get_event(eid)
    assert ev["label"] == "Dog" and ev["conf"] == 0.8 and ev["alerted"] == 0
    db.update_event(eid, refined_label="Coyote", refined_conf=0.9)
    assert db.list_events(label="Coyote")[0]["id"] == eid
    assert db.count_events() == 1 and db.labels() == ["Dog"]
    assert db.delete_event(eid)["id"] == eid
    assert db.get_event(eid) is None


def test_subscriptions():
    db.add_subscription("https://push/1", "k", "a")
    db.add_subscription("https://push/1", "k2", "a2")     # replaces
    assert [s["p256dh"] for s in db.list_subscriptions()] == ["k2"]
    db.delete_subscription("https://push/1")
    assert db.list_subscriptions() == []


# ---------- events ----------
def test_event_creates_row_snapshot_clip_and_fires_deterrent():
    m = make_manager()
    q = bus.subscribe()
    try:
        ev = m.trigger("Dog", 0.9, "camera")
        assert ev is not None
        assert (config.SNAPSHOTS / ev["snapshot"]).exists()
        assert (config.CLIPS / ev["clip"]).exists()
        assert ev["alerted"] == 1 and m.deterrent.fire_count == 1
        msg = q.get(timeout=1)
        assert msg["type"] == "event" and msg["event"]["id"] == ev["id"]
    finally:
        bus.unsubscribe(q)
        m.deterrent.stop()


def test_cooldown_per_label():
    m = make_manager()
    assert m.trigger("Dog", 0.9) is not None
    assert m.trigger("Dog", 0.9) is None            # cooling down
    assert m.trigger("Deer", 0.9) is not None       # other label is independent
    assert db.count_events() == 2
    m.deterrent.stop()


def test_not_alert_species_no_deterrent():
    m = make_manager()
    ev = m.trigger("Squirrel", 0.9)
    assert ev["alerted"] == 0 and m.deterrent.fire_count == 0


def test_quiet_hours_mutes_deterrent():
    config.save_settings({"quiet_hours_enabled": True, "quiet_start": "00:00", "quiet_end": "23:59"})
    m = make_manager()
    ev = m.trigger("Bear", 0.9)
    assert ev["alerted"] == 1 and m.deterrent.fire_count == 0


def test_pir_only_makes_events_at_night():
    m = make_manager()
    m._on_pir("FAR", None)
    assert db.count_events() == 0                   # daytime: ignored
    m.night_override = True
    m._on_pir("BOTH", "approaching")
    ev = db.list_events()[0]
    assert ev["label"] == config.MOTION_LABEL and ev["source"] == "pir"
    assert ev["zone"] == "BOTH" and ev["direction"] == "approaching"
    m.deterrent.stop()


def test_notifier_called():
    m = make_manager()
    got = []
    m.add_notifier(lambda ev, alert: got.append((ev["label"], alert)))
    m.trigger("Fox", 0.7)
    for _ in range(50):
        if got:
            break
        time.sleep(0.02)
    assert got == [("Fox", True)]
    m.deterrent.stop()


def test_deterrent_pattern_and_disabled():
    d = Deterrent()
    assert d.fire(seconds=0.3)
    assert not d.fire(seconds=0.3)                  # already running
    d._thread.join()
    assert not d.fire(seconds=1, buzzer=False, light=False)


# ---------- retention ----------
def test_retention_by_age_and_zero_days():
    m = make_manager()
    old = m.trigger("Dog", 0.9)
    db.update_event(old["id"], ts=time.time() - 8 * 86400)
    new = m.trigger("Deer", 0.9)
    assert retention.run_once() == 1
    assert db.get_event(old["id"]) is None
    assert not (config.SNAPSHOTS / old["snapshot"]).exists()
    assert not (config.CLIPS / old["clip"]).exists()
    assert db.get_event(new["id"]) is not None

    config.save_settings({"retention_days": 0})
    retention.run_once()
    assert db.count_events() == 0
    assert list(config.SNAPSHOTS.iterdir()) == [] and list(config.CLIPS.iterdir()) == []
    m.deterrent.stop()


def test_retention_keeps_shared_clip(monkeypatch):
    a = db.add_event(label="Dog", source="camera", clip="shared.mp4", ts=time.time() - 9 * 86400)
    db.add_event(label="Deer", source="camera", clip="shared.mp4")
    (config.CLIPS / "shared.mp4").write_bytes(b"x")
    retention.run_once()
    assert db.get_event(a) is None
    assert (config.CLIPS / "shared.mp4").exists()   # still used by the Deer event


def test_retention_disk_full_deletes_oldest(monkeypatch):
    ids = [db.add_event(label="Dog", source="camera", ts=time.time() - i) for i in range(3)]
    calls = iter([90, 90, 50, 50])
    monkeypatch.setattr(retention, "disk_percent", lambda: next(calls, 50))
    monkeypatch.setattr(db, "oldest_events", lambda n=20: db.list_events(limit=200)[-1:])
    retention.run_once()
    assert db.count_events() == 1 and db.get_event(ids[0]) is not None
