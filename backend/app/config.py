"""Settings for the trail camera: pins, paths, thresholds and user settings.

Fixed values live here as constants. Values the user can change from the web
app are in DEFAULT_SETTINGS and are saved to data/settings.json.
"""
import json
import os
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# TRAILCAM_DATA moves all runtime data (tests use a temporary folder)
DATA = Path(os.environ.get("TRAILCAM_DATA") or ROOT / "data")
SNAPSHOTS = DATA / "snapshots"
CLIPS = DATA / "clips"
MODELS = ROOT / "models"
FRONTEND = ROOT / "frontend"
CERTS = ROOT / "certs"
DB_PATH = DATA / "trailcam.db"
SETTINGS_PATH = DATA / "settings.json"
MODEL_PATH = MODELS / "yolov8n-oiv7_ncnn_model"

# TRAILCAM_MOCK=1 runs without the camera and GPIO (for testing the web app on a PC)
MOCK = os.environ.get("TRAILCAM_MOCK") == "1"

# GPIO (BCM numbers). Physical pins in brackets.
PIN_PIR_FAR = 17    # pin 11
PIN_PIR_NEAR = 27   # pin 13
PIN_BUZZER = 22     # pin 15, via NPN transistor + 680ohm base resistor
PIN_LIGHT = 23      # pin 16, via NPN transistor + 680ohm base resistor
# The bulb is incandescent (too slow to strobe), so it flashes slowly while the deterrent runs
LIGHT_ON_SECONDS = 2
LIGHT_OFF_SECONDS = 2

# Camera
MAIN_SIZE = (1280, 720)    # recorded clips
LORES_SIZE = (640, 352)    # detection + live stream (height must be even; 352 keeps 16:9-ish)
FRAMERATE = 15
CLIP_PREROLL_S = 3
CLIP_LENGTH_S = 10
TUNING_FILE = "imx708_wide.json"   # the clip has a 152° wide lens
STREAM_JPEG_QUALITY = 70

# Detection
IMGSZ = 320
CONFIRM_FRAMES = 2          # label must appear in this many consecutive frames
NIGHT_HYSTERESIS = 1.5      # day again once lux > night_lux * this
NIGHT_DEBOUNCE_S = 5        # lux must stay past the threshold this long to switch
PIR_DIRECTION_WINDOW_S = 2.0

# Open Images V7 classes we care about (110 animals + people)
ANIMAL_CLASSES = {
    # generic
    "Animal", "Mammal", "Carnivore", "Marine mammal",
    # mammals
    "Alpaca", "Antelope", "Armadillo", "Bat (Animal)", "Bear", "Brown bear", "Bull", "Camel",
    "Cat", "Cattle", "Cheetah", "Deer", "Dog", "Dolphin", "Elephant", "Fox", "Giraffe", "Goat",
    "Hamster", "Harbor seal", "Hedgehog", "Hippopotamus", "Horse", "Jaguar (Animal)", "Kangaroo",
    "Koala", "Leopard", "Lion", "Lynx", "Monkey", "Mouse", "Mule", "Otter", "Panda", "Pig",
    "Polar bear", "Porcupine", "Rabbit", "Raccoon", "Red panda", "Rhinoceros", "Sea lion", "Sheep",
    "Skunk", "Squirrel", "Tiger", "Whale", "Zebra",
    # birds
    "Bird", "Blue jay", "Canary", "Chicken", "Duck", "Eagle", "Falcon", "Goose", "Magpie",
    "Ostrich", "Owl", "Parrot", "Penguin", "Raven", "Sparrow", "Swan", "Turkey", "Woodpecker",
    # reptiles and amphibians
    "Crocodile", "Dinosaur", "Frog", "Lizard", "Reptile", "Snake", "Sea turtle", "Tortoise", "Turtle",
    # fish
    "Fish", "Goldfish", "Rays and skates", "Seahorse", "Shark",
    # invertebrates
    "Ant", "Bee", "Beetle", "Butterfly", "Caterpillar", "Centipede", "Crab", "Dragonfly", "Insect",
    "Invertebrate", "Isopod", "Jellyfish", "Ladybug", "Lobster", "Moths and butterflies", "Oyster",
    "Scorpion", "Shellfish", "Shrimp", "Snail", "Spider", "Squid", "Starfish", "Tick", "Worm",
    "Marine invertebrates",
}
PERSON_CLASSES = {"Person", "Man", "Woman", "Boy", "Girl"}
WANTED_CLASSES = ANIMAL_CLASSES | PERSON_CLASSES
MOTION_LABEL = "Motion (unidentified)"   # night PIR (camera blind)
MOTION_FAR = "Far motion"                 # day: FAR sensor only (~7 m)
MOTION_CLOSE = "Close motion"             # day: NEAR or BOTH (~3 m)


def normalize_label(label: str) -> str:
    """Man/Woman/Boy/Girl all count as Person."""
    return "Person" if label in PERSON_CLASSES else label


DEFAULT_SETTINGS = {
    "tracking_enabled": True,    # False = paused: no detection, motion alerts, events or deterrent
    "camera_rotate_180": True,   # camera is mounted upside down: flip the image (stream, AI, photos, clips)
    "alert_species": ["Bear", "Brown bear", "Polar bear", "Deer", "Fox", "Raccoon", "Skunk",
                      "Porcupine", "Lynx", "Dog", "Snake", "Person"],
    "confidence": 0.5,
    "cooldown_s": 30,
    "buzzer_enabled": True,
    "light_enabled": True,
    "deterrent_seconds": 5,
    "quiet_hours_enabled": False,
    "quiet_start": "22:00",
    "quiet_end": "07:00",
    "retention_days": 7,
    "disk_max_percent": 80,
    "clips_max_mb": 1024,        # video clips use at most this much; the oldest clips are deleted first
    "night_lux": 5.0,
    "push_enabled": True,
    "ml_trigger": "approach",    # when YOLO runs: approach (FAR then NEAR) / any (any PIR) / always
    "approach_window_s": 5,      # NEAR must fire within this many seconds of FAR
    "ml_active_s": 10,           # keep detecting this long after the last PIR motion
    "speciesnet_enabled": True,  # refine camera events with SpeciesNet (if .venv-speciesnet exists)
    "alert_on_motion": True,     # night PIR "Motion (unidentified)" events fire the deterrent
    "motion_alert_far": True,    # day: FAR-only motion -> event + push
    "motion_alert_close": True,  # day: NEAR/BOTH motion -> event + push
    "motion_deterrent_close": False,  # day: close motion also runs the buzzer + light
}

_lock = threading.Lock()
_settings: dict | None = None


def load_settings() -> dict:
    global _settings
    with _lock:
        if _settings is None:
            s = dict(DEFAULT_SETTINGS)
            if SETTINGS_PATH.exists():
                try:
                    s.update(json.loads(SETTINGS_PATH.read_text()))
                except (OSError, ValueError):
                    pass
            _settings = s
        return dict(_settings)


def save_settings(changes: dict) -> dict:
    """Merge known keys from changes into the settings and write them to disk."""
    global _settings
    current = load_settings()
    for key, value in changes.items():
        if key in DEFAULT_SETTINGS:
            current[key] = value
    with _lock:
        DATA.mkdir(parents=True, exist_ok=True)
        SETTINGS_PATH.write_text(json.dumps(current, indent=2))
        _settings = current
    return dict(current)


def camera_transform():
    """libcamera Transform for the camera: 180° (hflip + vflip) when camera_rotate_180 is on."""
    from libcamera import Transform

    rotate = load_settings().get("camera_rotate_180", True)
    return Transform(hflip=1, vflip=1) if rotate else Transform()


def ensure_dirs():
    for d in (DATA, SNAPSHOTS, CLIPS):
        d.mkdir(parents=True, exist_ok=True)
