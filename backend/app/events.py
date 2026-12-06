"""Event orchestrator: detections / PIR -> event -> snapshot + clip -> DB -> deterrent -> alerts.

Day:   camera frame -> YOLO -> Tracker (2 consecutive frames) -> event per label.
Night: YOLO is skipped (the IR-cut camera is blind); a PIR trigger makes a
       "Motion (unidentified)" event with the zone (FAR/NEAR/BOTH) and direction.
Each label has its own cooldown (settings["cooldown_s"]) so one animal = one event.
"""
import logging
import re
import threading
import time
from datetime import datetime

import cv2

from . import bus, config, db
from .deterrent import Deterrent, in_quiet_hours
from .detector import Tracker, draw

log = logging.getLogger(__name__)


def _slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "event"


class EventManager:
    def __init__(self, camera, detector, pirs=None, deterrent=None):
        self.camera = camera
        self.detector = detector
        self.pirs = pirs
        self.deterrent = deterrent or Deterrent()
        self.tracker = Tracker()
        self.notifiers = []          # fn(event: dict, alert: bool), called in a background thread
        self.night_override = None   # None = use the camera's lux; True/False forces night/day
        self.last_dets = []
        self._last = {}              # label -> monotonic time of its last event
        self._lock = threading.Lock()
        self._running = False
        self._thread = None
        if pirs is not None:
            pirs.on_motion = self._on_pir

    # ---------- lifecycle ----------
    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="events", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=3)
        self.deterrent.stop()

    def add_notifier(self, fn):
        self.notifiers.append(fn)

    @property
    def is_night(self) -> bool:
        return self.camera.is_night if self.night_override is None else self.night_override

    # ---------- inputs ----------
    def _loop(self):
        last_seq = -1
        while self._running:
            try:
                last_seq, frame = self.camera.wait_frame(last_seq, timeout=1.0)
                if frame is None:
                    continue
                if self.is_night:
                    self.tracker.update([], 1.0)      # reset streaks
                    self.last_dets = []
                    continue
                threshold = config.load_settings()["confidence"]
                dets = self.detector.detect(frame)
                self.last_dets = dets
                for d in self.tracker.update(dets, threshold):
                    self.trigger(d["label"], d["conf"], "camera", frame=frame, dets=dets)
            except Exception:  # noqa: BLE001 - keep the loop alive
                log.exception("Detection loop error")
                time.sleep(0.5)

    def _on_pir(self, zone, direction):
        if not self.is_night:
            return              # daytime: the camera decides, PIR alone is too noisy
        self.trigger(config.MOTION_LABEL, None, "pir", zone=zone, direction=direction)

    # ---------- events ----------
    def trigger(self, label, conf=None, source="camera", zone=None, direction=None,
                frame=None, dets=None, force=False):
        """Create an event unless the label is cooling down. Returns the event dict or None."""
        settings = config.load_settings()
        now = time.monotonic()
        with self._lock:
            last = self._last.get(label)
            if not force and last is not None and now - last < settings["cooldown_s"]:
                return None
            self._last[label] = now

        ts = time.time()
        name = f"{datetime.fromtimestamp(ts):%Y%m%d-%H%M%S}_{_slug(label)}"
        if zone is None and self.pirs is not None:
            zone = self.pirs.zone()

        snapshot = None
        if frame is None:
            frame = self.camera.latest_frame()
        if frame is None:                       # camera just started: wait briefly for a first frame
            _, frame = self.camera.wait_frame(-1, timeout=1.0)
        if frame is not None:
            config.SNAPSHOTS.mkdir(parents=True, exist_ok=True)
            img = draw(frame, dets) if dets else frame
            if cv2.imwrite(str(config.SNAPSHOTS / f"{name}.jpg"), img):
                snapshot = f"{name}.jpg"

        if source == "camera":
            self._save_full(name)

        clip = None
        try:
            path = self.camera.record_clip(name)
            clip = path.name if path else None
        except Exception:  # noqa: BLE001
            log.exception("Clip recording failed")

        if label == config.MOTION_LABEL:
            wanted = settings.get("alert_on_motion", True)
        else:
            wanted = label in settings["alert_species"]
        quiet = in_quiet_hours(settings)
        if wanted and not quiet:
            self.deterrent.fire()

        event_id = db.add_event(ts=ts, label=label, conf=conf, source=source, zone=zone,
                                direction=direction, snapshot=snapshot, clip=clip,
                                alerted=int(wanted))
        event = db.get_event(event_id)
        log.info("Event #%d %s conf=%s source=%s zone=%s alert=%s quiet=%s",
                 event_id, label, conf, source, zone, wanted, quiet)
        bus.publish({"type": "event", "event": event, "alert": wanted})
        for fn in self.notifiers:
            threading.Thread(target=self._notify, args=(fn, event, wanted), daemon=True).start()
        return event

    def _save_full(self, name):
        """Clean full-resolution still (no boxes) for SpeciesNet: snapshots/<name>.full.jpg"""
        capture = getattr(self.camera, "capture_main", None)
        try:
            full = capture(1.0) if capture else None
        except Exception:  # noqa: BLE001
            log.exception("Full-resolution capture failed")
            full = None
        if full is None:
            full = self.camera.latest_frame()
        if full is not None:
            cv2.imwrite(str(config.SNAPSHOTS / f"{name}.full.jpg"), full, [cv2.IMWRITE_JPEG_QUALITY, 92])

    @staticmethod
    def _notify(fn, event, alert):
        try:
            fn(event, alert)
        except Exception:  # noqa: BLE001
            log.exception("Notifier %s failed", getattr(fn, "__name__", fn))

    def status(self) -> dict:
        return {
            "night": self.is_night,
            "night_override": self.night_override,
            "fps": round(self.detector.fps, 1),
            "infer_ms": round(getattr(self.detector, "last_ms", 0.0), 1),
            "detections": self.last_dets,
            "deterrent_active": self.deterrent.active,
        }
