#!/usr/bin/env python3
"""Events check: camera + YOLO + PIRs + deterrent -> events in the DB, snapshots and clips.

Run:  python scripts/events_console.py [--seconds 30] [--inject Dog] [--night] [--pir FAR]
  --inject LABEL  create one event for LABEL after the pre-roll fills (no animal needed)
  --night         force night mode (YOLO off, PIR makes "Motion (unidentified)" events)
  --pir ZONE      simulate one PIR trigger in ZONE (FAR/NEAR/BOTH); with --night it makes an event
  --approach      simulate FAR then NEAR, which arms YOLO (settings["ml_trigger"] = "approach")
Real animals and real PIR triggers also create events while it runs.
"""
import argparse
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app import config, db  # noqa: E402
from backend.app.camera import make_camera  # noqa: E402
from backend.app.detector import make_detector  # noqa: E402
from backend.app.events import EventManager  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=30)
    ap.add_argument("--inject")
    ap.add_argument("--night", action="store_true")
    ap.add_argument("--pir", choices=["FAR", "NEAR", "BOTH"])
    ap.add_argument("--approach", action="store_true",
                    help="simulate FAR then NEAR (arms YOLO in the default 'approach' mode)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    config.ensure_dirs()
    db.init()

    pirs = None
    if not config.MOCK:
        try:
            from backend.app.sensors import PirPair
            pirs = PirPair()
        except Exception as exc:  # noqa: BLE001
            print(f"PIRs unavailable: {exc}")

    cam = make_camera()
    cam.start()
    manager = EventManager(cam, make_detector(), pirs)
    if args.night:
        manager.night_override = True
    manager.start()
    started = time.time()

    time.sleep(config.CLIP_PREROLL_S + 1)       # let the pre-roll buffer fill
    if args.inject:
        manager.trigger(args.inject, 0.99, "camera", force=True)
    if args.pir:
        manager._on_pir(args.pir, None, args.pir if args.pir != "BOTH" else None)
    if args.approach:
        print(f"Detection before: active={manager.ml_active()} mode={manager.ml_mode()}")
        manager._on_pir("FAR", None, "FAR")
        time.sleep(1)
        manager._on_pir("BOTH", "approaching", "NEAR")
        print(f"Detection after FAR -> NEAR: active={manager.ml_active()} ({manager.armed_reason})")

    try:
        time.sleep(max(0, args.seconds - (time.time() - started)))
    except KeyboardInterrupt:
        pass
    finally:
        manager.stop()
        while cam.recording:
            time.sleep(0.2)
        cam.stop()
        if pirs:
            pirs.close()

    print("\nEvents from this run:")
    for ev in reversed(db.list_events(limit=50)):
        if ev["ts"] < started:
            continue
        snap = config.SNAPSHOTS / ev["snapshot"] if ev["snapshot"] else None
        clip = config.CLIPS / ev["clip"] if ev["clip"] else None
        size = lambda p: f"{p.stat().st_size // 1024} KB" if p and p.exists() else "missing"  # noqa: E731
        print(f"  #{ev['id']} {ev['label']} conf={ev['conf']} source={ev['source']} zone={ev['zone']} "
              f"alerted={ev['alerted']}  snapshot={size(snap)}  clip={ev['clip']} ({size(clip)})")


if __name__ == "__main__":
    main()
