"""Storage cleanup: delete events older than retention_days, and the oldest
events while the disk is fuller than disk_max_percent. Runs hourly.
"""
import logging
import shutil
import threading
import time

from . import bus, config, db

log = logging.getLogger(__name__)
FOLDERS = {"snapshot": config.SNAPSHOTS, "clip": config.CLIPS}


def disk_percent() -> float:
    usage = shutil.disk_usage(config.DATA)
    return usage.used / usage.total * 100


def clips_usage() -> tuple[int, int]:
    """(bytes, count) of the mp4 clips on disk."""
    files = list(config.CLIPS.glob("*.mp4")) if config.CLIPS.exists() else []
    return sum(f.stat().st_size for f in files), len(files)


def enforce_clip_limit(recording_grace_s: float = config.CLIP_LENGTH_S + 5) -> int:
    """Delete the oldest clips until they fit in settings["clips_max_mb"].

    The events keep their snapshot and stay in the gallery; only their clip is removed.
    Files written in the last recording_grace_s seconds are skipped (still recording).
    Returns the number of clips deleted.
    """
    if not config.CLIPS.exists():
        return 0
    limit = float(config.load_settings()["clips_max_mb"]) * 1024 * 1024
    files = sorted(config.CLIPS.glob("*.mp4"), key=lambda f: f.stat().st_mtime)
    total = sum(f.stat().st_size for f in files)
    fresh = time.time() - recording_grace_s
    deleted = 0
    for f in files:
        if total <= limit:
            break
        if f.stat().st_mtime > fresh:
            continue
        size = f.stat().st_size
        f.unlink(missing_ok=True)
        total -= size
        deleted += 1
        for event_id in db.clear_clip(f.name):
            event = db.get_event(event_id)
            if event:
                bus.publish({"type": "update", "event": event})
    if deleted:
        log.info("Clip limit: deleted %d oldest clips, now %.0f MB", deleted, total / 1048576)
    return deleted


def delete_all_clips(recording_grace_s: float = config.CLIP_LENGTH_S + 5) -> dict:
    """Delete every clip file (except one still recording). Events and snapshots are kept."""
    if not config.CLIPS.exists():
        return {"deleted": 0, "freed_mb": 0.0, "skipped": 0}
    fresh = time.time() - recording_grace_s
    deleted = skipped = freed = 0
    for f in config.CLIPS.glob("*.mp4"):
        if f.stat().st_mtime > fresh:
            skipped += 1
            continue
        freed += f.stat().st_size
        f.unlink(missing_ok=True)
        db.clear_clip(f.name)
        deleted += 1
    log.info("Deleted all clips: %d files, %.0f MB (%d still recording)", deleted, freed / 1048576, skipped)
    bus.publish({"type": "clips_cleared"})
    return {"deleted": deleted, "freed_mb": round(freed / 1048576, 1), "skipped": skipped}


def delete_all_events() -> dict:
    """Delete every detection with its photos and clip (the gallery becomes empty)."""
    events = db.delete_all_events()
    files = 0
    for event in events:
        for column, folder in FOLDERS.items():
            name = event.get(column)
            if name:
                for path in (folder / name, folder / name.replace(".jpg", ".full.jpg")):
                    if path.exists():
                        path.unlink(missing_ok=True)
                        files += 1
    log.info("Deleted all detections: %d events, %d files", len(events), files)
    bus.publish({"type": "events_cleared"})
    return {"deleted": len(events), "files": files}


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

    enforce_clip_limit()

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
