"""Two HC-SR501 PIRs: FAR (GPIO17, pin 11, ~7 m) and NEAR (GPIO27, pin 13, ~3 m).

PIRs can't measure distance; the zone comes from which sensors are active:
  FAR only -> "FAR", NEAR only -> "NEAR", both -> "BOTH" (close).
Direction: if the other sensor fired within PIR_DIRECTION_WINDOW_S, FAR -> NEAR = approaching.
Logic taken from scripts/sensorTest.py.
"""
import logging
import time

from . import config

log = logging.getLogger(__name__)


class PirPair:
    def __init__(self, on_motion=None):
        """on_motion(zone, direction, name) is called from gpiozero's thread on every trigger
        (name = the sensor that fired: FAR or NEAR)."""
        from gpiozero import MotionSensor

        self.on_motion = on_motion
        self.sensors = {"FAR": MotionSensor(config.PIN_PIR_FAR), "NEAR": MotionSensor(config.PIN_PIR_NEAR)}
        self.last = {"FAR": 0.0, "NEAR": 0.0}
        self.counts = {"FAR": 0, "NEAR": 0}
        self.on_clear = None     # on_clear(name) when a sensor stops seeing motion
        for name, sensor in self.sensors.items():
            sensor.when_motion = lambda n=name: self._motion(n)
            sensor.when_no_motion = lambda n=name: self._clear(n)

    def _motion(self, name):
        now = time.monotonic()
        other = "NEAR" if name == "FAR" else "FAR"
        direction = None
        if now - self.last[other] <= config.PIR_DIRECTION_WINDOW_S:
            direction = "approaching" if (other, name) == ("FAR", "NEAR") else "leaving"
        self.last[name] = now
        self.counts[name] += 1
        zone = self.zone() or name
        log.info("PIR %s (zone %s, direction %s)", name, zone, direction)
        if self.on_motion:
            self.on_motion(zone, direction, name)

    def _clear(self, name):
        if self.on_clear:
            self.on_clear(name)

    def zone(self):
        far = self.sensors["FAR"].motion_detected
        near = self.sensors["NEAR"].motion_detected
        if far and near:
            return "BOTH"
        return "FAR" if far else ("NEAR" if near else None)

    def state(self):
        return {n: s.motion_detected for n, s in self.sensors.items()}

    def close(self):
        for s in self.sensors.values():
            s.close()
