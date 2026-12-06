#!/usr/bin/env python3
"""Download YOLOv8n-oiv7 (Open Images V7, 601 classes incl. 110 animals) and
export it to NCNN for fast CPU inference on the Pi 5.

Run once:  python scripts/export_model.py
Output:    models/yolov8n-oiv7_ncnn_model/
"""
import os
import shutil
from pathlib import Path

from ultralytics import YOLO

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"
MODELS.mkdir(exist_ok=True)
os.chdir(MODELS)

IMGSZ = 320
out = MODELS / "yolov8n-oiv7_ncnn_model"

model = YOLO("yolov8n-oiv7.pt")  # downloads into models/ on first run
if out.exists():
    shutil.rmtree(out)
path = model.export(format="ncnn", imgsz=IMGSZ)
print(f"NCNN model ready: {path}")

ncnn = YOLO(str(out), task="detect")
names = ncnn.names
print(f"{len(names)} classes, e.g. {[names[i] for i in list(names)[:5]]}")
