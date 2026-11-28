"""The bridge's version must match the repo's VERSION file (see scripts/version.sh)."""
from pathlib import Path
import re

from jarvis_bridge import __version__

ROOT = Path(__file__).resolve().parents[3]


def test_bridge_version_matches_version_file():
    assert __version__ == (ROOT / "VERSION").read_text().strip()


def test_pyproject_version_matches():
    m = re.search(r'^version = "([^"]+)"', (ROOT / "services/python/pyproject.toml").read_text(), re.M)
    assert m and m.group(1) == __version__
