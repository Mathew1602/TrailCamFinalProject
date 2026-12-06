"""SpeciesNet background refinement of camera events.

YOLO (OIV7) gives a fast, coarse label ("Dog"). SpeciesNet (Google, 2,000+ labels,
geofenced to Canada) re-checks the clean full-res still in the background and
may refine it ("Coyote"). It runs in a separate process from .venv-speciesnet
(scripts/speciesnet_worker.py) and only when settings["speciesnet_enabled"] is on.
"""
import json
import logging
import queue
import subprocess
import threading

from . import bus, config, db

log = logging.getLogger(__name__)
PYTHON = config.ROOT / ".venv-speciesnet" / "bin" / "python"
WORKER = config.ROOT / "scripts" / "speciesnet_worker.py"
MIN_SCORE = 0.5


def available() -> bool:
    return not config.MOCK and PYTHON.exists() and WORKER.exists()


class Classifier:
    def __init__(self, on_refined=None, python=PYTHON, worker=WORKER):
        self.python, self.worker = python, worker
        self.on_refined = on_refined        # fn(event) when the label changes (follow-up push)
        self.jobs = queue.Queue(maxsize=50)
        self.proc = None
        self.ready = False
        self.last_ms = None
        self.done = 0
        self._running = False
        self._thread = None

    # ---------- lifecycle ----------
    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="speciesnet", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        self.jobs.put(None)
        if self.proc:
            self.proc.terminate()

    def _spawn(self):
        log.info("Starting SpeciesNet worker")
        self.proc = subprocess.Popen([str(self.python), str(self.worker)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     text=True, bufsize=1, cwd=str(config.ROOT))
        for line in self.proc.stdout:            # wait for {"ready": true}
            if json.loads(line).get("ready"):
                self.ready = True
                log.info("SpeciesNet ready")
                return
        raise RuntimeError("SpeciesNet worker exited during start-up")

    # ---------- jobs ----------
    def submit(self, event: dict, alert: bool = False):
        """EventManager notifier: queue camera events that have a snapshot."""
        if event.get("source") != "camera" or not event.get("snapshot"):
            return
        if not config.load_settings().get("speciesnet_enabled"):
            return
        try:
            self.jobs.put_nowait(event["id"])
        except queue.Full:
            log.warning("SpeciesNet queue full, skipping event %s", event["id"])

    def _loop(self):
        while self._running:
            event_id = self.jobs.get()
            if event_id is None:
                break
            try:
                if self.proc is None or self.proc.poll() is not None:
                    self.ready = False
                    self._spawn()
                self._classify(event_id)
            except Exception:  # noqa: BLE001
                log.exception("SpeciesNet failed for event %s", event_id)
                if self.proc and self.proc.poll() is None:
                    self.proc.kill()
                self.proc = None

    def _classify(self, event_id):
        event = db.get_event(event_id)
        if not event or not event.get("snapshot"):
            return
        full = config.SNAPSHOTS / event["snapshot"].replace(".jpg", ".full.jpg")
        path = full if full.exists() else config.SNAPSHOTS / event["snapshot"]
        self.proc.stdin.write(json.dumps({"id": event_id, "path": str(path)}) + "\n")
        self.proc.stdin.flush()
        reply = json.loads(self.proc.stdout.readline() or "{}")
        if reply.get("id") != event_id:
            raise RuntimeError(f"bad worker reply: {reply}")
        if reply.get("error"):
            log.warning("SpeciesNet error for event %s: %s", event_id, reply["error"])
            return
        self.last_ms, self.done = reply.get("ms"), self.done + 1
        label, score = reply.get("label"), reply.get("score") or 0
        log.info("SpeciesNet event %s: %s %.0f%% (%s ms, raw %s)", event_id, label, score * 100,
                 reply.get("ms"), reply.get("raw"))
        if not label or score < MIN_SCORE:
            return
        db.update_event(event_id, refined_label=label, refined_conf=score)
        event = db.get_event(event_id)
        bus.publish({"type": "update", "event": event})
        if label.lower() != event["label"].lower() and self.on_refined:
            self.on_refined(event)

    def status(self) -> dict:
        return {"available": available(), "enabled": bool(config.load_settings().get("speciesnet_enabled")),
                "ready": self.ready, "queued": self.jobs.qsize(), "done": self.done, "last_ms": self.last_ms}
