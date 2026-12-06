import json
import threading
import time

from fastapi.testclient import TestClient

from backend.app import bus, config
from backend.app.main import app


def client():
    return TestClient(app)


def test_status_settings_and_frontend():
    with client() as c:
        s = c.get("/api/status").json()
        assert s["mock"] is True and "disk_percent" in s and s["night"] is False
        r = c.get("/")
        assert r.status_code == 200 and "Trail Camera" in r.text
        assert c.get("/manifest.webmanifest").headers["content-type"].startswith("application/manifest+json")
        assert c.get("/sw.js").status_code == 200
        assert c.get("/icons/icon-192.png").headers["content-type"] == "image/png"
        assert c.get("/api/snapshot.jpg").headers["content-type"] == "image/jpeg"


def test_settings_round_trip_and_validation():
    with client() as c:
        body = c.get("/api/settings").json()
        assert "Bear" in body["species"] and body["settings"]["confidence"] == 0.5
        r = c.put("/api/settings", json={"confidence": "0.7", "quiet_start": "6:5", "unknown": 1,
                                         "buzzer_enabled": False})
        assert r.status_code == 200
        s = r.json()["settings"]
        assert s["confidence"] == 0.7 and s["quiet_start"] == "06:05" and s["buzzer_enabled"] is False
        assert "unknown" not in s
        assert config.SETTINGS_PATH.exists()
        assert c.put("/api/settings", json={"confidence": 5}).status_code == 422
        assert c.put("/api/settings", json={"quiet_end": "25:00"}).status_code == 422
        assert c.put("/api/settings", json={"buzzer_enabled": "yes"}).status_code == 422


def test_test_event_list_get_delete():
    with client() as c:
        ev = c.post("/api/events/test", json={"label": "Bear"}).json()
        assert ev["label"] == "Bear" and ev["alerted"] == 1
        assert ev["snapshot_url"].startswith("/media/snapshots/")
        assert c.get(ev["snapshot_url"]).status_code == 200
        listing = c.get("/api/events").json()
        assert listing["total"] == 1 and listing["labels"] == ["Bear"]
        assert c.get("/api/events?label=Deer").json()["total"] == 0
        assert c.get(f"/api/events/{ev['id']}").json()["id"] == ev["id"]
        assert c.delete(f"/api/events/{ev['id']}").status_code == 200
        assert c.get(f"/api/events/{ev['id']}").status_code == 404
        assert c.get(ev["snapshot_url"]).status_code == 404


def test_media_does_not_expose_data_folder():
    with client() as c:
        assert c.get("/media/trailcam.db").status_code == 404
        assert c.get("/media/snapshots/../trailcam.db").status_code == 404


def test_night_override_and_deterrent():
    with client() as c:
        assert c.post("/api/night", json={"mode": "night"}).json()["night"] is True
        assert c.get("/api/status").json()["night"] is True
        assert c.post("/api/night", json={"mode": "auto"}).json()["override"] is None
        assert c.post("/api/night", json={"mode": "x"}).status_code == 422
        assert c.post("/api/deterrent/test", json={"seconds": 0.2}).json()["fired"] is True


def test_live_sse_gets_event():
    """The SSE generator forwards bus messages (checked through the bus directly)."""
    with client() as c:
        q = bus.subscribe()
        try:
            ev = c.post("/api/events/test", json={"label": "Fox"}).json()
            msg = q.get(timeout=2)
            while msg["type"] != "event":           # ml/pir state messages may come first
                msg = q.get(timeout=2)
            assert msg["type"] == "event" and msg["event"]["id"] == ev["id"] and msg["alert"] is True
            json.dumps(msg)
        finally:
            bus.unsubscribe(q)


def test_push_subscribe_validation():
    with client() as c:
        assert c.post("/api/push/subscribe", json={"endpoint": "http://x"}).status_code == 422
        ok = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "p", "auth": "a"}}
        assert c.post("/api/push/subscribe", json=ok).json()["count"] == 1
        assert c.post("/api/push/unsubscribe", json=ok).status_code == 200


def test_ml_trigger_setting_validation():
    with client() as c:
        assert c.put("/api/settings", json={"ml_trigger": "any"}).json()["settings"]["ml_trigger"] == "any"
        assert c.put("/api/settings", json={"ml_trigger": "sometimes"}).status_code == 422
        s = c.get("/api/status").json()
        assert s["ml_mode"] == "always"          # mock mode has no PIRs -> never blind


def test_motion_settings_and_status_fields():
    with client() as c:
        s = c.put("/api/settings", json={"motion_alert_far": False, "motion_deterrent_close": True}).json()["settings"]
        assert s["motion_alert_far"] is False and s["motion_deterrent_close"] is True
        assert c.put("/api/settings", json={"motion_alert_close": "no"}).status_code == 422
        st = c.get("/api/status").json()
        for key in ("ml_active", "ml_mode", "armed_reason", "ml_since", "ml_frames", "night"):
            assert key in st


def test_clip_settings_status_and_delete_all():
    with client() as c:
        assert c.put("/api/settings", json={"clips_max_mb": 50}).status_code == 422
        assert c.put("/api/settings", json={"clips_max_mb": 1024}).json()["settings"]["clips_max_mb"] == 1024
        st = c.get("/api/status").json()
        assert "clips_mb" in st and "clips_count" in st
        r = c.delete("/api/clips").json()
        assert set(r) == {"deleted", "freed_mb", "skipped"}


def test_tracking_endpoint():
    with client() as c:
        assert c.get("/api/tracking").json() == {"enabled": True}
        assert c.post("/api/tracking", json={"enabled": False}).json() == {"enabled": False}
        st = c.get("/api/status").json()
        assert st["tracking"] is False and st["ml_active"] is False
        assert c.post("/api/events/test", json={"label": "Bear"}).status_code == 200   # demo still works
        assert c.post("/api/tracking", json={"enabled": "no"}).status_code == 422
        assert c.post("/api/tracking", json={"enabled": True}).json() == {"enabled": True}


def test_delete_all_detections():
    with client() as c:
        for label in ("Fox", "Deer"):
            c.post("/api/events/test", json={"label": label})
        snaps = list(config.SNAPSHOTS.iterdir())
        assert snaps
        r = c.delete("/api/events").json()
        assert r["deleted"] == 2
        assert c.get("/api/events").json()["total"] == 0
        assert list(config.SNAPSHOTS.iterdir()) == []


def test_rotate_setting_restarts_camera(monkeypatch):
    from backend.app import main
    with client() as c:
        calls = []
        monkeypatch.setattr(main.S.camera, "restart", lambda: calls.append(1))
        assert c.get("/api/settings").json()["settings"]["camera_rotate_180"] is True
        c.put("/api/settings", json={"camera_rotate_180": True})       # unchanged: no restart
        c.put("/api/settings", json={"camera_rotate_180": False})      # changed: restart
        for _ in range(50):
            if calls:
                break
            time.sleep(0.02)
        assert calls == [1]


def test_tracking_runs_and_pauses_speciesnet():
    from backend.app import main

    calls = []

    class Stub:
        def process_pending(self): calls.append("run")
        def pause(self): calls.append("pause")
        def status(self): return {"available": True, "pending": 0}

    with client() as c:
        old, main.S.classifier = main.S.classifier, Stub()
        try:
            c.post("/api/tracking", json={"enabled": False})
            c.post("/api/tracking", json={"enabled": True})
            assert calls == ["run", "pause"]
            assert c.get("/api/status").json()["speciesnet"]["available"] is True
        finally:
            main.S.classifier = old
            c.post("/api/tracking", json={"enabled": True})


def test_species_status_in_event_json_and_db_migration():
    import sqlite3
    from backend.app import config, db

    with sqlite3.connect(config.DB_PATH) as conn:        # an old database without the column
        conn.execute("DROP TABLE events")
        conn.execute("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
                     "label TEXT NOT NULL, conf REAL, source TEXT NOT NULL, zone TEXT, direction TEXT, "
                     "snapshot TEXT, clip TEXT, refined_label TEXT, refined_conf REAL, "
                     "alerted INTEGER NOT NULL DEFAULT 0)")
    db.init()
    eid = db.add_event(label="Dog", source="camera", snapshot="x.jpg", species_status="pending")
    with client() as c:
        assert c.get(f"/api/events/{eid}").json()["species_status"] == "pending"
    assert db.pending_species() == [eid] and db.count_species("pending") == 1


def test_website_version_and_no_stale_cache():
    with client() as c:
        v1 = c.get("/api/status").json()["app_version"]
        assert c.get("/app.js").headers["cache-control"] == "no-cache"
        assert c.get("/").headers["cache-control"] == "no-cache"
        assert c.get("/api/status").json()["app_version"] == v1      # stable while nothing changes
