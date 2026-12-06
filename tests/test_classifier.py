import sys
import time

from backend.app import bus, config, db
from backend.app.classifier import Classifier

FAKE_WORKER = '''
import json, sys
print(json.dumps({"ready": True}), flush=True)
for line in sys.stdin:
    job = json.loads(line)
    label = "Coyote" if "dog" in job["path"] else None
    print(json.dumps({"id": job["id"], "label": label, "score": 0.9, "ms": 5, "raw": "x"}), flush=True)
'''


def wait_for(cond, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def _make(tmp_path, refined=None):
    worker = tmp_path / "fake_worker.py"
    worker.write_text(FAKE_WORKER)
    return Classifier(on_refined=(refined.append if refined is not None else None),
                      python=sys.executable, worker=worker)


def _camera_event(name, label="Dog"):
    (config.SNAPSHOTS / f"{name}.jpg").write_bytes(b"x")
    (config.SNAPSHOTS / f"{name}.full.jpg").write_bytes(b"x")
    return db.add_event(label=label, conf=0.8, source="camera", snapshot=f"{name}.jpg", alerted=1)


def test_refines_label_and_sends_follow_up(tmp_path):
    config.save_settings({"speciesnet_enabled": True, "tracking_enabled": True})
    eid = _camera_event("a_dog")
    pir = db.add_event(label=config.MOTION_LABEL, source="pir", snapshot="a_dog.jpg")
    refined = []
    q = bus.subscribe()
    c = _make(tmp_path, refined)
    c.start()
    try:
        c.submit(db.get_event(pir))                     # PIR events are skipped
        c.submit(db.get_event(eid))
        assert db.get_event(eid)["species_status"] == "pending"
        assert db.get_event(pir)["species_status"] is None
        time.sleep(0.3)                                 # tracking on: nothing runs
        assert db.get_event(eid)["refined_label"] is None
        st = c.status()
        assert st["pending"] == 1 and st["paused"] and not st["processing"] and c.jobs.qsize() == 0

        config.save_settings({"tracking_enabled": False})   # tracking stopped on the website
        c.process_pending()
        assert wait_for(lambda: db.get_event(eid)["species_status"] == "done")
        assert db.get_event(eid)["refined_label"] == "Coyote"
        assert db.get_event(eid)["refined_conf"] == 0.9
        assert db.get_event(pir)["refined_label"] is None
        assert wait_for(lambda: refined) and refined[0]["id"] == eid
        types = []
        while not q.empty():
            msg = q.get_nowait()
            types.append(msg["type"])
            if msg["type"] == "speciesnet" and msg["processing"]:
                assert msg["current"]["id"] == eid and msg["current"]["label"] == "Dog"
        assert "update" in types and "speciesnet" in types
        st = c.status()
        assert st["done"] == 1 and st["pending"] == 0 and not st["processing"]
    finally:
        bus.unsubscribe(q)
        c.stop()


def test_no_label_is_still_done_and_pause_keeps_pending(tmp_path):
    config.save_settings({"speciesnet_enabled": True, "tracking_enabled": True})
    ids = [_camera_event(f"cat{i}", "Cat") for i in range(3)]
    c = _make(tmp_path)
    for i in ids:
        c.submit(db.get_event(i))
    c.process_pending()            # queued, but tracking is on: the loop is not running yet
    assert c.jobs.qsize() == 3
    c.pause()                      # tracking enabled again: queue emptied, all still pending
    assert c.jobs.qsize() == 0 and db.pending_species() == ids
    config.save_settings({"tracking_enabled": False})
    c.start()
    try:
        c.process_pending()
        c.process_pending()        # no duplicates
        assert wait_for(lambda: all(db.get_event(i)["species_status"] == "done" for i in ids))
        assert all(db.get_event(i)["refined_label"] is None for i in ids)   # "cat" -> no label
        assert c.done == 3
    finally:
        c.stop()


def test_tracking_back_on_leaves_queued_jobs_pending(tmp_path):
    config.save_settings({"speciesnet_enabled": True, "tracking_enabled": False})
    eid = _camera_event("b_dog")
    c = _make(tmp_path)
    c.submit(db.get_event(eid))    # tracking off: queued straight away
    assert c.jobs.qsize() == 1
    config.save_settings({"tracking_enabled": True})
    c.start()
    try:
        assert wait_for(lambda: c.jobs.qsize() == 0)
        time.sleep(0.2)
        assert db.get_event(eid)["species_status"] == "pending"
    finally:
        c.stop()


def test_missing_photo_is_error(tmp_path):
    config.save_settings({"speciesnet_enabled": True, "tracking_enabled": False})
    eid = db.add_event(label="Dog", source="camera", snapshot="gone.jpg", species_status="pending")
    c = _make(tmp_path)
    c.start()
    try:
        c.process_pending()
        assert wait_for(lambda: db.get_event(eid)["species_status"] == "error")
    finally:
        c.stop()


def test_disabled_setting_skips(tmp_path):
    config.save_settings({"speciesnet_enabled": False})
    c = Classifier(python=sys.executable, worker=tmp_path / "none.py")
    eid = db.add_event(label="Dog", source="camera", snapshot="x.jpg")
    c.submit(db.get_event(eid))
    assert c.jobs.qsize() == 0 and db.get_event(eid)["species_status"] is None


def test_worker_parse():
    import importlib.util
    spec = importlib.util.spec_from_file_location("w", config.ROOT / "scripts" / "speciesnet_worker.py")
    w = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w)
    det = lambda cls, score, conf=0.9: {"conf": conf, "processed_classification": {"class": cls, "score": score,  # noqa: E731
                                                                                   "source": "classifier"}}
    coyote = "u;mammalia;carnivora;canidae;canis;latrans;coyote"
    assert w.parse({"detections": [det(coyote, 0.8)]})[:2] == ("Coyote", 0.8)
    assert w.parse({"detections": [det("u;mammalia;;;;;mammal", 0.9)]})[0] is None
    assert w.parse({"detections": [det("u;;;;;;human", 0.9)]})[0] == "Person"
    assert w.parse({"detections": [det("u;;;;;;blank", 0.9)]})[0] is None
    assert w.parse({"detections": []})[0] is None
    assert w.parse({"detections": [det("u;mammalia;;;;;mammal", 0.9, 0.3), det(coyote, 0.7, 0.95)]})[0] == "Coyote"
    assert w.parse({"prediction": coyote, "prediction_score": 0.6})[0] == "Coyote"     # SpeciesNet 4 format
