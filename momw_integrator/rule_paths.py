"""Resolve mlox and MOMW seed rule locations from user settings.

Naming convention inside the mlox folder:
  mlox_*.txt      -> plugin rules
  mlox_*.d.txt    -> data path rules

The `.d.txt` suffix is the only discriminator; no individual filename is
special-cased. In EVERY mlox_*.d.txt the [NearEnd] section means the absolute
end of the data path order, exactly like [NearEnd] in mlox_my_rules.txt does for
plugins. [Order] blocks accept full paths and wildcards.

Both directories are user-configurable so the app can ship as a .deb with the
rules living outside the installed tree. Empty settings fall back to the
directories bundled with the project.

Scope: mlox_base.txt / mlox_user.txt are shared and stay in the mlox_dir root.
mlox_my_rules.txt and every mlox_*.d.txt belong to a pack and resolve from
mlox_dir/<pack>/ when a pack is passed. Reads never create anything; seeding
is the explicit write side ensure_pack_rules().
"""

from pathlib import Path

from . import config
from .settings import Settings

RULE_GLOB = "mlox_*.txt"
DATA_SUFFIX = ".d.txt"
DATA_GLOB = "mlox_*" + DATA_SUFFIX
MY_RULES_NAME = "mlox_my_rules.txt"
DATA_FALLBACK_NAME = "mlox_data_path.d.txt"
DEFAULT_ORDER = ("mlox_base.txt", "mlox_user.txt", MY_RULES_NAME)
DATA_DEFAULT_ORDER = ()
SEED_NAMES = ("plugin-order.yml", "data-path-order.yml")

# Files written by earlier builds are renamed once, on first access.
LEGACY_DATA_MAP = {"mlox_data_path_rules.txt": DATA_FALLBACK_NAME}

_MIGRATED = set()


def mlox_dir():
    return Path(Settings()["mlox_dir"] or config.MLOX_DIR)


def order_dir():
    return Path(Settings()["order_dir"] or config.ORDER_DIR)


def is_data_name(name):
    return str(name).endswith(DATA_SUFFIX)


def _migrate(directory):
    """Rename legacy data rule files so the suffix convention holds."""
    key = str(directory)
    if key in _MIGRATED or not directory.is_dir():
        return
    _MIGRATED.add(key)
    for old, new in LEGACY_DATA_MAP.items():
        src = directory / old
        dest = directory / new
        if not src.is_file() or dest.exists():
            continue
        try:
            src.rename(dest)
        except OSError:
            pass


def _glob(directory, pattern):
    if not directory.is_dir():
        return []
    return sorted(p.name for p in directory.glob(pattern) if p.is_file())


def discover(mlox=None, pack=None):
    """Plugin rule files: mlox_*.txt without the .d.txt suffix.

    With pack, MY_RULES_NAME comes from mlox_dir/<pack>/ instead of the root;
    every other root file stays shared.
    """
    directory = Path(mlox) if mlox else mlox_dir()
    _migrate(directory)
    names = [n for n in _glob(directory, RULE_GLOB) if not is_data_name(n)]
    if pack:
        pack_directory = directory / pack
        _migrate(pack_directory)
        names = [n for n in names if n != MY_RULES_NAME]
        if (pack_directory / MY_RULES_NAME).is_file():
            names.append(MY_RULES_NAME)
    return sorted(names)


def discover_data(mlox=None, pack=None):
    """Data path rule files: every mlox_*.d.txt, from the pack dir when given."""
    directory = Path(mlox) if mlox else mlox_dir()
    if pack:
        directory = directory / pack
    _migrate(directory)
    return _glob(directory, DATA_GLOB)


def _ordered(found, saved, defaults):
    out = [n for n in saved if n in found]
    for name in defaults:
        if name in found and name not in out:
            out.append(name)
    for name in found:
        if name not in out:
            out.append(name)
    return out


def ordered_names(mlox=None, pack=None):
    return _ordered(
        discover(mlox, pack), Settings().data.get("mlox_order") or [], DEFAULT_ORDER
    )


def ordered_data_names(mlox=None, pack=None):
    return _ordered(
        discover_data(mlox, pack),
        Settings().data.get("mlox_data_order") or [],
        DATA_DEFAULT_ORDER,
    )


def plugin_rule_files(mlox=None, pack=None):
    directory = Path(mlox) if mlox else mlox_dir()
    return [
        (directory / pack / n) if pack and n == MY_RULES_NAME else (directory / n)
        for n in ordered_names(directory, pack)
    ]


def data_path_rule_files(mlox=None, pack=None):
    directory = Path(mlox) if mlox else mlox_dir()
    target = directory / pack if pack else directory
    return [target / n for n in ordered_data_names(directory, pack)]


def my_rules_file(mlox=None, pack=None):
    directory = Path(mlox) if mlox else mlox_dir()
    return (directory / pack if pack else directory) / MY_RULES_NAME


def data_path_rules_file(mlox=None, pack=None):
    """First data rule file, for callers that need a single path."""
    files = data_path_rule_files(mlox, pack)
    if files:
        return files[0]
    directory = Path(mlox) if mlox else mlox_dir()
    return (directory / pack if pack else directory) / DATA_FALLBACK_NAME


def ensure_pack_rules(pack, mlox=None):
    """Write side: create mlox_dir/<pack>/ and empty seeds, never overwrite.

    Triggers are pack selection, a successful install/update job and catalog
    refresh - never a read path. Existing files are left byte-for-byte alone.
    """
    if not pack:
        return None
    directory = (Path(mlox) if mlox else mlox_dir()) / pack
    directory.mkdir(parents=True, exist_ok=True)
    for name in (MY_RULES_NAME, DATA_FALLBACK_NAME):
        path = directory / name
        if not path.exists():
            path.write_text("", encoding="utf-8")
    return directory


def plugin_order_file(order=None):
    return (Path(order) if order else order_dir()) / "plugin-order.yml"


def data_rules_file(order=None):
    return (Path(order) if order else order_dir()) / "data-path-order.yml"


def status(mlox=None, order=None, pack=None):
    """Readiness plus the names still missing, for the Sort tooltip."""
    present = [f for f in plugin_rule_files(mlox, pack) if f.is_file()]
    data_present = [f for f in data_path_rule_files(mlox, pack) if f.is_file()]
    missing = []
    if not present:
        missing.append("mlox_*.txt plugin rules")
    for file in (plugin_order_file(order), data_rules_file(order)):
        if not file.is_file():
            missing.append(file.name)
    return {
        "ready": not missing,
        "missing": missing,
        "optional_missing": [] if data_present else [DATA_GLOB],
        "rule_count": len(present),
        "data_rule_count": len(data_present),
    }
