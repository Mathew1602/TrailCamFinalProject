# Camping Trail Camera (Group 2)

An animal-detecting trail camera on a Raspberry Pi 5. It has YOLO detection with SpeciesNet refinement, PIR sensors, a buzzer and light deterrent, and a PWA with live alerts and phone push notifications.

## Layout
```
backend/app/   FastAPI app (main.py) and modules: camera, detector, sensors, events,
               deterrent, db, retention, push, classifier (SpeciesNet), bus (live updates)
frontend/      PWA (index.html, app.js, styles.css, sw.js, manifest, icons)
deploy/        install.sh (HTTPS + systemd), trailcam.service, pi_bootstrap.sh, git_prompt.sh
scripts/       hw_test.py, detect_console.py, detect_image.py, events_console.py,
               export_model.py, make_icons.py, speciesnet_worker.py, sensorTest.py
tests/         pytest suite (runs without hardware)
docs/          iphone-setup.md, speciesnet.md
```

## Pins (Pi 5)
| Part | GPIO | Physical pin |
|---|---|---|
| PIR FAR | 17 | 11 |
| PIR NEAR | 27 | 13 |
| Buzzer (via NPN transistor, 1 kΩ base) | 22 | 15 |
| Light / bulb (via NPN transistor, 470 Ω base) | 23 | 16 |

## Use it
Open **https://group2.local:8443** (the app runs as the `trailcam` systemd service and starts at boot).
- **Live**: the camera stream, status (lux, day/night, fps, CPU temperature, disk, PIRs), test alert, test buzzer + light, and force day/night.
- **Detections**: a gallery with the snapshot, species, confidence, time and PIR zone. Tap a detection to play its 10 s clip (3 s pre-roll).
- **Settings**: alert species, buzzer/light, duration, quiet hours, confidence, cooldown, night lux, SpeciesNet, retention, and notifications.
- iPhone install and notifications: see [docs/iphone-setup.md](docs/iphone-setup.md).

## Service
```
sudo deploy/install.sh                 # once: mkcert HTTPS certificate + trailcam.service
sudo systemctl restart trailcam        # after pulling new code
sudo systemctl stop trailcam           # free the camera/GPIO to run the scripts below
journalctl -u trailcam -f              # logs
```

## Run by hand / test
```
cd ~/Documents/FinalProject && source .venv/bin/activate
python scripts/hw_test.py                         # PIRs, buzzer, light, camera
python scripts/detect_image.py data/samples/dog.jpg
python scripts/detect_console.py --seconds 30     # live detections + fps
python scripts/events_console.py --inject Dog     # one full event: row, snapshot, clip, deterrent
python scripts/events_console.py --night --pir FAR
uvicorn backend.app.main:app --host 0.0.0.0 --port 8000   # dev server (plain HTTP)
TRAILCAM_MOCK=1 uvicorn backend.app.main:app --port 8001  # no camera/GPIO needed
pip install -r requirements-dev.txt && python -m pytest -q tests
```

## API
`GET /api/stream.mjpg` · `GET /api/snapshot.jpg` · `GET /api/events?limit&offset&label` · `GET/DELETE /api/events/{id}` · `POST /api/events/test` · `GET/PUT /api/settings` · `GET /api/status` · `POST /api/night` · `POST /api/deterrent/test` · `GET /api/live` (SSE) · `GET /api/push/vapid-public-key` · `POST /api/push/subscribe|unsubscribe|test` · `/media/snapshots/…` · `/media/clips/…` · `/rootCA.crt`

## Data
Everything runtime is in `data/` (git-ignored): `trailcam.db` (SQLite), `snapshots/`, `clips/`, `settings.json` and `vapid_private.pem` (the push keys; keep this file, or every phone has to subscribe again). Events are deleted after `retention_days`, and the oldest are deleted when the disk is fuller than `disk_max_percent` (checked hourly).

## Repo
GitHub: https://github.com/Mathew1602/TrailCamFinalProject (`origin`). Work happens in `~/Documents/FinalProject` on the Pi.
Python venv: `.venv` (created with `--system-site-packages` for picamera2/gpiozero); SpeciesNet: `.venv-speciesnet` (see docs/speciesnet.md).
First-time Pi setup: `deploy/pi_bootstrap.sh` (see the comments inside).
