#!/usr/bin/env python3
"""Test two HC-SR501 PIR sensors on a Raspberry Pi 5.

WIRING (sensor pin order: GND - OUT - VCC, OUT is the middle pin)
  Sensor 1 (FAR):  VCC -> + rail (5V)   GND -> - rail   OUT -> pin 11 (GPIO 17)
  Sensor 2 (NEAR): VCC -> + rail (5V)   GND -> - rail   OUT -> pin 13 (GPIO 27)
  Rails: Pi pin 2 (5V) -> + rail, Pi pin 6 (GND) -> - rail

KNOB SETTINGS
  Sensor 1 (FAR):  Sensitivity fully clockwise         -> about 7 m range
  Sensor 2 (NEAR): Sensitivity fully counter-clockwise -> about 3 m range
  Both:            Time delay fully counter-clockwise  -> output stays HIGH ~3 s

SENSOR NOTES
  - PIR sensors only detect motion (on/off). They CANNOT measure distance.
  - Sensors need about 60 s to warm up after power-on; stay still meanwhile.

Run with: python3 pir_test.py
"""
from datetime import datetime
from signal import pause
import time

from gpiozero import MotionSensor

SENSORS = {
    "FAR  (Sensor 1)": MotionSensor(17),
    "NEAR (Sensor 2)": MotionSensor(27),
}
DIRECTION_WINDOW = 2.0
WARMUP_SECONDS = 60

state = {name: {"count": 0, "start": None, "last": 0.0} for name in SENSORS}


def now():
    return datetime.now().strftime("%H:%M:%S")


def check_direction(name):
    other = next(n for n in SENSORS if n != name)
    gap = time.monotonic() - state[other]["last"]
    if gap <= DIRECTION_WINDOW:
        first, second = other.split()[0], name.split()[0]
        hint = "  (approaching)" if (first, second) == ("FAR", "NEAR") else ""
        print(f"[{now()}]   Direction: {first} -> {second} ({gap:.1f}s apart){hint}")


def on_motion(name):
    s = state[name]
    s["count"] += 1
    s["start"] = time.monotonic()
    check_direction(name)
    s["last"] = s["start"]
    both = all(sensor.motion_detected for sensor in SENSORS.values())
    zone = "BOTH zones" if both else name
    print(f"[{now()}] MOTION  {name} (#{s['count']})  zone: {zone}")


def on_no_motion(name):
    s = state[name]
    if s["start"] is not None:
        duration = time.monotonic() - s["start"]
        print(f"[{now()}] clear   {name} (active {duration:.1f}s)")
        s["start"] = None


for name, sensor in SENSORS.items():
    sensor.when_motion = lambda n=name: on_motion(n)
    sensor.when_no_motion = lambda n=name: on_no_motion(n)

print(f"Warming up for {WARMUP_SECONDS}s, keep still...")
for remaining in range(WARMUP_SECONDS, 0, -10):
    print(f"  {remaining}s")
    time.sleep(10)
print("Ready. Walk toward the sensors from ~8 m away. Ctrl+C to quit.\n")

try:
    pause()
except KeyboardInterrupt:
    print("\nSummary:")
    for name, s in state.items():
        print(f"  {name}: {s['count']} triggers")
