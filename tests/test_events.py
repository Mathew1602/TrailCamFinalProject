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


def test_pir_day_far_motion_night_unidentified():
    m = make_manager()
    m._on_pir("FAR", None)
    assert db.list_events()[0]["label"] == config.MOTION_FAR      # daytime: far motion alert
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


# ---------- PIR-gated detection ----------
class StatePirs(FakePirs):
    def __init__(self):
        self.active = {"FAR": False, "NEAR": False}

    def state(self):
        return dict(self.active)


def gated_manager(**settings):
    config.save_settings({"ml_active_s": 10, "approach_window_s": 5, **settings})
    return EventManager(FakeCamera(), FakeDetector(), StatePirs(), Deterrent())


def test_approach_far_then_near_arms():
    m = gated_manager()
    assert m.ml_mode() == "approach" and not m.ml_active()
    m._on_pir("FAR", None, "FAR")
    assert not m.ml_active()                        # FAR alone: still idle
    m._on_pir("BOTH", "approaching", "NEAR")
    assert m.ml_active() and "FAR -> NEAR" in m.armed_reason


def test_approach_near_only_or_too_late_does_not_arm(monkeypatch):
    m = gated_manager()
    m._on_pir("NEAR", None, "NEAR")                 # NEAR without FAR
    assert not m.ml_active()
    m._on_pir("FAR", None, "FAR")
    m._pir_last["FAR"] -= 6                         # FAR was 6 s ago, window is 5 s
    m._on_pir("NEAR", None, "NEAR")
    assert not m.ml_active()


def test_approach_far_still_high_counts():
    m = gated_manager()
    m._pir_last["FAR"] = time.monotonic() - 20      # FAR started long ago...
    m.pirs.active["FAR"] = True                     # ...but is still detecting motion
    m._on_pir("BOTH", None, "NEAR")
    assert m.ml_active()


def test_armed_times_out_and_extends_while_motion():
    m = gated_manager(ml_trigger="any")
    m._on_pir("NEAR", None, "NEAR")
    assert m.ml_active()
    m._armed_until = time.monotonic() - 1           # time is up...
    m.pirs.active["NEAR"] = True                    # ...but something is still moving
    assert m.ml_active()
    m._armed_until = time.monotonic() - 1
    m.pirs.active["NEAR"] = False
    assert not m.ml_active() and m.armed_reason is None


def test_always_mode_and_no_pirs_fallback():
    m = gated_manager(ml_trigger="always")
    assert m.ml_active()
    config.save_settings({"ml_trigger": "approach"})
    m2 = EventManager(FakeCamera(), FakeDetector(), None, Deterrent())
    assert m2.ml_mode() == "always" and m2.ml_active()


def test_loop_skips_yolo_until_armed():
    calls = []

    class CountingDetector(FakeDetector):
        def detect(self, frame):
            calls.append(1)
            return []

    class FrameCamera(FakeCamera):
        def wait_frame(self, last_seq=-1, timeout=1.0):
            time.sleep(0.02)
            return last_seq + 1, self.latest_frame()

    config.save_settings({"ml_trigger": "approach"})
    m = EventManager(FrameCamera(), CountingDetector(), StatePirs(), Deterrent())
    m.start()
    try:
        time.sleep(0.3)
        assert calls == []                          # idle: YOLO never ran
        m._on_pir("FAR", None, "FAR")
        m._on_pir("BOTH", "approaching", "NEAR")
        time.sleep(0.3)
        assert len(calls) > 3                       # armed: YOLO runs on frames
    finally:
        m.stop()


def test_night_pir_still_makes_events_in_approach_mode():
    m = gated_manager()
    m.night_override = True
    m._on_pir("FAR", None, "FAR")
    assert db.list_events()[0]["label"] == config.MOTION_LABEL
    m.deterrent.stop()


def test_motion_while_armed_restarts_timer():
    m = gated_manager()
    m._on_pir("FAR", None, "FAR")
    m._on_pir("BOTH", "approaching", "NEAR")
    reason = m.armed_reason
    m._armed_until = time.monotonic() + 1           # nearly expired
    m._on_pir("NEAR", None, "NEAR")                 # more motion
    assert m._armed_until > time.monotonic() + 9
    assert m.armed_reason == reason                 # keeps the reason it was armed for


# ---------- far / close motion alerts ----------
def test_far_and_close_motion_alerts_no_deterrent():
    m = gated_manager()
    q = bus.subscribe()
    try:
        m._on_pir("FAR", None, "FAR")
        far = db.list_events()[0]
        assert far["label"] == "Far motion" and far["alerted"] == 1 and far["zone"] == "FAR"
        m._on_pir("BOTH", "approaching", "NEAR")
        close = db.list_events()[0]
        assert close["label"] == "Close motion" and close["direction"] == "approaching"
        assert m.deterrent.fire_count == 0                         # buzzer off for motion by default
        events = [msg for msg in iter_queue(q) if msg["type"] == "event"]
        assert [e["notify"] for e in events] == [True, True] and [e["alert"] for e in events] == [False, False]
    finally:
        bus.unsubscribe(q)


def test_close_motion_deterrent_setting():
    m = gated_manager(motion_deterrent_close=True)
    m._on_pir("NEAR", None, "NEAR")
    assert m.deterrent.fire_count == 1
    m._on_pir("FAR", None, "FAR")                                   # far never sounds the buzzer
    assert m.deterrent.fire_count == 1
    m.deterrent.stop()


def test_motion_toggles_off_but_gate_still_arms():
    m = gated_manager(motion_alert_far=False, motion_alert_close=False)
    m._on_pir("FAR", None, "FAR")
    m._on_pir("BOTH", "approaching", "NEAR")
    assert db.count_events() == 0
    assert m.ml_active()


def test_motion_cooldown_per_type():
    m = gated_manager()
    m._on_pir("FAR", None, "FAR")
    m._on_pir("FAR", None, "FAR")
    assert db.count_events() == 1
    m._on_pir("NEAR", None, "NEAR")
    assert db.count_events() == 2


def test_motion_notifies_push_not_speciesnet():
    m = gated_manager()
    got = []
    m.add_notifier(lambda ev, notify: got.append((ev["label"], notify)))
    m._on_pir("FAR", None, "FAR")
    for _ in range(50):
        if got:
            break
        time.sleep(0.02)
    assert got == [("Far motion", True)]


def iter_queue(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def test_live_pir_and_ml_messages():
    m = gated_manager()
    q = bus.subscribe()
    try:
        m.pirs.active["FAR"] = True
        m._on_pir("FAR", None, "FAR")
        m.pirs.active["NEAR"] = True
        m._on_pir("BOTH", "approaching", "NEAR")
        m.pirs.active = {"FAR": False, "NEAR": False}
        m._on_pir_clear("FAR")
        m._armed_until = time.monotonic() - 1
        assert not m.ml_active()
        msgs = iter_queue(q)
        pirs = [x for x in msgs if x["type"] == "pir"]
        mls = [x for x in msgs if x["type"] == "ml"]
        assert pirs[0]["pir"] == {"FAR": True, "NEAR": False} and pirs[-1]["pir"] == {"FAR": False, "NEAR": False}
        assert [x["ml_active"] for x in mls] == [True, False]
        assert mls[0]["armed_reason"] == "approach FAR -> NEAR" and mls[0]["ml_frames"] == 0
    finally:
        bus.unsubscribe(q)


# ---------- clip storage cap ----------
import os  # noqa: E402


def make_clip(name, mb, age_s):
    path = config.CLIPS / name
    path.write_bytes(b"\0" * int(mb * 1024 * 1024))
    t = time.time() - age_s
    os.utime(path, (t, t))
    return path


def test_clip_limit_deletes_oldest_first_and_keeps_events():
    config.save_settings({"clips_max_mb": 2})
    ids = []
    for i, age in enumerate((300, 200, 100)):           # c0 oldest
        make_clip(f"c{i}.mp4", 1, age)
        (config.SNAPSHOTS / f"s{i}.jpg").write_bytes(b"x")
        ids.append(db.add_event(label="Dog", source="camera", clip=f"c{i}.mp4", snapshot=f"s{i}.jpg"))
    q = bus.subscribe()
    try:
        assert retention.enforce_clip_limit() == 1
        assert not (config.CLIPS / "c0.mp4").exists()
        assert (config.CLIPS / "c1.mp4").exists() and (config.CLIPS / "c2.mp4").exists()
        ev = db.get_event(ids[0])
        assert ev is not None and ev["clip"] is None and ev["snapshot"] == "s0.jpg"
        assert (config.SNAPSHOTS / "s0.jpg").exists()
        assert q.get(timeout=1)["type"] == "update"
    finally:
        bus.unsubscribe(q)


def test_clip_limit_skips_recording_clip():
    config.save_settings({"clips_max_mb": 1})
    make_clip("old.mp4", 1, 300)
    make_clip("recording.mp4", 1, 1)                   # written just now
    retention.enforce_clip_limit()
    assert not (config.CLIPS / "old.mp4").exists()
    assert (config.CLIPS / "recording.mp4").exists()   # never deleted while recording


def test_clip_usage_and_run_once_enforces():
    config.save_settings({"clips_max_mb": 1})
    make_clip("a.mp4", 1, 300)
    make_clip("b.mp4", 1, 200)
    assert retention.clips_usage() == (2 * 1024 * 1024, 2)
    retention.run_once()
    assert retention.clips_usage()[1] == 1


def test_delete_all_clips_keeps_events():
    make_clip("a.mp4", 0.1, 300)
    make_clip("rec.mp4", 0.1, 1)
    eid = db.add_event(label="Fox", source="camera", clip="a.mp4", snapshot="s.jpg")
    r = retention.delete_all_clips()
    assert r["deleted"] == 1 and r["skipped"] == 1
    assert db.get_event(eid)["clip"] is None and db.get_event(eid)["snapshot"] == "s.jpg"


# ---------- stop / enable tracking ----------
def test_stop_tracking_blocks_events_and_arming():
    m = gated_manager()
    q = bus.subscribe()
    try:
        m.set_tracking(False)
        assert config.load_settings()["tracking_enabled"] is False
        m._on_pir("FAR", None, "FAR")
        m._on_pir("BOTH", "approaching", "NEAR")
        assert db.count_events() == 0
        assert m.ml_state()["ml_active"] is False and m.ml_state()["tracking"] is False
        assert m.trigger("Bear", 0.9) is None                       # no species events either
        assert m.trigger("Bear", 0.9, force=True) is not None       # Test alert still works
        msgs = iter_queue(q)
        assert any(x["type"] == "pir" for x in msgs)                # PIR lights still live
        assert any(x["type"] == "ml" and x["tracking"] is False for x in msgs)
        m.set_tracking(True)
        m._on_pir("FAR", None, "FAR")
        assert db.list_events()[0]["label"] == "Far motion"
    finally:
        bus.unsubscribe(q)
        m.deterrent.stop()


def test_stop_tracking_disarms_and_stops_deterrent():
    m = gated_manager()
    m._on_pir("FAR", None, "FAR")
    m._on_pir("BOTH", "approaching", "NEAR")
    assert m.ml_active()
    m.deterrent.fire(seconds=5)
    m.set_tracking(False)
    assert not m.deterrent.active and m._armed_until == 0.0


class _RecPin:
    def __init__(self):
        self.calls = []

    def on(self):
        self.calls.append("on")

    def off(self):
        self.calls.append("off")

    def close(self):
        pass


def test_light_stays_on_steady_then_off():
    d = Deterrent()
    d.buzzer, d.light = _RecPin(), _RecPin()
    d._pattern(0.5, True, True, light_seconds=1.0)
    light = d.light.calls
    assert light[0] == "on" and light[-1] == "off"
    assert light.index("off") > 0 and "on" not in light[1:]   # never strobed back on
    assert d.buzzer.calls.count("on") >= 2                     # buzzer still beeps
