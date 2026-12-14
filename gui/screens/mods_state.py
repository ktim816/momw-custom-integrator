"""ModsScreen state/data mixin: constants, node/row state, data builders."""

import os

import gi

gi.require_version("Pango", "1.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")

from typing import TYPE_CHECKING

from momw_integrator import fresh
from momw_integrator.blacklist import prepare, state_pre
from momw_integrator.display_tree import split_custom
from momw_integrator.text import norm_key, normalize_path_part

if TYPE_CHECKING:
    from gui.app import App

LOCKED_DIM = 0.45

(
    L_ON,
    L_NAME,
    L_STATE,
    L_FG,
    L_BG,
    L_IDX,
    L_ACT,
    L_INCONS,
    L_SHOW_ON,
    L_XALIGN,
    L_HEADER,
) = range(11)

(
    T_NAME,
    T_WEIGHT,
    T_ON,
    T_INCONS,
    T_STATE,
    T_FG,
    T_BG,
    T_KEY,
    T_RAW,
    T_KIND,
    T_ROOT,
    T_ACT,
    T_SHOW_ON,
    T_XALIGN,
    T_HEADER,
) = range(15)

GROUP_NEW = "new"

GROUP_OLD = "existing"

GROUP_TITLE = {GROUP_NEW: "New mods", GROUP_OLD: "Existing mods"}

GROUP_BY_TITLE = {title: group for group, title in GROUP_TITLE.items()}

VANILLA_MASTERS = {"morrowind.esm", "tribunal.esm", "bloodmoon.esm"}

KIND_TAB = {
    "remove_data": "base_paths",
    "remove_content": "base_plugins",
    "custom_paths": "custom_paths",
    "custom_plugins": "custom_plugins",
}

TAB_KIND = {tab: kind for kind, tab in KIND_TAB.items()}

TABS = (
    ("base_plugins", "Base Plugins"),
    ("base_paths", "Base Mods"),
    ("custom_plugins", "Custom Plugins"),
    ("custom_paths", "Custom Mods"),
)

HINTS = {
    "base_plugins": "Clearing a checkbox stages the plugin for removeContent.",
    "base_paths": "Clearing a checkbox stages the folder for removeData and cascades to children.",
    "custom_plugins": "Discovered in custom/ and custom/umo/. Staged edits are remembered "
    "in ~/.config/momw-custom-integrator/state.json.",
    "custom_paths": "Discovered in custom/ and custom/umo/. Staged edits are remembered "
    "in ~/.config/momw-custom-integrator/state.json.",
}


def scope_inputs(app, m):
    """(full_scope, index_ready, blocked_set, prepared) for row-state reads."""
    full_scope = getattr(app, "index_scope", "custom") == "full"
    index_ready = app.custom_index_ready()
    blocked_set = {normalize_path_part(r) for r in m["remove_content"]}
    prepared = prepare(m["remove_data"]) if full_scope else []
    return full_scope, index_ready, blocked_set, prepared


class ModsState:
    app: "App"
    pages: dict
    rows: dict
    nodes: dict
    fresh_paths: set
    fresh_plugins: set
    collapsed_groups: set
    rule_report: list
    _categories_cache: tuple | None

    def _staged_keys(self, tab):
        kind = TAB_KIND.get(tab)
        if not kind:
            return set()
        return self.app.pending_edits().staged_keys(kind)

    @staticmethod
    def _node_pending(node, staged, custom):
        if not staged:
            return False
        if custom:
            return any(norm_key(p) in staged for p in node.paths)
        nk = node.key
        return any(
            nk == k or nk.startswith(k + "/") or k.startswith(nk + "/") for k in staged
        )

    @staticmethod
    def _row_pending(row, staged):
        if not staged:
            return False
        # custom_plugins stage by exact name (case-variant files are distinct);
        # base plugin rows keep the normalized key used by remove_content.
        key = row["name"] if row["custom"] else norm_key(row["name"])
        return key in staged

    def _node_state(self, node, m, prepared, custom, staged=()):
        """Recompute enable/state flags. Pairs, replaced and stale stay as built.

        Both branches derive the checkbox the same way: enabled when every path
        under the node is live, inconsistent when only some are. A partly live
        folder is reported as Partly blocked, never as Disabled.
        """
        isdir = self.app.isdir
        locked = (not custom) and getattr(node, "locked", False)
        if custom:
            flags = [self.app.custom_enabled(True, p) for p in node.paths]
            node.kind, node.rule = None, None
        elif locked:
            flags = []
            node.kind, node.rule = None, None
        else:
            kind, rule = state_pre(node.key, prepared)
            node.kind, node.rule = kind, rule
            if kind is not None:
                # The node itself is named by a rule: the whole subtree is off.
                flags = [False]
            else:
                flags = [
                    state_pre(
                        norm_key(os.path.relpath(p, self.app.root_dir)), prepared
                    )[0]
                    is None
                    for p in node.paths
                ]

        if locked:
            node.enabled, node.mixed, node.orphan = True, False, False
            state = "Locked"
        elif flags:
            node.enabled = all(flags)
            node.mixed = any(flags) and not node.enabled
            missing = [p for p in node.paths if not isdir(p)]
            node.orphan = bool(node.paths) and len(missing) == len(node.paths)
            if node.mixed:
                state = "Partly blocked"
            elif not node.enabled:
                state = "Disabled"
            elif node.orphan:
                state = "Missing on disk"
            elif getattr(node, "replaced", False):
                state = "Replaced"
            else:
                state = "Active"
        else:
            node.enabled, node.mixed, node.orphan = True, False, False
            state = "Active"

        # A hard [NearEnd] relocation writes removeData AND re-inserts the entry
        # at the tail: blocked in place, active in the final order -> Moved, not
        # Disabled. The generator's moved set is the only source (brief 24).
        node.moved_rule = None
        moved = m.get("moved_data") or {}
        if (not custom and not locked and state == "Disabled" and node.paths
                and all(p in moved for p in node.paths)):
            node.enabled, node.mixed = True, False
            state = "Moved"
            node.moved_rule = ", ".join(sorted({moved[p] for p in node.paths}))

        node.blocked = not node.enabled
        node.pending = self._node_pending(node, staged, custom)
        node.state = "Pending" if node.pending else state
        node.custom = custom


    def _sync_fresh(self):
        """Refresh the New batch from the latest scan stamp.

        Custom mods are shared across packs, so the snapshot is keyed globally
        rather than by the active pack.
        """
        m = self.app.model
        assert m is not None
        cl = getattr(self.app, "custom_lists", None)
        if not m or cl is None:
            self.fresh_paths, self.fresh_plugins = set(), set()
            return
        stamp = (cl.cache or {}).get("scanned_at") or 0
        self.fresh_paths, self.fresh_plugins = fresh.batch(stamp)

    def _is_new(self, key, item):
        fresh_paths = getattr(self, "fresh_paths", ()) or ()
        fresh_plugins = getattr(self, "fresh_plugins", ()) or ()
        if key == "custom_paths":
            return any(norm_key(p) in fresh_paths for p in item.paths)
        if key == "custom_plugins":
            return norm_key(item["name"]) in fresh_plugins
        return False

    def _group_of(self, key, item):
        """Which temporary group a row belongs to, or None for base tabs."""
        if key == "custom_paths" and (getattr(self, "fresh_paths", ()) or ()):
            return GROUP_NEW if self._is_new(key, item) else GROUP_OLD
        if key == "custom_plugins" and (getattr(self, "fresh_plugins", ()) or ()):
            return GROUP_NEW if self._is_new(key, item) else GROUP_OLD
        return None

    def _custom_dates(self):
        """Per-mod-folder dates from the persisted scan cache; no disk ops."""
        from momw_integrator.text import abs_from_root

        cl = getattr(self.app, "custom_lists", None)
        cache = getattr(cl, "cache", None) or {}
        root = cache.get("root") or ""
        return {
            abs_from_root(key, root): entry["fp"]
            for key, entry in (cache.get("mods") or {}).items()
            if entry.get("fp")
        }

    @staticmethod
    def _date_of(paths, dates):
        """Newest mod-folder date among paths; None when no folder is known."""
        best = None
        for p in paths:
            fp = dates.get(os.path.normpath(split_custom(p)[1]))
            if fp and (best is None or fp > best):
                best = fp
        return best

    @staticmethod
    def _row_enabled(row):
        return row.enabled if hasattr(row, "enabled") else row["enabled"]

    @staticmethod
    def _row_locked(row):
        if isinstance(row, dict):
            return bool(row.get("locked"))
        return bool(getattr(row, "locked", False))


    def _base_categories(self):
        """Real category folder names of the active pack, lowercase and cached."""
        m = self.app.model
        assert m is not None
        if not m:
            return set()
        root = self.app.root_dir
        paths = m.get("base_paths") or []
        key = (root, len(paths), paths[0] if paths else "", paths[-1] if paths else "")
        cache = getattr(self, "_categories_cache", None)
        if cache is not None and cache[0] == key:
            return cache[1]
        names = set()
        for p in paths:
            rel = os.path.relpath(p, root)
            if rel.startswith(".."):
                continue
            parts = [x for x in rel.split(os.sep) if x not in (".", "")]
            if parts:
                names.add(parts[0].lower())
        self._categories_cache = (key, names)
        return names


