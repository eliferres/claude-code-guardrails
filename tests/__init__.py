"""The Python tests. The package lives in tools/, so a checkout runs without installing it."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
