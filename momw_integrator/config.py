"""Project paths, user state paths and rule source definitions."""

from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
MLOX_DIR = PROJECT_DIR / "mlox"
ORDER_DIR = PROJECT_DIR / "order"
SCRIPTS_DIR = PROJECT_DIR / "scripts"


APP_STATE_DIR = Path.home() / ".config" / "momw-custom-integrator"
STATE_FILE = APP_STATE_DIR / "state.json"

BASE_DIR = Path.home() / ".config" / "openmw"
TOML_PATH = BASE_DIR / "momw-customizations.toml"
OPENMW_CFG_PATH = BASE_DIR / "openmw.cfg"


RULE_FILES = [
    MLOX_DIR / "mlox_base.txt",
    MLOX_DIR / "mlox_user.txt",
    MLOX_DIR / "mlox_my_rules.txt",
]
MY_RULES_FILE = MLOX_DIR / "mlox_my_rules.txt"
PLUGIN_ORDER_FILE = ORDER_DIR / "plugin-order.yml"
DATA_RULES_FILE = ORDER_DIR / "data-path-order.yml"
DATA_PATH_RULES_FILE = MLOX_DIR / "mlox_data_path_rules.txt"

GITLAB_DATA = (
    "https://gitlab.com/modding-openmw/modding-openmw.com"
    "/-/raw/master/momw/momw/data_seeds/data"
)
RULE_SOURCES = [
    (
        "mlox_base.txt",
        "https://raw.githubusercontent.com/DanaePlays/mlox-rules/main/mlox_base.txt",
        MLOX_DIR / "mlox_base.txt",
    ),
    (
        "mlox_user.txt",
        "https://raw.githubusercontent.com/DanaePlays/mlox-rules/main/mlox_user.txt",
        MLOX_DIR / "mlox_user.txt",
    ),
    (
        "data-path-order.yml",
        f"{GITLAB_DATA}/data-path-order.yml",
        ORDER_DIR / "data-path-order.yml",
    ),
    (
        "plugin-order.yml",
        f"{GITLAB_DATA}/plugin-order.yml",
        ORDER_DIR / "plugin-order.yml",
    ),
]
