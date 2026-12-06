"""FastAPI app: REST API, MJPEG live stream, SSE alerts and the PWA frontend.

Run (dev):  .venv/bin/uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
Without hardware: TRAILCAM_MOCK=1 (synthetic camera, no YOLO, no GPIO).
"""
import asyncio
import json
import logging
import mimetypes
import queue
import shutil
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import bus, config, db, retention
from .camera import MockCamera, make_camera
from .detector import MockDetector, make_detector
from .events import EventManager

log = logging.getLogger("trailcam")
mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("text/javascript", ".js")


class State:
    camera = None
    detector = None
    pirs = None
    events = None
    cleaner = None
    classifier = None
    started = time.time()
    stopping = False


S = State()


def _start_hardware():
    S.camera = make_camera()
    try:
        S.camera.start()
    except Exception:  # noqa: BLE001
        log.exception("Camera failed to start, using the mock camera")
        S.camera = MockCamera()
        S.camera.start()
    try:
        S.detector = make_detector()
    except Exception:  # noqa: BLE001
        log.exception("Detector failed to load, detection disabled")
        S.detector = MockDetector()
    S.pirs = None
    if not config.MOCK:
        try:
            from .sensors import PirPair
            S.pirs = PirPair()
        except Exception:  # noqa: BLE001
            log.exception("PIR sensors unavailable")


_camera_restart_lock = threading.Lock()


def _restart_camera():
    with _camera_restart_lock:
        try:
            S.camera.restart()
        except Exception:  # noqa: BLE001
            log.exception("Camera restart failed")


def _register_notifiers():
    """Alert channels other than SSE: Web Push, plus SpeciesNet refinement if installed."""
    from . import classifier, push

    push.setup(S.events)
    if classifier.available():
        S.classifier = classifier.Classifier(on_refined=push.on_refined)
        S.events.add_notifier(S.classifier.submit)
        S.classifier.start()
        if not S.events.tracking:            # tracking already stopped: check waiting photos
            S.classifier.process_pending()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    config.ensure_dirs()
    db.init()
    S.stopping = False
    S.started = time.time()
    await asyncio.to_thread(_start_hardware)
    S.camera.on_clip_done = lambda _path: retention.enforce_clip_limit()
    S.events = EventManager(S.camera, S.detector, S.pirs)
    _register_notifiers()
    S.events.start()
    S.cleaner = retention.RetentionWorker()
    S.cleaner.start()
    log.info("Trail camera ready (mock=%s)", config.MOCK)
    yield
    S.stopping = True
    S.cleaner.stop()
    if S.classifier:
        S.classifier.stop()
    S.events.stop()
    S.camera.stop()
    if S.pirs:
        S.pirs.close()
    S.events.deterrent.close()


app = FastAPI(title="Trail Camera", lifespan=lifespan)


# ---------- helpers ----------
def event_json(ev: dict) -> dict:
    ev = dict(ev)
    ev["snapshot_url"] = f"/media/snapshots/{ev['snapshot']}" if ev.get("snapshot") else None
    ev["clip_url"] = f"/media/clips/{ev['clip']}" if ev.get("clip") else None
    ev["display_label"] = ev.get("refined_label") or ev["label"]
    return ev


def frontend_version() -> str:
    """Changes whenever a website file changes, so open pages know to reload."""
    stats = [f.stat() for f in sorted(config.FRONTEND.glob("*.*"))]
    return format(hash(tuple((s.st_mtime_ns, s.st_size) for s in stats)) & 0xFFFFFFFF, "08x")


def cpu_temp():
    try:
        return round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1)
    except (OSError, ValueError):
        return None


def _coerce(key, value):
    """Convert a settings value to the type of its default; raise ValueError if it can't."""
    default = config.DEFAULT_SETTINGS[key]
    if isinstance(default, bool):
        if isinstance(value, bool):
            return value
        raise ValueError(f"{key} must be true/false")
    if isinstance(default, (int, float)):
        number = float(value)
        if number < 0:
            raise ValueError(f"{key} must be >= 0")
        if key == "confidence" and not 0.05 <= number <= 1:
            raise ValueError("confidence must be between 0.05 and 1")
        if key == "disk_max_percent" and not 10 <= number <= 99:
            raise ValueError("disk_max_percent must be between 10 and 99")
        if key == "clips_max_mb" and not 100 <= number <= 20000:
            raise ValueError("clips_max_mb must be between 100 and 20000")
        return int(number) if isinstance(default, int) else number
    if isinstance(default, list):
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError(f"{key} must be a list of names")
        return value
    if key == "ml_trigger":
        if value not in ("approach", "any", "always"):
            raise ValueError("ml_trigger must be approach, any or always")
        return value
    if key in ("quiet_start", "quiet_end"):
        h, m = str(value).split(":")
        if not (0 <= int(h) < 24 and 0 <= int(m) < 60):
            raise ValueError(f"{key} must be HH:MM")
        return f"{int(h):02d}:{int(m):02d}"
    return str(value)


async def _wait(fn, *args):
    return await asyncio.to_thread(fn, *args)


# ---------- live stream ----------
@app.get("/api/stream.mjpg")
async def stream(request: Request):
    async def frames():
        seq = -1
        while not S.stopping and not await request.is_disconnected():
            new_seq, jpeg = await _wait(S.camera.wait_jpeg, seq, 2.0)
            if jpeg is None or new_seq == seq:
                continue
            seq = new_seq
            yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpeg)).encode() +
                   b"\r\n\r\n" + jpeg + b"\r\n")

    return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store"})


@app.get("/api/snapshot.jpg")
async def snapshot():
    _, jpeg = await _wait(S.camera.wait_jpeg, -1, 2.0)
    if jpeg is None:
        raise HTTPException(503, "no frame yet")
    return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# ---------- events ----------
@app.get("/api/events")
def list_events(limit: int = 24, offset: int = 0, label: str | None = None):
    limit = max(1, min(limit, 200))
    return {"total": db.count_events(label), "labels": db.labels(),
            "items": [event_json(e) for e in db.list_events(limit, max(0, offset), label)]}


@app.get("/api/events/{event_id}")
def get_event(event_id: int):
    ev = db.get_event(event_id)
    if not ev:
        raise HTTPException(404, "event not found")
    return event_json(ev)


@app.delete("/api/events/{event_id}")
def delete_event(event_id: int):
    ev = retention.delete_event(event_id)
    if not ev:
        raise HTTPException(404, "event not found")
    bus.publish({"type": "deleted", "id": event_id})
    return {"deleted": event_id}


@app.delete("/api/events")
def delete_all_events():
    """Delete every detection with its photos and clip."""
    return retention.delete_all_events()


@app.delete("/api/clips")
def delete_all_clips():
    """Delete every video clip; detections and their photos stay."""
    return retention.delete_all_clips()


@app.post("/api/events/test")
def test_event(body: dict = Body(default={})):
    """Create a fake detection (demo / testing). Body: {"label": "Bear"}"""
    label = str(body.get("label") or "Bear")[:60]
    ev = S.events.trigger(label, 0.99, "camera", force=True)
    return event_json(ev)


# ---------- settings ----------
@app.get("/api/settings")
def get_settings():
    return {"settings": config.load_settings(),
            "species": sorted(config.ANIMAL_CLASSES | {"Person"}),
            "defaults": config.DEFAULT_SETTINGS}


@app.put("/api/settings")
def put_settings(changes: dict = Body(...)):
    clean = {}
    try:
        for key, value in changes.items():
            if key in config.DEFAULT_SETTINGS:
                clean[key] = _coerce(key, value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    before = config.load_settings()
    settings = config.save_settings(clean)
    if settings.get("camera_rotate_180") != before.get("camera_rotate_180"):
        threading.Thread(target=_restart_camera, name="camera-restart", daemon=True).start()
    bus.publish({"type": "settings"})
    return {"settings": settings}


# ---------- status ----------
@app.get("/api/status")
def status():
    disk = shutil.disk_usage(config.DATA)
    return {
        "time": time.time(),
        "uptime_s": round(time.time() - S.started),
        "mock": config.MOCK or isinstance(S.camera, MockCamera),
        "lux": None if S.camera.lux is None else round(S.camera.lux, 1),
        "recording": S.camera.recording,
        "pir": S.pirs.state() if S.pirs else None,
        "cpu_temp": cpu_temp(),
        "disk_percent": round(disk.used / disk.total * 100, 1),
        "disk_free_gb": round(disk.free / 1e9, 1),
        "events_total": db.count_events(),
        "clips_mb": round(retention.clips_usage()[0] / 1048576, 1),
        "clips_count": retention.clips_usage()[1],
        "clients": bus.subscriber_count(),
        "app_version": frontend_version(),
        "speciesnet": S.classifier.status() if S.classifier else {"available": False},
        **S.events.status(),
    }


@app.post("/api/night")
def set_night(body: dict = Body(...)):
    """Force night/day mode for demos: {"mode": "auto" | "night" | "day"}"""
    mode = body.get("mode")
    if mode not in ("auto", "night", "day"):
        raise HTTPException(422, "mode must be auto, night or day")
    S.events.night_override = None if mode == "auto" else mode == "night"
    return {"night": S.events.is_night, "override": S.events.night_override}


@app.get("/api/tracking")
def get_tracking():
    return {"enabled": S.events.tracking}


@app.post("/api/tracking")
def set_tracking(body: dict = Body(...)):
    """Stop or enable tracking: {"enabled": false} pauses detection, motion alerts and events,
    and lets SpeciesNet check the photos that are waiting."""
    enabled = body.get("enabled")
    if not isinstance(enabled, bool):
        raise HTTPException(422, "enabled must be true or false")
    S.events.set_tracking(enabled)
    if S.classifier:                         # SpeciesNet only runs while tracking is stopped
        if enabled:
            S.classifier.pause()
        else:
            S.classifier.process_pending()
    return {"enabled": S.events.tracking}


@app.post("/api/deterrent/test")
def test_deterrent(body: dict = Body(default={})):
    seconds = min(float(body.get("seconds", 3)), 30)
    fired = S.events.deterrent.fire(seconds, buzzer=True, light=True)
    return {"fired": fired, "seconds": seconds}


# ---------- live alerts (Server-Sent Events) ----------
@app.get("/api/live")
async def live(request: Request):
    q = bus.subscribe()

    async def messages():
        try:
            yield "retry: 3000\n\n"
            while not S.stopping and not await request.is_disconnected():
                try:
                    msg = await _wait(q.get, True, 5)
                except queue.Empty:
                    yield ": ping\n\n"
                    continue
                if msg.get("event"):
                    msg = {**msg, "event": event_json(msg["event"])}
                yield f"event: {msg['type']}\ndata: {json.dumps(msg)}\n\n"
        finally:
            bus.unsubscribe(q)

    return StreamingResponse(messages(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ---------- push (filled in by push.py) ----------
@app.get("/api/push/vapid-public-key")
def vapid_public_key():
    try:
        from . import push
    except ImportError:
        raise HTTPException(503, "push not configured") from None
    return {"key": push.public_key()}


@app.post("/api/push/subscribe")
def push_subscribe(sub: dict = Body(...)):
    keys = sub.get("keys") or {}
    if not sub.get("endpoint", "").startswith("https://") or not keys.get("p256dh") or not keys.get("auth"):
        raise HTTPException(422, "invalid subscription")
    db.add_subscription(sub["endpoint"], keys["p256dh"], keys["auth"])
    return {"subscribed": True, "count": len(db.list_subscriptions())}


@app.post("/api/push/unsubscribe")
def push_unsubscribe(sub: dict = Body(...)):
    db.delete_subscription(sub.get("endpoint", ""))
    return {"subscribed": False}


@app.post("/api/push/test")
def push_test():
    try:
        from . import push
    except ImportError:
        raise HTTPException(503, "push not configured") from None
    return push.send_all({"title": "Trail camera", "body": "Test notification", "url": "/#/live",
                          "tag": "test"})


@app.get("/rootCA.crt", include_in_schema=False)
def root_ca():
    """The mkcert root certificate (public), so phones can install and trust it."""
    path = config.CERTS / "rootCA.pem"
    if not path.exists():
        raise HTTPException(404, "run deploy/install.sh first")
    return Response(path.read_bytes(), media_type="application/x-x509-ca-cert",
                    headers={"Content-Disposition": 'attachment; filename="trailcam-rootCA.crt"'})


@app.exception_handler(ValueError)
async def value_error(_request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=422)


# ---------- media + frontend ----------
config.ensure_dirs()
app.mount("/media/snapshots", StaticFiles(directory=config.SNAPSHOTS), name="snapshots")
app.mount("/media/clips", StaticFiles(directory=config.CLIPS), name="clips")
class FrontendFiles(StaticFiles):
    """Website files: the browser must check with the Pi each time (no stale app.js after an update)."""

    async def get_response(self, path, scope):
        res = await super().get_response(path, scope)
        res.headers["Cache-Control"] = "no-cache"
        return res


app.mount("/", FrontendFiles(directory=config.FRONTEND, html=True), name="frontend")
