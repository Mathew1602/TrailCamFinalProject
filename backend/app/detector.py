"""YOLOv8n-oiv7 (NCNN) animal + person detector.

detect(frame) -> list of {"label", "conf", "box": [x1, y1, x2, y2]} (only wanted classes)
Tracker.update(dets) -> labels confirmed in CONFIRM_FRAMES consecutive frames
"""
import logging
import time
from collections import deque

from . import config

log = logging.getLogger(__name__)


class Detector:
    def __init__(self, model_path=config.MODEL_PATH, imgsz=config.IMGSZ):
        from ultralytics import YOLO

        self.model = YOLO(str(model_path), task="detect")
        self.imgsz = imgsz
        self.names = self.model.names
        self.wanted_ids = [i for i, n in self.names.items() if n in config.WANTED_CLASSES]
        self._times = deque(maxlen=20)
        log.info("Detector loaded %s (%d wanted classes)", model_path, len(self.wanted_ids))

    def detect(self, frame, min_conf=0.25):
        t0 = time.monotonic()
        result = self.model.predict(frame, imgsz=self.imgsz, conf=min_conf, classes=self.wanted_ids,
                                    verbose=False)[0]
        self._times.append(time.monotonic())
        dets = []
        for box, cls, conf in zip(result.boxes.xyxy.tolist(), result.boxes.cls.tolist(),
                                  result.boxes.conf.tolist()):
            dets.append({"label": config.normalize_label(self.names[int(cls)]),
                         "conf": round(float(conf), 3),
                         "box": [round(v) for v in box]})
        self.last_ms = (time.monotonic() - t0) * 1000
        return dets

    @property
    def fps(self):
        if len(self._times) < 2:
            return 0.0
        return (len(self._times) - 1) / (self._times[-1] - self._times[0])


class MockDetector:
    """Returns nothing; used with TRAILCAM_MOCK=1."""
    fps = 0.0
    last_ms = 0.0

    def detect(self, frame, min_conf=0.25):
        return []


def make_detector():
    return MockDetector() if config.MOCK else Detector()


class Tracker:
    """Confirms a label once it appears with conf >= threshold in N consecutive frames."""

    def __init__(self, frames=config.CONFIRM_FRAMES):
        self.frames = frames
        self.streak = {}   # label -> consecutive frame count

    def update(self, dets, threshold):
        best = {}
        for d in dets:
            if d["conf"] >= threshold and d["conf"] > best.get(d["label"], {"conf": 0})["conf"]:
                best[d["label"]] = d
        self.streak = {label: self.streak.get(label, 0) + 1 for label in best}
        return [best[label] for label, n in self.streak.items() if n >= self.frames]


def draw(frame, dets):
    """Draw boxes and labels on a copy of the frame."""
    import cv2

    out = frame.copy()
    for d in dets:
        x1, y1, x2, y2 = d["box"]
        cv2.rectangle(out, (x1, y1), (x2, y2), (0, 200, 255), 2)
        text = f'{d["label"]} {d["conf"]:.0%}'
        cv2.putText(out, text, (x1 + 3, max(y1 - 6, 14)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 3)
        cv2.putText(out, text, (x1 + 3, max(y1 - 6, 14)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 200, 255), 1)
    return out
