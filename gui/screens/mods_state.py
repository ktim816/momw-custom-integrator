"""ModsScreen state/data mixin: constants, node/row state, data builders."""

import os

import gi

gi.require_version("Pango", "1.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")

from typing import TYPE_CHECKING

from momw_integrator import umo_mods
from momw_integrator.blacklist import prepare, state_pre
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
    L_DATE,
) = range(12)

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
    T_DATE,
) = range(16)

VANILLA_MASTERS = {"morrowind.esm", "tribunal.esm", "bloodmoon.esm"}

KIND_TAB = {
    "remove_data": "base_paths",
    "remove_content": "base_plugins",
    "custom_paths": "custom_paths",
    "custom_plugins": "custom_plugins",
    "generated": "base_plugins",
}

# The disable kind of each tab; the generated stage (brief 85) shares the
# base_plugins tab but is not a disable, so it stays out of this reverse map.
TAB_KIND = {
    tab: kind for kind, tab in KIND_TAB.items() if kind != "generated"
}

TABS = (
    ("base_plugins", "Base Plugins"),
    ("base_paths", "Base Mods"),
    ("custom_plugins", "Custom Plugins"),
    ("custom_paths", "Custom Mods"),
)

HINTS = {
    "base_plugins": "Clearing a checkbox stages the plugin for removeContent.",
    "base_paths": "Clearing a checkbox stages the folder for removeData and cascades to children.",
    "custom_plugins": "Found in custom/ and custom/umo/. Checkbox edits are staged "
    "on the Pending tab and survive an app restart.",
    "custom_paths": "Found in custom/ and custom/umo/. Checkbox edits are staged "
    "on the Pending tab and survive an app restart.",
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
    rule_report: list
    _categories_cache: tuple | None

    def _staged_keys(self, tab):
        kind = TAB_KIND.get(tab)
        if not kind:
            return set()
        pending = self.app.pending_edits()
        keys = pending.staged_keys(kind)
        if tab == "base_plugins":
            # Generated stages (brief 85) paint the same rows Pending; their
            # exact names normalize to the base-plugin row key.
            keys = keys | {
                norm_key(v) for v in pending.staged_keys("generated")
            }
        return keys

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

    def _custom_home(self, node):
        """(mod root, folder name, under_umo) of a custom row, or None.

        The home is the first folder under custom/umo, or the mod root
        directly under custom/; children inherit their root's home.
        """
        if not node.paths:
            return None
        root = os.path.join(self.app.mods_dir or "", "custom")
        rel = os.path.relpath(node.paths[0], root)
        if rel.startswith(".."):
            return None
        parts = [p for p in rel.split(os.sep) if p not in (".", "")]
        if not parts:
            return None
        if parts[0] == "umo":
            if len(parts) < 2:
                return None
            return os.path.join(root, "umo", parts[1]), parts[1], True
        return os.path.join(root, parts[0]), parts[0], False

    def _custom_management(self, node):
        """managed | unmanaged | unknown for one custom mod row.

        A manual mod directly under custom/ is never umo-managed: location
        alone verdicts it. Under custom/umo the warm session index decides;
        a cold index is no verdict (brief 01).
        """
        home = self._custom_home(node)
        if home is None:
            return "unknown"
        _root, name, under_umo = home
        if not under_umo:
            return "unmanaged"
        index = umo_mods.cached("custom")
        if index is None:
            return "unknown"
        return "managed" if name in (index.get("by_dir") or {}) else "unmanaged"

    def _custom_unmanaged(self, node):
        return self._custom_management(node) == "unmanaged"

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

        if custom and state == "Active" and self._custom_unmanaged(node):
            state = "Unmanaged"
        node.blocked = not node.enabled
        node.pending = self._node_pending(node, staged, custom)
        node.state = "Pending" if node.pending else state
        node.custom = custom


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


