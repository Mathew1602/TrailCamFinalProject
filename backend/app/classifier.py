"""SpeciesNet background refinement of camera events.

YOLO (OIV7) gives a fast, coarse label ("Dog"). SpeciesNet (Google, 2,000+ labels,
geofenced to Canada) re-checks the clean full-res still in the background and
may refine it ("Coyote"). It runs in a separate process from .venv-speciesnet
(scripts/speciesnet_worker.py) and only when settings["speciesnet_enabled"] is on.

Each image takes ~20-35 s and slows YOLO down, so new events are only marked
species_status='pending' while tracking is on. Stopping tracking on the website calls
process_pending(); enabling it again calls pause() (the photo in progress finishes first).
"""
import json
import logging
import queue
import subprocess
import threading
import time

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
        self.jobs = queue.Queue(maxsize=500)
        self.proc = None
        self.ready = False
        self.last_ms = None
        self.done = 0
        self.current = None                 # {"id", "label", "started"} while a photo is being checked
        self._queued = set()
        self._lock = threading.Lock()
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
        """EventManager notifier: mark camera events with a snapshot as waiting for SpeciesNet."""
        if event.get("source") != "camera" or not event.get("snapshot"):
            return
        if not config.load_settings().get("speciesnet_enabled"):
            return
        db.update_event(event["id"], species_status="pending")
        self._publish_event(event["id"])
        if not self._tracking():                 # tracking already stopped: run it now
            self.process_pending()
        else:
            self.publish()

    def process_pending(self):
        """Tracking was stopped: queue every waiting photo."""
        added = 0
        with self._lock:
            for event_id in db.pending_species():
                if event_id in self._queued or (self.current and self.current["id"] == event_id):
                    continue
                try:
                    self.jobs.put_nowait(event_id)
                except queue.Full:
                    log.warning("SpeciesNet queue full")
                    break
                self._queued.add(event_id)
                added += 1
        if added:
            log.info("SpeciesNet: %d photos queued", added)
        self.publish()

    def pause(self):
        """Tracking was enabled: drop queued jobs (they stay 'pending'); the current photo finishes."""
        with self._lock:
            while True:
                try:
                    item = self.jobs.get_nowait()
                except queue.Empty:
                    break
                if item is None:                 # keep a stop() request
                    self.jobs.put(None)
                    break
            self._queued.clear()
        self.publish()

    @staticmethod
    def _tracking() -> bool:
        return bool(config.load_settings().get("tracking_enabled", True))

    def _loop(self):
        while self._running:
            event_id = self.jobs.get()
            if event_id is None:
                break
            with self._lock:
                self._queued.discard(event_id)
            if self._tracking():                 # tracking came back on: leave it pending
                continue
            event = db.get_event(event_id)
            if not event or event.get("species_status") not in ("pending", "running"):
                continue
            self.current = {"id": event_id, "label": event["label"], "started": time.time()}
            db.update_event(event_id, species_status="running")
            self._publish_event(event_id)
            self.publish()
            status = "error"
            try:
                if self.proc is None or self.proc.poll() is not None:
                    self.ready = False
                    self._spawn()
                status = self._classify(event_id)
            except Exception:  # noqa: BLE001
                log.exception("SpeciesNet failed for event %s", event_id)
                if self.proc and self.proc.poll() is None:
                    self.proc.kill()
                self.proc = None
            finally:
                self.current = None
                if db.get_event(event_id):       # may have been deleted meanwhile
                    db.update_event(event_id, species_status=status)
                    self._publish_event(event_id)
                self.publish()

    def _classify(self, event_id) -> str:
        event = db.get_event(event_id)
        if not event or not event.get("snapshot"):
            return "error"
        full = config.SNAPSHOTS / event["snapshot"].replace(".jpg", ".full.jpg")
        path = full if full.exists() else config.SNAPSHOTS / event["snapshot"]
        if not path.exists():
            return "error"
        self.proc.stdin.write(json.dumps({"id": event_id, "path": str(path)}) + "\n")
        self.proc.stdin.flush()
        reply = json.loads(self.proc.stdout.readline() or "{}")
        if reply.get("id") != event_id:
            raise RuntimeError(f"bad worker reply: {reply}")
        if reply.get("error"):
            log.warning("SpeciesNet error for event %s: %s", event_id, reply["error"])
            return "error"
        self.last_ms, self.done = reply.get("ms"), self.done + 1
        label, score = reply.get("label"), reply.get("score") or 0
        log.info("SpeciesNet event %s: %s %.0f%% (%s ms, raw %s)", event_id, label, score * 100,
                 reply.get("ms"), reply.get("raw"))
        if not label or score < MIN_SCORE:
            return "done"
        db.update_event(event_id, refined_label=label, refined_conf=score, species_status="done")
        event = db.get_event(event_id)
        if label.lower() != event["label"].lower() and self.on_refined:
            self.on_refined(event)
        return "done"

    # ---------- status for the website ----------
    @staticmethod
    def _publish_event(event_id):
        event = db.get_event(event_id)
        if event:
            bus.publish({"type": "update", "event": event})

    def publish(self):
        bus.publish({"type": "speciesnet", **self.status()})

    def status(self) -> dict:
        cur = self.current
        pending = db.count_species("pending", "running")
        tracking = self._tracking()
        return {"available": available(), "enabled": bool(config.load_settings().get("speciesnet_enabled")),
                "ready": self.ready, "queued": self.jobs.qsize(), "done": self.done, "last_ms": self.last_ms,
                "pending": pending, "tracking": tracking, "processing": cur is not None,
                "paused": tracking and pending > 0,
                "current": None if cur is None else {"id": cur["id"], "label": cur["label"],
                                                     "secs": round(time.time() - cur["started"])}}
