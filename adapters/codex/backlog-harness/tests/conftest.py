"""Keep subprocess tests on the provider checkout selected by pytest."""

import os
from pathlib import Path


def pytest_configure():
    source = str(Path(__file__).resolve().parents[1])
    inherited = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = source + (os.pathsep + inherited if inherited else "")
