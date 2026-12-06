#!/usr/bin/env python3
"""Detection core check: camera -> YOLO, prints detections, fps, lux and PIR zone.

Point the camera at a dog/deer picture on a phone. Target: >= 2 fps.
Run:  python scripts/detect_console.py [--seconds 60] [--clip] [--save]
  --clip  record one 10 s test clip (3 s pre-roll) to data/clips/
  --save  save the last annotated frame to data/detect_console.jpg
"""
import argparse
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app import config  # noqa: E402
from backend.app.camera import make_camera  # noqa: E402
from backend.app.detector import Tracker, draw, make_detector  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--clip", action="store_true")
    ap.add_argument("--save", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    config.ensure_dirs()
    threshold = config.load_settings()["confidence"]

    pirs = None
    try:
        from backend.app.sensors import PirPair
        pirs = PirPair(on_motion=lambda z, d, n=None: print(f"  PIR motion: {n} zone={z} direction={d}"))
    except Exception as exc:  # noqa: BLE001
        print(f"PIRs unavailable: {exc}")

    cam = make_camera()
    cam.start()
    det = make_detector()
    tracker = Tracker()

    clip_at = time.monotonic() + 4 if args.clip else None   # let the pre-roll buffer fill first
    end = time.monotonic() + args.seconds
    last_seq, last_print, frame, dets = -1, 0.0, None, []
    try:
        while time.monotonic() < end:
            last_seq, frame = cam.wait_frame(last_seq)
            if frame is None:
                continue
            dets = det.detect(frame)
            confirmed = tracker.update(dets, threshold)
            now = time.monotonic()
            if clip_at and now >= clip_at:
                path = cam.record_clip("test_" + datetime.now().strftime("%H%M%S"))
                print(f"  clip -> {path}")
                clip_at = None
            if confirmed:
                print(f"[{datetime.now():%H:%M:%S}] CONFIRMED " +
                      ", ".join(f'{d["label"]} {d["conf"]:.0%}' for d in confirmed))
            elif dets:
                print(f"[{datetime.now():%H:%M:%S}] seen      " +
                      ", ".join(f'{d["label"]} {d["conf"]:.0%}' for d in dets))
            if now - last_print >= 2:
                lux = f"{cam.lux:.0f}" if cam.lux is not None else "?"
                print(f"  fps={det.fps:.1f}  infer={det.last_ms:.0f}ms  lux={lux}  "
                      f"night={cam.is_night}  pir={pirs.state() if pirs else '-'}")
                last_print = now
    except KeyboardInterrupt:
        pass
    finally:
        if args.save and frame is not None:
            import cv2
            out = config.DATA / "detect_console.jpg"
            cv2.imwrite(str(out), draw(frame, dets))
            print(f"Saved {out}")
        while cam.recording:
            time.sleep(0.2)
        cam.stop()
        if pirs:
            pirs.close()
        print(f"Average fps: {det.fps:.1f}")


if __name__ == "__main__":
    main()
