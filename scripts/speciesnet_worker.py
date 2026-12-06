#!/usr/bin/env python3
"""SpeciesNet worker. Runs in its own venv (.venv-speciesnet) so its dependencies
can't clash with the main app's (e.g. two OpenCV packages).

Protocol (JSON lines):
  stdin : {"id": 12, "path": "/abs/path/to/image.jpg"}
  stdout: {"ready": true}                                    once the model is loaded
          {"id": 12, "label": "Coyote", "score": 0.91, "source": "classifier", "ms": 4200}
          {"id": 12, "error": "..."}
Logs go to stderr. Run by backend/app/classifier.py; to test by hand:
  echo '{"id":1,"path":"data/samples/dog.jpg"}' | .venv-speciesnet/bin/python scripts/speciesnet_worker.py
"""
import json
import logging
import os
import sys
import time

logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s speciesnet: %(message)s")
log = logging.getLogger("speciesnet")


def parse(prediction: dict):
    """Best detection -> (label, score, source, raw). label is None when SpeciesNet only
    reached a broad group (e.g. "mammal"): then YOLO's label is kept.

    SpeciesNet 5 puts the result on each detection ("processed_classification");
    older versions put "prediction"/"prediction_score" on the image itself.
    """
    if prediction.get("prediction"):
        raw = prediction["prediction"]
        score, source = prediction.get("prediction_score"), prediction.get("prediction_source")
    else:
        dets = [d for d in prediction.get("detections", []) if d.get("processed_classification")]
        if not dets:
            return None, 0.0, "no detection", None
        best = max(dets, key=lambda d: d.get("conf", 0))
        pc = best["processed_classification"]
        raw, score, source = pc.get("class", ""), pc.get("score"), pc.get("source")
    # raw = "uuid;class;order;family;genus;species;common name"
    parts = (raw or "").split(";")
    name = parts[-1].strip() if parts else ""
    specific = len(parts) == 7 and bool(parts[4] or parts[5])     # genus or species level
    if name.lower() == "human":
        label = "Person"
    elif specific and name:
        label = name[:1].upper() + name[1:]
    else:
        label = None
    return label, round(float(score or 0), 3), source, raw


def main():
    os.nice(10)                         # background job: the live YOLO loop comes first
    try:
        import torch
        torch.set_num_threads(int(os.environ.get("SPECIESNET_THREADS", "2")))
    except ImportError:
        pass
    country = os.environ.get("SPECIESNET_COUNTRY", "CAN")
    from speciesnet import DEFAULT_MODEL, SpeciesNet

    t0 = time.monotonic()
    model = SpeciesNet(os.environ.get("SPECIESNET_MODEL", DEFAULT_MODEL), multiprocessing=False)
    log.info("Model loaded in %.1fs", time.monotonic() - t0)
    print(json.dumps({"ready": True}), flush=True)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        job = {}
        try:
            job = json.loads(line)
            t0 = time.monotonic()
            result = model.predict(filepaths=[job["path"]], country=country, run_mode="single_thread",
                                   progress_bars=False)
            pred = (result or {}).get("predictions", [{}])[0]
            label, score, source, raw = parse(pred)
            out = {"id": job["id"], "label": label, "score": score, "source": source, "raw": raw,
                   "ms": round((time.monotonic() - t0) * 1000)}
        except Exception as exc:  # noqa: BLE001
            log.exception("Prediction failed")
            out = {"id": job.get("id"), "error": str(exc)}
        print(json.dumps(out), flush=True)


if __name__ == "__main__":
    main()
