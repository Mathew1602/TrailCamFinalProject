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


def test_refines_label_and_sends_follow_up(tmp_path):
    worker = tmp_path / "fake_worker.py"
    worker.write_text(FAKE_WORKER)
    (config.SNAPSHOTS / "a_dog.jpg").write_bytes(b"x")
    (config.SNAPSHOTS / "a_dog.full.jpg").write_bytes(b"x")
    eid = db.add_event(label="Dog", conf=0.8, source="camera", snapshot="a_dog.jpg", alerted=1)
    pir = db.add_event(label=config.MOTION_LABEL, source="pir", snapshot="a_dog.jpg")
    refined = []
    q = bus.subscribe()
    c = Classifier(on_refined=refined.append, python=sys.executable, worker=worker)
    c.start()
    try:
        c.submit(db.get_event(pir))                     # PIR events are skipped
        c.submit(db.get_event(eid))
        assert wait_for(lambda: db.get_event(eid)["refined_label"] == "Coyote")
        assert db.get_event(eid)["refined_conf"] == 0.9
        assert db.get_event(pir)["refined_label"] is None
        assert wait_for(lambda: refined) and refined[0]["id"] == eid
        assert q.get(timeout=2)["type"] == "update"
        assert c.status()["done"] == 1
    finally:
        bus.unsubscribe(q)
        c.stop()


def test_disabled_setting_skips(tmp_path):
    config.save_settings({"speciesnet_enabled": False})
    c = Classifier(python=sys.executable, worker=tmp_path / "none.py")
    c.submit({"id": 1, "source": "camera", "snapshot": "x.jpg"})
    assert c.jobs.qsize() == 0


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
