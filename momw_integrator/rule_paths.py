"""Resolve mlox and MOMW seed rule locations from user settings.

Naming convention inside the mlox folder:
  mlox_*.txt      -> plugin rules
  mlox_*.d.txt    -> data path rules

The `.d.txt` suffix is the only discriminator; no individual filename is
special-cased. In EVERY mlox_*.d.txt [NearEnd] is a tail bias and [NearStart]
a head bias of the data path order (owner 12-16, 12-18), exactly like the
plugin biases; rule edges override them. [Order] blocks accept full paths
and the mlox wildcards *, ? and <VER>; [Note] is documentation prose.

Both directories are user-configurable so the app can ship as a .deb with the
rules living outside the installed tree. Empty settings fall back to the
directories bundled with the project.

Scope: mlox_base.txt / mlox_user.txt are shared and stay in the mlox_dir root.
mlox_my_rules.txt and every mlox_*.d.txt belong to a pack and resolve from
mlox_dir/<pack>/ when a pack is passed. Reads never create anything; seeding
is the explicit write side ensure_pack_rules().
"""

from pathlib import Path

from . import config, order_store
from .settings import Settings

RULE_GLOB = "mlox_*.txt"
DATA_SUFFIX = ".d.txt"
DATA_GLOB = "mlox_*" + DATA_SUFFIX
MY_RULES_NAME = "mlox_my_rules.txt"
DATA_FALLBACK_NAME = "mlox_my_rules.d.txt"
SHARED_RULE_NAMES = ("mlox_base.txt", "mlox_user.txt")
DATA_DEFAULT_ORDER = ()
SEED_NAMES = ("plugin-order.yml", "data-path-order.yml")

# Files written by earlier builds are renamed once, on first access.
LEGACY_DATA_MAP = {
    "mlox_data_path_rules.txt": DATA_FALLBACK_NAME,
    "mlox_data_path.d.txt": DATA_FALLBACK_NAME,
}

_MIGRATED = set()


def mlox_dir(settings=None):
    if settings is None:
        settings = Settings()
    return Path(settings["mlox_dir"] or config.MLOX_DIR)


def order_dir(settings=None):
    if settings is None:
        settings = Settings()
    return Path(settings["order_dir"] or config.ORDER_DIR)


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

    Shared base/user come from the mlox_dir root; with pack, EVERY non-data
    mlox_*.txt in mlox_dir/<pack>/ is individual to that pack.
    """
    directory = Path(mlox) if mlox else mlox_dir()
    _migrate(directory)
    root_names = [n for n in _glob(directory, RULE_GLOB) if not is_data_name(n)]
    shared = [n for n in root_names if n in SHARED_RULE_NAMES]
    if pack:
        pack_directory = directory / pack
        _migrate(pack_directory)
        individual = [
            n for n in _glob(pack_directory, RULE_GLOB) if not is_data_name(n)
        ]
        return sorted(shared) + sorted(individual)
    return sorted(shared) + sorted(
        n for n in root_names if n not in SHARED_RULE_NAMES
    )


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


def ordered_names(mlox=None, pack=None, order=None):
    found = discover(mlox, pack)
    shared_found = [n for n in found if n in SHARED_RULE_NAMES]
    individual = [n for n in found if n not in SHARED_RULE_NAMES]
    shared = _ordered(
        shared_found,
        order_store.read_pack_order(plugin_order_file(order), order_store.SHARED_KEY),
        SHARED_RULE_NAMES,
    )
    saved = order_store.read_pack_order(plugin_order_file(order), pack) if pack else []
    return shared + _ordered(individual, saved, (MY_RULES_NAME,))


def ordered_data_names(mlox=None, pack=None, order=None):
    saved = order_store.read_pack_order(data_rules_file(order), pack) if pack else []
    return _ordered(discover_data(mlox, pack), saved, DATA_DEFAULT_ORDER)


def plugin_rule_files(mlox=None, pack=None, order=None):
    directory = Path(mlox) if mlox else mlox_dir()
    return [
        (directory / pack / n)
        if pack and n not in SHARED_RULE_NAMES
        else (directory / n)
        for n in ordered_names(directory, pack, order)
    ]


def data_path_rule_files(mlox=None, pack=None, order=None):
    directory = Path(mlox) if mlox else mlox_dir()
    target = directory / pack if pack else directory
    return [target / n for n in ordered_data_names(directory, pack, order)]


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


def totals(mlox=None, packs=()):
    """(plugin, data) rule-file counts: shared root + every listed pack dir."""
    directory = Path(mlox) if mlox else mlox_dir()
    plugin = sum(1 for n in SHARED_RULE_NAMES if (directory / n).is_file())
    data = 0
    for pack in packs:
        plugin += len(
            [n for n in discover(directory, pack) if n not in SHARED_RULE_NAMES]
        )
        data += len(discover_data(directory, pack))
    return plugin, data


def plugin_order_file(order=None):
    return (Path(order) if order else order_dir()) / "plugin-order.yml"


def data_rules_file(order=None):
    return (Path(order) if order else order_dir()) / "data-path-order.yml"


def status(mlox=None, order=None, pack=None, on_mlox=None):
    """Readiness plus the names still missing, for the Sort tooltip.

    The mlox CLI is auto-detected (mlox_cli.detect) and probed; there is no
    path setting (owner decision 12-13). on_mlox switches the probe to its
    async form: a cold -v run must not freeze the UI thread. shared_missing
    names absent base/user files while rules exist; it informs the Paths hint
    and never gates Sort.
    """
    directory = Path(mlox) if mlox else mlox_dir()
    present = [f for f in plugin_rule_files(mlox, pack) if f.is_file()]
    data_present = [f for f in data_path_rule_files(mlox, pack) if f.is_file()]
    # Empty pack rules count as present (owner 12-15): the census covers every
    # pack dir on disk, like the Paths Found note, not just the active pack.
    packs = (
        sorted(p.name for p in directory.iterdir() if p.is_dir())
        if directory.is_dir()
        else []
    )
    any_rules = bool(present) or totals(directory, packs)[0] > 0
    shared_missing = (
        [n for n in SHARED_RULE_NAMES if not (directory / n).is_file()]
        if any_rules
        else []
    )
    missing = []
    if not any_rules:
        missing.append("mlox_*.txt plugin rules")
    for file in (plugin_order_file(order), data_rules_file(order)):
        if not file.is_file():
            missing.append(file.name)
    from . import mlox_cli

    exe = mlox_cli.detect()
    if on_mlox is None:
        mlox_state = mlox_cli.probe(exe)
    else:
        mlox_state = mlox_cli.probe_async(exe, on_mlox)
    if mlox_state["state"] != "ok":
        missing.append("mlox CLI")
    return {
        "ready": not missing,
        "missing": missing,
        # Informational, NOT a Sort blocker: shared files the Pull button
        # fetches while pack rules already exist (owner 12-15).
        "shared_missing": shared_missing,
        "optional_missing": [] if data_present else [DATA_GLOB],
        "rule_count": len(present),
        "data_rule_count": len(data_present),
        "mlox": mlox_state,
    }
