"""Storage cleanup: delete events older than retention_days, and the oldest
events while the disk is fuller than disk_max_percent. Runs hourly.
"""
import logging
import shutil
import threading
import time

from . import config, db

log = logging.getLogger(__name__)
FOLDERS = {"snapshot": config.SNAPSHOTS, "clip": config.CLIPS}


def disk_percent() -> float:
    usage = shutil.disk_usage(config.DATA)
    return usage.used / usage.total * 100


def _delete_files(event: dict):
    for column, folder in FOLDERS.items():
        name = event.get(column)
        # Two quick events can share one clip: keep the file while another event uses it.
        if name and not db.file_in_use(column, name):
            (folder / name).unlink(missing_ok=True)
            if column == "snapshot":        # clean full-res still for SpeciesNet
                (folder / name.replace(".jpg", ".full.jpg")).unlink(missing_ok=True)


def delete_event(event_id: int) -> dict | None:
    event = db.delete_event(event_id)
    if event:
        _delete_files(event)
    return event


def run_once(now: float | None = None) -> int:
    """Run one cleanup pass. Returns the number of events deleted."""
    settings = config.load_settings()
    now = time.time() if now is None else now
    cutoff = now - float(settings["retention_days"]) * 86400
    deleted = 0
    for event in db.events_before(cutoff):
        delete_event(event["id"])
        deleted += 1

    # Files with no event (e.g. test clips) older than the cutoff.
    used = {col: set(db.files(col)) for col in FOLDERS}
    for column, folder in FOLDERS.items():
        if folder.exists():
            for f in folder.iterdir():
                base = f.name.replace(".full.jpg", ".jpg")
                if f.is_file() and base not in used[column] and f.stat().st_mtime < cutoff:
                    f.unlink(missing_ok=True)

    limit = float(settings["disk_max_percent"])
    while disk_percent() > limit:
        batch = db.oldest_events(20)
        if not batch:
            break
        for event in batch:
            delete_event(event["id"])
            deleted += 1
    if deleted:
        log.info("Retention removed %d events (disk %.0f%%)", deleted, disk_percent())
    return deleted


class RetentionWorker:
    def __init__(self, interval_s=3600):
        self.interval_s = interval_s
        self._stop = threading.Event()
        self._thread = None
        self.last_run = None

    def start(self):
        self._thread = threading.Thread(target=self._loop, name="retention", daemon=True)
        self._thread.start()

    def _loop(self):
        while not self._stop.is_set():
            try:
                run_once()
                self.last_run = time.time()
            except Exception:  # noqa: BLE001
                log.exception("Retention failed")
            self._stop.wait(self.interval_s)

    def stop(self):
        self._stop.set()
