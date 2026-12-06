# SpeciesNet (background species refinement)

YOLOv8n-oiv7 gives a fast but coarse label (e.g. "Dog" for a coyote). For each camera event, Google SpeciesNet (2,000+ labels, geofenced to Canada) re-checks a clean full-resolution still (`data/snapshots/<name>.full.jpg`, 1280x720). It only updates the label when it reaches **genus or species level** with a score of ≥ 50%. If the label changes, open pages update live and phones get a follow-up push ("Update: Coyote identified").

## When it runs: only while tracking is stopped
New camera events are saved with `species_status = pending`, and nothing runs while the camera is tracking, so YOLO keeps its full speed. Press **Stop tracking** (or **Stop tracking & run SpeciesNet**) on the Live tab, and every waiting photo is checked one at a time. **Enable tracking** pauses it: the photo in progress finishes and the rest wait for next time. Waiting photos are kept in the database, so they survive a restart.

The Live tab shows a SpeciesNet panel: *N photos waiting, stop tracking to identify the species* (with a button), *processing: Dog (#42) · 12s* (with a moving bar), or *all photos checked*. Gallery cards show a **SpeciesNet waiting** or **SpeciesNet checking…** tag. Status values are `pending`, `running`, `done` and `error`.

## Install (once, on the Pi)
SpeciesNet lives in its own venv so its dependencies can't clash with the main app (it would add a second OpenCV package):
```
cd ~/Documents/FinalProject
python3 -m venv .venv-speciesnet
.venv-speciesnet/bin/pip install -r requirements-speciesnet.txt
```
The model weights (about 250 MB) download from Kaggle on the first run, into `~/.cache/kagglehub`. Then run `sudo systemctl restart trailcam`. The app finds `.venv-speciesnet` by itself, and it can be turned off in **Settings → Identify species with SpeciesNet**.

## Measured on the Pi 5 (CPU, 2 threads, nice 10)
- Model load: about 46 s the first time, about 1–2 s after that (it stays loaded in the worker process).
- **About 21–35 s per image.** If it ran during tracking, live YOLO would drop from about 15 fps to about 5.5 fps; that is why it now waits until tracking is stopped.
- The venv is about 6.3 GB, because pip installs the CUDA build of torch on aarch64.

## Limitations
- It's too slow for live use, so it only refines labels after the fact, while tracking is stopped.
- On a clear dog photo it often rolls up to "mammal" (the top raw guess was "domestic dog" at 38%), so the YOLO label is kept. It works best on real camera-trap style images.
- Night "Motion (unidentified)" PIR events are not classified (the camera can't see in the dark).

Test it by hand:
```
echo '{"id":1,"path":"'$PWD'/data/samples/dog.jpg"}' | .venv-speciesnet/bin/python scripts/speciesnet_worker.py
```
