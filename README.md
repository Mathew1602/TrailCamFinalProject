# Camping Trail Camera (Group 2)

An animal-detecting trail camera on a Raspberry Pi 5. YOLO detection, PIR sensors, a buzzer and light deterrent, and a PWA with phone alerts.

## Layout       
```
backend/app/   FastAPI app and hardware modules
frontend/      PWA (HTML/JS/CSS, service worker, manifest)
deploy/        Pi setup scripts and the systemd unit
scripts/       hw_test.py, sensorTest.py (PIRs), export_model.py (YOLO -> NCNN)
docs/          iPhone setup, notes
```

## Pins (Pi 5)
| Part | GPIO | Physical pin |
|---|---|---|
| PIR FAR | 17 | 11 |
| PIR NEAR | 27 | 13 |
| Buzzer (via NPN transistor, 1 kΩ base) | 22 | 15 |
| Light / bulb (via NPN transistor, 470 Ω base) | 23 | 16 |

