"""Resolve local paths without hardcoding anyone's home directory.

The app stores the mods root in settings.json; config.py already derives every
~/.config path from Path.home(). Scripts must use the same sources so they work
on any machine and carry no personal paths in a public repository.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from momw_integrator import config


def mods_dir():
    """Mods root from settings.json; empty when the app has not run yet."""
    path = config.APP_STATE_DIR / "settings.json"
    try:
        return json.loads(path.read_text("utf-8")).get("mods_dir") or ""
    except (OSError, ValueError):
        return ""


def require_mods(value):
    """Exit with a usable message instead of silently using a wrong root."""
    if not value:
        raise SystemExit(
            "mods root unknown: run the app once, or pass --mods /path/to/mwmods")
    return value
