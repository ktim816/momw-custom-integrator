"""Project paths and user state paths.

Rule file names, ordering and directory resolution live in rule_paths, which
reads settings on every access. Only fallback locations are defined here.
"""

from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent

APP_STATE_DIR = Path.home() / ".config" / "momw-custom-integrator"
STATE_FILE = APP_STATE_DIR / "state.json"
# Tool-flags catalog cache, keyed by binary identity (owner 12-14); shared by
# every pack and site because the catalog belongs to the tool binary.
TOOLS_FLAGS_FILE = APP_STATE_DIR / "tool-flags.json"

BASE_DIR = Path.home() / ".config" / "openmw"
TOML_PATH = BASE_DIR / "momw-customizations.toml"
OPENMW_CFG_PATH = BASE_DIR / "openmw.cfg"

# Fallbacks only; the authoritative paths are settings mlox_dir/order_dir, set on
# the Paths screen. A default must not guess the user's modding layout, and must
# stay writable when the app is installed under /usr/lib as a .deb.
MLOX_DIR = APP_STATE_DIR / "rules"
ORDER_DIR = APP_STATE_DIR / "order"
