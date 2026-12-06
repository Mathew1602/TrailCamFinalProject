"""Camera: one Picamera2 instance shared by detection, the live stream and clips.

  main  1280x720  -> H.264 encoder -> CircularOutput2 (3 s pre-roll) -> mp4 clips
  lores 640x352   -> numpy frame for YOLO + JPEG for the MJPEG stream
  Lux metadata    -> night mode (the IR-cut camera is blind in the dark)
"""
import logging
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from . import config

log = logging.getLogger(__name__)


class _NightTracker:
    """Night when lux stays below night_lux for NIGHT_DEBOUNCE_S; day again above night_lux*hysteresis."""

    def __init__(self):
        self.is_night = False
        self._since = None

    def update(self, lux):
        if lux is None:
            return self.is_night
        threshold = config.load_settings()["night_lux"]
        crossing = lux < threshold if not self.is_night else lux > threshold * config.NIGHT_HYSTERESIS
        now = time.monotonic()
        if not crossing:
            self._since = None
        elif self._since is None:
            self._since = now
        elif now - self._since >= config.NIGHT_DEBOUNCE_S:
            self.is_night = not self.is_night
            self._since = None
            log.info("Night mode %s (lux=%.1f)", "ON" if self.is_night else "OFF", lux)
        return self.is_night


class Camera:
    def __init__(self):
        self._lock = threading.Lock()
        self._frame = None          # latest lores frame (BGR numpy)
        self._jpeg = None           # latest lores frame as JPEG bytes
        self._seq = 0               # frame counter, lets readers wait for a new frame
        self._cond = threading.Condition(self._lock)
        self.lux = None
        self._night = _NightTracker()
        self._running = False
        self._thread = None
        self._clip_lock = threading.Lock()
        self._clip_path = None      # mp4 currently being recorded
        self._clip_until = 0.0
        self.on_clip_done = None    # fn(path) called after each clip is saved
        self._want_main = False     # set by capture_main(): grab one full-res frame
        self._main = None

    # ---------- lifecycle ----------
    def start(self):
        from picamera2 import Picamera2
        from picamera2.encoders import H264Encoder
        from picamera2.outputs import CircularOutput2

        tuning = None
        try:
            tuning = Picamera2.load_tuning_file(config.TUNING_FILE)
        except Exception as exc:  # noqa: BLE001
            log.warning("Tuning file %s not loaded: %s", config.TUNING_FILE, exc)
        self.cam = Picamera2(tuning=tuning) if tuning else Picamera2()
        cfg = self.cam.create_video_configuration(
            transform=config.camera_transform(),         # 180° when mounted upside down
            main={"size": config.MAIN_SIZE, "format": "YUV420"},
            lores={"size": config.LORES_SIZE, "format": "RGB888"},   # RGB888 = BGR byte order, what cv2/YOLO want
            controls={"FrameRate": config.FRAMERATE},
            buffer_count=6,
        )
        self.cam.configure(cfg)
        self.encoder = H264Encoder(bitrate=3_000_000, repeat=True, iperiod=config.FRAMERATE)
        self.circular = CircularOutput2(buffer_duration_ms=config.CLIP_PREROLL_S * 1000)
        self.cam.start_recording(self.encoder, self.circular)
        self._running = True
        self._thread = threading.Thread(target=self._grab_loop, name="camera", daemon=True)
        self._thread.start()
        log.info("Camera started: main %s, lores %s @ %d fps, rotate 180=%s", config.MAIN_SIZE, config.LORES_SIZE,
                 config.FRAMERATE, config.load_settings().get("camera_rotate_180", True))

    def restart(self):
        """Stop and start again (e.g. to apply a new rotation). Readers keep working afterwards."""
        log.info("Restarting camera")
        self.stop()
        self.start()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)
        self._finish_clip()
        try:
            self.cam.stop_recording()
            self.cam.close()
        except Exception:  # noqa: BLE001
            pass

    def _grab_loop(self):
        while self._running:
            try:
                request = self.cam.capture_request()
                main = None
                try:
                    frame = request.make_array("lores")
                    meta = request.get_metadata()
                    if self._want_main:
                        main = request.make_array("main")
                finally:
                    request.release()
                if main is not None:
                    bgr = cv2.cvtColor(main, cv2.COLOR_YUV2BGR_I420)
                    with self._cond:
                        self._main = bgr
                        self._want_main = False
                        self._cond.notify_all()
            except Exception as exc:  # noqa: BLE001
                log.error("Camera capture failed: %s", exc)
                time.sleep(0.5)
                continue
            self._publish(frame, meta.get("Lux"))
            self._check_clip()

    def _publish(self, frame, lux):
        ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, config.STREAM_JPEG_QUALITY])
        with self._cond:
            self._frame = frame
            self._jpeg = jpg.tobytes() if ok else self._jpeg
            self.lux = lux
            self._seq += 1
            self._cond.notify_all()
        self._night.update(lux)

    # ---------- readers ----------
    @property
    def is_night(self):
        return self._night.is_night

    def latest_frame(self):
        with self._lock:
            return None if self._frame is None else self._frame.copy()

    def wait_frame(self, last_seq=-1, timeout=2.0):
        """Block until a frame newer than last_seq arrives. Returns (seq, frame)."""
        with self._cond:
            self._cond.wait_for(lambda: self._seq != last_seq and self._frame is not None, timeout=timeout)
            return self._seq, (None if self._frame is None else self._frame.copy())

    def capture_main(self, timeout=1.0):
        """One full-resolution (MAIN_SIZE) BGR frame without boxes, or None on timeout."""
        with self._cond:
            self._main = None
            self._want_main = True
            self._cond.wait_for(lambda: self._main is not None, timeout=timeout)
            frame, self._main = self._main, None
            self._want_main = False
            return frame

    def wait_jpeg(self, last_seq=-1, timeout=2.0):
        with self._cond:
            self._cond.wait_for(lambda: self._seq != last_seq and self._jpeg is not None, timeout=timeout)
            return self._seq, self._jpeg

    # ---------- clips ----------
    def record_clip(self, name: str) -> Path:
        """Start (or extend) a clip: pre-roll from the ring buffer + the rest live.

        If a clip is already recording, that clip is returned instead of a new one.
        """
        from picamera2.outputs import PyavOutput

        with self._clip_lock:
            if self._clip_path is not None:
                return self._clip_path
            config.CLIPS.mkdir(parents=True, exist_ok=True)
            path = config.CLIPS / f"{name}.mp4"
            self.circular.open_output(PyavOutput(str(path)))
            self._clip_path = path
            # CircularOutput2 writes frames PREROLL_S late, so the file covers
            # [now - preroll, close - preroll]: keep it open for the full clip length.
            self._clip_until = time.monotonic() + config.CLIP_LENGTH_S
            log.info("Recording clip %s", path.name)
            return path

    def _check_clip(self):
        if self._clip_path is not None and time.monotonic() >= self._clip_until:
            self._finish_clip()

    def _finish_clip(self):
        with self._clip_lock:
            if self._clip_path is None:
                return
            try:
                self.circular.close_output()
            except Exception as exc:  # noqa: BLE001
                log.error("Closing clip failed: %s", exc)
            log.info("Clip saved %s", self._clip_path.name)
            path, self._clip_path = self._clip_path, None
        if self.on_clip_done:
            threading.Thread(target=self.on_clip_done, args=(path,), name="clip-done", daemon=True).start()

    @property
    def recording(self):
        return self._clip_path is not None


class MockCamera(Camera):
    """Synthetic frames for running the app without a camera (TRAILCAM_MOCK=1)."""

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._mock_loop, name="camera", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False

    def _mock_loop(self):
        w, h = config.LORES_SIZE
        x = 0
        while self._running:
            frame = np.full((h, w, 3), 40, np.uint8)
            cv2.circle(frame, (x % w, h // 2), 30, (0, 160, 255), -1)
            cv2.putText(frame, time.strftime("MOCK %H:%M:%S"), (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                        (255, 255, 255), 2)
            x += 8
            self._publish(frame, 100.0)
            time.sleep(1 / config.FRAMERATE)

    def record_clip(self, name):
        return None

    def capture_main(self, timeout=1.0):
        return None


def make_camera() -> Camera:
    return MockCamera() if config.MOCK else Camera()
