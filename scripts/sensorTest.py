#!/usr/bin/env python3
"""Test two HC-SR501 PIR sensors on a Raspberry Pi 5.

WIRING (sensor pin order: GND - OUT - VCC, OUT is the middle pin)
  Sensor 1 (FAR):  VCC -> pin 2 (5V)   GND -> pin 6    OUT -> pin 11 (GPIO 17)
  Sensor 2 (NEAR): VCC -> pin 4 (5V)   GND -> pin 14   OUT -> pin 13 (GPIO 27)

KNOB SETTINGS
  Sensor 1 (FAR):  Sensitivity fully clockwise         -> about 7 m range
  Sensor 2 (NEAR): Sensitivity fully counter-clockwise -> about 3 m range
  Both:            Time delay fully counter-clockwise  -> output stays HIGH ~3 s

  Sensitivity knob = the one next to the BISS0001 chip/jumper (sometimes "Sx").
  Time delay knob  = the one by the 3V regulator (sometimes "Tx").
  Knobs only turn about 3/4 of a turn; don't force past the stop.

SENSOR NOTES
  - PIR sensors only detect motion (on/off). They CANNOT measure distance.
    "Near" vs "far" comes only from each sensor's sensitivity setting.
  - Minimum range is about 3 m even at lowest sensitivity. For a shorter range,
    tape over the top half of the dome or point the sensor downward.
  - After a sensor goes "clear" it ignores motion for about 2-3 s (built into
    the chip, can't be changed).
  - Range shrinks in a warm room and grows in a cool one.
  - Sensors need about 60 s to warm up after power-on; stay still meanwhile.

WALK TEST
  Start about 8 m away and walk slowly toward the sensors:
    FAR should trigger first (about 5-7 m), NEAR only within about 3 m.

Run with: python3 pir_test.py
"""
from datetime import datetime
from signal import pause
import time

from gpiozero import MotionSensor

# Swap the pin numbers if your FAR/NEAR sensors are wired the other way round.
SENSORS = {
    "FAR  (Sensor 1)": MotionSensor(17),  # sensitivity max, ~7 m
    "NEAR (Sensor 2)": MotionSensor(27),  # sensitivity min, ~3 m
}
DIRECTION_WINDOW = 2.0  # seconds between triggers to count as one pass
WARMUP_SECONDS = 60

# Per-sensor data:
#   count = number of times motion was detected
#   start = time the current motion began (None when idle)
#   last  = time of the most recent trigger (used for direction)
state = {name: {"count": 0, "start": None, "last": 0.0} for name in SENSORS}


def now():
    return datetime.now().strftime("%H:%M:%S")


def check_direction(name):
    # If the other sensor fired within DIRECTION_WINDOW seconds, report which
    # way the person moved, e.g. FAR -> NEAR means they are approaching.
    other = next(n for n in SENSORS if n != name)
    gap = time.monotonic() - state[other]["last"]
    if gap <= DIRECTION_WINDOW:
        first, second = other.split()[0], name.split()[0]
        hint = "  (approaching)" if (first, second) == ("FAR", "NEAR") else ""
        print(f"[{now()}]   Direction: {first} -> {second} ({gap:.1f}s apart){hint}")


def on_motion(name):
    s = state[name]
    s["count"] += 1
    s["start"] = time.monotonic()  # remember when this motion began
    check_direction(name)
    s["last"] = s["start"]
    both = all(sensor.motion_detected for sensor in SENSORS.values())
    zone = "BOTH zones" if both else name
    print(f"[{now()}] MOTION  {name} (#{s['count']})  zone: {zone}")


def on_no_motion(name):
    s = state[name]
    # Skip if no start time was recorded (e.g. sensor was already HIGH at launch)
    if s["start"] is not None:
        duration = time.monotonic() - s["start"]
        print(f"[{now()}] clear   {name} (active {duration:.1f}s)")
        s["start"] = None  # reset to idle, ready for the next motion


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
