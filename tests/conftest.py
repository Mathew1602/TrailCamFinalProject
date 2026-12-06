"""Tests run without hardware: TRAILCAM_MOCK=1 and a temporary data folder."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ["TRAILCAM_MOCK"] = "1"
os.environ["TRAILCAM_DATA"] = tempfile.mkdtemp(prefix="trailcam-test-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from backend.app import config, db  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_data():
    """Empty data folder, default settings and a new database for every test."""
    shutil.rmtree(config.DATA, ignore_errors=True)
    config._settings = None
    config.ensure_dirs()
    db.init()
    yield
    config._settings = None


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(config.DATA, ignore_errors=True)
