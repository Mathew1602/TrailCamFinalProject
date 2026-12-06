"""Event orchestrator: detections / PIR -> event -> snapshot + clip -> DB -> deterrent -> alerts.

Day:   camera frame -> YOLO -> Tracker (2 consecutive frames) -> event per label.
       YOLO only runs while the PIRs have "armed" it (settings["ml_trigger"]):
         approach = FAR fired, then NEAR within approach_window_s (default)
         any      = any PIR motion
         always   = YOLO on every frame (also the fallback when the PIRs are missing)
       It stays armed ml_active_s after the last PIR motion.
Night: YOLO is skipped (the IR-cut camera is blind); a PIR trigger makes a
       "Motion (unidentified)" event with the zone (FAR/NEAR/BOTH) and direction.
Day PIR motion also makes "Far motion" (FAR only) / "Close motion" (NEAR or BOTH)
       events: push + page banner, buzzer/light only if motion_deterrent_close.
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
        self._pir_last = {"FAR": 0.0, "NEAR": 0.0}   # monotonic time of each sensor's last trigger
        self._armed_until = 0.0
        self.armed_reason = None
        self._armed_at = None        # monotonic time detection was armed
        self.ml_frames = 0           # YOLO frames run since armed
        self._was_night = None
        self._running = False
        self._thread = None
        if pirs is not None:
            pirs.on_motion = self._on_pir
            pirs.on_clear = self._on_pir_clear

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
                night = self.is_night
                if night != self._was_night:
                    self._was_night = night
                    self._publish_ml()
                if not self.tracking or night or not self.ml_active():
                    self.tracker.update([], 1.0)      # reset streaks
                    self.last_dets = []
                    continue
                threshold = config.load_settings()["confidence"]
                dets = self.detector.detect(frame)
                self.ml_frames += 1
                self.last_dets = dets
                for d in self.tracker.update(dets, threshold):
                    self.trigger(d["label"], d["conf"], "camera", frame=frame, dets=dets)
            except Exception:  # noqa: BLE001 - keep the loop alive
                log.exception("Detection loop error")
                time.sleep(0.5)

    def _pir_active(self) -> dict:
        try:
            return self.pirs.state() if self.pirs is not None else {}
        except Exception:  # noqa: BLE001
            return {}

    @property
    def tracking(self) -> bool:
        return bool(config.load_settings().get("tracking_enabled", True))

    def set_tracking(self, enabled: bool):
        """Stop/enable tracking (saved in settings, so it survives a restart)."""
        config.save_settings({"tracking_enabled": bool(enabled)})
        if not enabled:
            self._armed_until = 0.0
            self.armed_reason = None
            self._armed_at = None
            self.tracker.update([], 1.0)
            self.last_dets = []
            self.deterrent.stop()
        log.info("Tracking %s", "enabled" if enabled else "stopped")
        self._publish_ml()

    def ml_mode(self) -> str:
        mode = config.load_settings().get("ml_trigger", "approach")
        return "always" if self.pirs is None else mode     # no PIRs: never blind the camera

    def ml_active(self) -> bool:
        """Should YOLO run on this frame?"""
        mode = self.ml_mode()
        if mode == "always":
            return True
        now = time.monotonic()
        if now < self._armed_until:
            return True
        if self._armed_until and any(self._pir_active().values()):
            # still something moving in front of the PIRs: stay armed
            self._armed_until = now + float(config.load_settings().get("ml_active_s", 10))
            return True
        if self._armed_until:
            log.info("Detection idle (no PIR motion, ran %d frames)", self.ml_frames)
            self._armed_until = 0.0
            self.armed_reason = None
            self._armed_at = None
            self._publish_ml()
        return False

    def _arm(self, reason):
        first = not self._armed_until
        self._armed_until = time.monotonic() + float(config.load_settings().get("ml_active_s", 10))
        if first:
            log.info("Detection armed: %s", reason)
            self.armed_reason = reason
            self._armed_at = time.monotonic()
            self.ml_frames = 0
            self._publish_ml()

    def ml_state(self) -> dict:
        """What the website shows: is the AI model running right now, and why."""
        night = self.is_night
        mode = self.ml_mode()
        tracking = self.tracking
        active = tracking and (not night) and (mode == "always" or bool(self._armed_until))
        return {
            "tracking": tracking,
            "ml_active": active,
            "ml_mode": mode,
            "armed_reason": self.armed_reason if active else None,
            "ml_since": round(time.monotonic() - self._armed_at, 1) if active and self._armed_at else None,
            "ml_frames": self.ml_frames if active and mode != "always" else None,
            "night": night,
        }

    def _publish_ml(self):
        bus.publish({"type": "ml", **self.ml_state()})

    def _publish_pir(self, name=None, zone=None):
        bus.publish({"type": "pir", "pir": self._pir_active(), "name": name, "zone": zone})

    def _on_pir_clear(self, name=None):
        self._publish_pir(name)

    def _on_pir(self, zone, direction, name=None):
        """PIR callback (gpiozero thread). name = the sensor that just fired (FAR/NEAR)."""
        name = name or (zone if zone in ("FAR", "NEAR") else None)
        now = time.monotonic()
        far_before = self._pir_last["FAR"]
        if name:
            self._pir_last[name] = now
        settings = config.load_settings()
        self._publish_pir(name, zone)          # PIR lights keep working while paused
        if not settings.get("tracking_enabled", True):
            return

        if self.is_night:   # the camera is blind: the PIR event is the detection
            self.trigger(config.MOTION_LABEL, None, "pir", zone=zone, direction=direction)
            return

        self._gate(name, zone, now, far_before, settings)       # arm YOLO first (fast)
        # Daytime motion alerts: FAR only = far motion; NEAR or BOTH = close motion
        close = zone in ("NEAR", "BOTH")
        if close and settings.get("motion_alert_close", True):
            self.trigger(config.MOTION_CLOSE, None, "pir", zone=zone, direction=direction)
        elif zone == "FAR" and settings.get("motion_alert_far", True):
            self.trigger(config.MOTION_FAR, None, "pir", zone=zone, direction=direction)

    def _gate(self, name, zone, now, far_before, settings):
        mode = settings.get("ml_trigger", "approach")
        if mode == "always":
            return
        if self._armed_until:
            self._arm(f"motion {name or zone}")          # any motion while armed restarts the timer
        elif mode == "any":
            self._arm(f"PIR {name or zone}")
        elif mode == "approach" and name == "NEAR":
            window = float(settings.get("approach_window_s", 5))
            far_now = self._pir_active().get("FAR", False)
            if far_now or (far_before and now - far_before <= window):
                self._arm("approach FAR -> NEAR")

    # ---------- events ----------
    def trigger(self, label, conf=None, source="camera", zone=None, direction=None,
                frame=None, dets=None, force=False):
        """Create an event unless the label is cooling down. Returns the event dict or None."""
        settings = config.load_settings()
        if not force and not settings.get("tracking_enabled", True):
            return None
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

        # siren  = buzzer + light + full-screen flash/siren on open pages
        # notify = push notification + on-page banner (+ "alert" tag in the gallery)
        if label == config.MOTION_LABEL:                        # night PIR
            siren = notify = settings.get("alert_on_motion", True)
        elif label == config.MOTION_CLOSE:
            siren, notify = settings.get("motion_deterrent_close", False), True
        elif label == config.MOTION_FAR:
            siren, notify = False, True
        else:
            siren = notify = label in settings["alert_species"]
        quiet = in_quiet_hours(settings)
        if siren and not quiet:
            self.deterrent.fire()

        event_id = db.add_event(ts=ts, label=label, conf=conf, source=source, zone=zone,
                                direction=direction, snapshot=snapshot, clip=clip,
                                alerted=int(notify))
        event = db.get_event(event_id)
        log.info("Event #%d %s conf=%s source=%s zone=%s siren=%s notify=%s quiet=%s",
                 event_id, label, conf, source, zone, siren, notify, quiet)
        bus.publish({"type": "event", "event": event, "alert": siren, "notify": notify})
        for fn in self.notifiers:
            threading.Thread(target=self._notify, args=(fn, event, notify), daemon=True).start()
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
            **self.ml_state(),
        }
