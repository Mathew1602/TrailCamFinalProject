"""Deterrent: buzzer on GPIO22 (pin 15) and the bulb on GPIO23 (pin 16).

Both are switched by NPN transistors (1k / 680R base resistors), so the code just
drives the pins high/low. The buzzer beeps; the bulb is incandescent (too slow to
strobe), so it stays on steadily for LIGHT_ON_SECONDS and then turns off. With nothing wired the pins toggle harmlessly.
"""
import logging
import threading
import time
from datetime import datetime

from . import config

log = logging.getLogger(__name__)


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def in_quiet_hours(settings: dict, now: datetime | None = None) -> bool:
    """True if quiet hours are on and now is inside them (ranges may cross midnight)."""
    if not settings.get("quiet_hours_enabled"):
        return False
    now = now or datetime.now()
    try:
        start, end = _minutes(settings["quiet_start"]), _minutes(settings["quiet_end"])
    except (KeyError, ValueError):
        return False
    t = now.hour * 60 + now.minute
    if start == end:
        return False
    return start <= t < end if start < end else (t >= start or t < end)


class _MockPin:
    def __init__(self, name):
        self.name = name

    def on(self):
        log.debug("%s on", self.name)

    def off(self):
        log.debug("%s off", self.name)

    def close(self):
        pass


class Deterrent:
    def __init__(self):
        self.buzzer = self.light = None
        if not config.MOCK:
            try:
                from gpiozero import LED, Buzzer
                self.buzzer = Buzzer(config.PIN_BUZZER)
                self.light = LED(config.PIN_LIGHT)
            except Exception as exc:  # noqa: BLE001
                log.warning("GPIO unavailable, deterrent mocked: %s", exc)
        self.buzzer = self.buzzer or _MockPin("buzzer")
        self.light = self.light or _MockPin("light")
        self._thread = None
        self._stop = threading.Event()
        self.fire_count = 0     # how many patterns ran (for tests and status)

    @property
    def active(self):
        return self._thread is not None and self._thread.is_alive()

    def fire(self, seconds=None, buzzer=None, light=None) -> bool:
        """Run the beep pattern + steady light in the background. Returns False if already running."""
        s = config.load_settings()
        seconds = s["deterrent_seconds"] if seconds is None else seconds
        buzzer = s["buzzer_enabled"] if buzzer is None else buzzer
        light = s["light_enabled"] if light is None else light
        if self.active or not (buzzer or light) or seconds <= 0:
            return False
        self._stop.clear()
        self.fire_count += 1
        self._thread = threading.Thread(target=self._pattern, args=(seconds, buzzer, light),
                                        name="deterrent", daemon=True)
        self._thread.start()
        log.info("Deterrent %.0fs (buzzer=%s light=%s)", seconds, buzzer, light)
        return True

    def _pattern(self, seconds, buzzer, light, light_seconds=None):
        light_seconds = config.LIGHT_ON_SECONDS if light_seconds is None else light_seconds
        start = time.monotonic()
        buzz_end = start + (seconds if buzzer else 0)
        light_end = start + (light_seconds if light else 0)
        end = max(buzz_end, light_end)
        state = True
        try:
            if light:
                self.light.on()             # steady, not strobed: a filament bulb is too slow to flash
            while time.monotonic() < end and not self._stop.is_set():
                now = time.monotonic()
                if now < buzz_end:
                    self.buzzer.on() if state else self.buzzer.off()
                else:
                    self.buzzer.off()
                if now >= light_end:
                    self.light.off()
                state = not state
                self._stop.wait(0.2)        # 2.5 Hz beep
        finally:
            self.buzzer.off()
            self.light.off()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)

    def close(self):
        self.stop()
        self.buzzer.close()
        self.light.close()
