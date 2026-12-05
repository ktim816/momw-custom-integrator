"""Single owner of the active-pack selection and the intent-vs-cfg sync verdict.

The UI intent lives in settings["active_list"]; the cfg reality is the first
listName in the live TOML (pipeline.active_pack). Writes to the selection go
through PackSession.select() so per-pack registries are scoped eagerly and the
sync verdict is always computed from live files, mirroring scripts/check_switch.py.
"""

from dataclasses import dataclass

from . import config, discovery, pipeline, plugin_follow, rule_paths
from .openmw_cfg import read_cfg
from .settings import Settings


@dataclass(frozen=True)
class SyncStatus:
    selected: str
    cfg_pack: str
    in_sync: bool
    reason: str


def pack_from_cfg(cfg_data: list[str], mods_dir: str) -> str:
    """The pack the cfg actually describes: dominant first component under mods_dir.

    The TOML's first listName is NOT the cfg reality once several packs have
    blocks: the configurator rebuilds openmw.cfg for the selected pack while the
    TOML keeps every block in its original order.
    """
    prefix = mods_dir.rstrip("/") + "/" if mods_dir else ""
    if not prefix:
        return ""
    counts: dict[str, int] = {}
    for path in cfg_data:
        if path.startswith(prefix):
            name = path[len(prefix):].split("/")[0]
            if name:
                counts[name] = counts.get(name, 0) + 1
    return max(counts, key=lambda n: counts[n]) if counts else ""


def evaluate_sync(selected: str, cfg_data: list[str]) -> SyncStatus:
    settings = Settings()
    mods_dir = settings["mods_dir"] or str(discovery.guess_mwmods(cfg_data) or "")
    name = pack_from_cfg(cfg_data, mods_dir)
    if not name:
        # Vanilla cfg with no pack paths: fall back to the TOML/settings verdict.
        name, _mods_dir, _root = pipeline.active_pack(cfg_data)
    if not selected:
        return SyncStatus(selected, name, False, "no-selection")
    if selected != name:
        return SyncStatus(selected, name, False, "mismatch")
    return SyncStatus(selected, name, True, "")


class PackOutOfSyncError(RuntimeError):
    def __init__(self, status: SyncStatus) -> None:
        super().__init__(
            "%s is out of sync with openmw.cfg (%s)"
            % (status.selected or "selection", status.cfg_pack)
        )
        self.status = status


class PackSession:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        # The cfg reading behind the last sync verdict. The pack-card
        # "configured" label reads this same data, so card and footer never
        # disagree; None means no verdict has been computed yet (unknown),
        # an empty list is a real reading of a cfg with no data paths.
        self.last_cfg_data: list[str] | None = None

    @property
    def active_list(self) -> str:
        return self._settings["active_list"] or ""

    def select(self, name: str) -> SyncStatus:
        self._settings["active_list"] = name
        self._settings.save()
        plugin_follow.set_active_list(name)
        rule_paths.ensure_pack_rules(name)
        return self.sync_status()

    def clear(self) -> SyncStatus:
        return self.select("")

    def sync_status(self) -> SyncStatus:
        cfg_path = self._settings["openmw_cfg"] or str(config.OPENMW_CFG_PATH)
        cfg_data, _content = read_cfg(cfg_path)
        self.last_cfg_data = cfg_data
        return evaluate_sync(self.active_list, cfg_data)

    def require_sync(self) -> SyncStatus:
        status = self.sync_status()
        if not status.in_sync:
            raise PackOutOfSyncError(status)
        return status
