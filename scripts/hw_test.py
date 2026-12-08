#!/usr/bin/env python3
"""Quick check of every trail-camera part.

  PIR FAR   GPIO17 (pin 11)
  PIR NEAR  GPIO27 (pin 13)
  Buzzer    GPIO22 (pin 15)  via NPN transistor, 1k base resistor
  Light     GPIO23 (pin 16)  via NPN transistor, 680R base resistor
  Camera    CSI port (IMX708)

The buzzer and light pins are not wired yet (Note to self)

Run:  python3 scripts/hw_test.py [--pir-seconds 20]
"""
import argparse
import time
from pathlib import Path

from gpiozero import LED, Buzzer, MotionSensor

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

results = {}


def test_outputs():
    buzzer = Buzzer(22)
    light = LED(23)
    print("Buzzer (GPIO22): 3 beeps...")
    buzzer.beep(on_time=0.2, off_time=0.2, n=3, background=False)
    print("Light (GPIO23): 2 slow flashes (2 s on, 2 s off)...")
    light.blink(on_time=2, off_time=2, n=2, background=False)
    buzzer.close()
    light.close()
    results["buzzer"] = "toggled (check by ear once wired)"
    results["light"] = "toggled (check by eye once wired)"


def test_camera():
    try:
        from picamera2 import Picamera2
    except ImportError:
        results["camera"] = "SKIP (picamera2 not importable)"
        return
    DATA.mkdir(exist_ok=True)
    out = DATA / "hw_test.jpg"
    try:
        from libcamera import Transform
        cam = Picamera2()
        # same 180° flip as the app (backend/app/config.py: camera_rotate_180), camera mounted upside down
        cam.configure(cam.create_still_configuration(main={"size": (1920, 1080)},
                                                     transform=Transform(hflip=1, vflip=1)))
        cam.start()
        time.sleep(2)
        meta = cam.capture_metadata()
        cam.capture_file(str(out))
        cam.stop()
        cam.close()
        lux = meta.get("Lux")
        results["camera"] = f"PASS ({out}, {out.stat().st_size // 1024} KB, lux={lux:.0f})" if lux is not None \
            else f"PASS ({out})"
    except Exception as exc:  # noqa: BLE001
        results["camera"] = f"FAIL ({exc})"


def test_pirs(seconds):
    sensors = {"PIR FAR (GPIO17)": MotionSensor(17), "PIR NEAR (GPIO27)": MotionSensor(27)}
    seen = {name: False for name in sensors}

    def make_cb(name):
        def cb():
            if not seen[name]:
                print(f"  motion: {name}")
            seen[name] = True
        return cb

    for name, s in sensors.items():
        s.when_motion = make_cb(name)
        if s.motion_detected:
            seen[name] = True
    print(f"Wave in front of BOTH PIRs within {seconds}s...")
    end = time.monotonic() + seconds
    while time.monotonic() < end and not all(seen.values()):
        time.sleep(0.1)
    for name, s in sensors.items():
        results[name] = "PASS" if seen[name] else "no motion seen"
        s.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pir-seconds", type=int, default=20)
    ap.add_argument("--skip-pir", action="store_true")
    args = ap.parse_args()

    test_outputs()
    test_camera()
    if not args.skip_pir:
        test_pirs(args.pir_seconds)

    print("\n=== Results ===")
    for k, v in results.items():
        print(f"  {k:20s} {v}")


if __name__ == "__main__":
    main()
