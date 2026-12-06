# Camping Trail Camera (Group 2)

An animal-detecting trail camera on a Raspberry Pi 5. YOLO detection, PIR sensors, a buzzer and light deterrent, and a PWA with phone alerts.

## Layout
```
backend/app/   FastAPI app and hardware modules
frontend/      PWA (HTML/JS/CSS, service worker, manifest)
deploy/        Pi setup scripts and the systemd unit
scripts/       hardware tests (pir_test.py, hw_test.py)
docs/          iPhone setup, notes
```

## Pins (Pi 5)
| Part | GPIO | Physical pin |
|---|---|---|
| PIR FAR | 17 | 11 |
| PIR NEAR | 27 | 13 |
| Buzzer (via NPN transistor, 1 kΩ base) | 22 | 15 |
| Light / bulb (via NPN transistor, 470 Ω base) | 23 | 16 |

## Deploy
The Pi holds a bare repo at `~/trailcam.git`. Its post-receive hook checks the code out into `~/trailcam`.
```
git push pi main
```
First-time Pi setup: `deploy/pi_bootstrap.sh` (run once from the PC, see the comments inside).
