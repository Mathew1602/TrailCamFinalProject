#!/usr/bin/env python3
"""Run the YOLO detector on still images (no camera needed).

Run:  python scripts/detect_image.py IMAGE [IMAGE ...] [--out data/detect_image.jpg]
Prints every wanted label (animals + Person) with its confidence and the time per image.
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cv2  # noqa: E402

from backend.app import config  # noqa: E402
from backend.app.detector import Detector, draw  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("images", nargs="+")
    ap.add_argument("--out", help="save the annotated last image here")
    args = ap.parse_args()
    threshold = config.load_settings()["confidence"]

    det = Detector()
    found_any = False
    frame, dets = None, []
    for path in args.images:
        frame = cv2.imread(path)
        if frame is None:
            print(f"{path}: cannot read image")
            continue
        det.detect(frame)                       # warm-up, first call is slower
        t0 = time.monotonic()
        dets = det.detect(frame)
        ms = (time.monotonic() - t0) * 1000
        print(f"{path}: {len(dets)} detections in {ms:.0f} ms")
        for d in sorted(dets, key=lambda d: -d["conf"]):
            mark = "*" if d["conf"] >= threshold else " "
            print(f"  {mark} {d['label']:<20} {d['conf']:.0%}  box={d['box']}")
        found_any = found_any or any(d["conf"] >= threshold for d in dets)
    if args.out and frame is not None:
        cv2.imwrite(args.out, draw(frame, dets))
        print(f"Saved {args.out}")
    print(f"(* = at or above the alert confidence {threshold:.0%})")
    return 0 if found_any else 1


if __name__ == "__main__":
    sys.exit(main())
