"""ModsScreen state/data mixin: constants, node/row state, data builders."""

import os

import gi

gi.require_version("Pango", "1.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")

from typing import TYPE_CHECKING

from gui.widgets import (
    short_path,
)
from momw_integrator import base_remap
from momw_integrator import baseline as baseline_store
from momw_integrator import fresh
from momw_integrator.blacklist import prepare, state_pre
from momw_integrator.display_tree import build_display_tree, flatten, split_custom
from momw_integrator.text import norm_key, normalize_path_part
from momw_integrator.theme import C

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

    def _row_state(
        self, r, m, blocked_set, prepared, full_scope, index_ready, staged=()
    ):
        """Recompute enable/state flags for a plugin row."""
        name = r["name"]
        homes = r["homes"]
        if r["custom"]:
            r["enabled"] = self.app.custom_enabled(False, name)
            r["blocked"] = not r["enabled"]
            r["orphan"] = index_ready and not homes
            if not r["enabled"]:
                state = "Disabled"
            elif r["orphan"]:
                state = "Not found on disk"
            else:
                state = "Active"
        else:
            r["blocked"] = normalize_path_part(name) in blocked_set
            r["enabled"] = not r["blocked"]
            r["orphan"] = False
            if full_scope and homes:
                live = [
                    h
                    for h in homes
                    if state_pre(
                        norm_key(os.path.relpath(h, self.app.root_dir)), prepared
                    )[0]
                    is None
                ]
                r["orphan"] = not live and not r["blocked"]
            moved = m.get("moved_plugins") or {}
            r["moved_rule"] = None
            if r["locked"]:
                state = "Locked"
            elif r["blocked"] and name.lower() in moved:
                # Relocated by a hard [NearEnd]: removeContent names it, but the
                # generator re-inserts it at the tail, so it stays enabled.
                state = "Moved"
                r["enabled"] = True
                r["moved_rule"] = moved[name.lower()]
            elif r["blocked"]:
                state = "Disabled"
            elif r["pairs"]:
                state = "Replaced"
            elif r["orphan"]:
                state = "Orphan"
            else:
                state = "Active"
        r["pending"] = self._row_pending(r, staged)
        r["state"] = "Pending" if r["pending"] else state
        r["act"] = (not r["locked"]) or (not r["enabled"])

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

    def _row_short_value(self, row):
        """The identifier written into the config, relative to its own root."""
        if isinstance(row, dict):
            return row["name"]
        raw = getattr(row, "raw", "")
        if not raw:
            return ""
        if getattr(row, "custom", False):
            parts = [p for p in raw.split(os.sep) if p]
            for marker in ("umo", "custom"):
                if marker in parts:
                    rest = parts[parts.index(marker) + 1 :]
                    if rest:
                        return os.path.join(*rest)
            base = getattr(self.app, "mods_dir", "")
            if base:
                try:
                    rel = os.path.relpath(raw, base)
                except ValueError:
                    return raw
                if not rel.startswith(".."):
                    return rel
        return raw

    def _row_path(self, row):
        """Real folder to reveal for a plugin or a data path row."""
        if isinstance(row, dict):
            homes = row.get("homes") or []
            if not homes:
                homes = self.app.plugin_locations().get(row["name"].lower(), [])
            return homes[0] if homes else ""
        paths = getattr(row, "paths", None) or []
        full = getattr(row, "full", "")
        if len(paths) == 1 and full:
            return full
        real = getattr(row, "real", "")
        raw = getattr(row, "raw", "")
        target = real or raw
        if not target:
            return paths[0] if paths else ""
        if getattr(row, "custom", False):
            return target
        return os.path.join(self.app.root_dir, target)

    def _row_full_path(self, row):
        if isinstance(row, dict):
            folder = self._row_path(row)
            if not folder:
                return ""
            return self._resolve_plugin_file(folder, row["name"]) or os.path.join(
                folder, row["name"]
            )
        return self._row_path(row)

    @staticmethod
    def _resolve_plugin_file(folder, name):
        """Actual on-disk path of a plugin, tolerating a case difference."""
        direct = os.path.join(folder, name)
        if os.path.isfile(direct):
            return direct
        wanted = name.lower()
        try:
            with os.scandir(folder) as it:
                for entry in it:
                    if entry.name.lower() == wanted:
                        try:
                            if entry.is_file(follow_symlinks=False):
                                return entry.path
                        except OSError:
                            continue
        except OSError:
            pass
        return ""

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

    def _plugins(self, key, names, custom, extra=()):
        m = self.app.model
        assert m is not None
        full_scope, index_ready, blocked_set, prepared = scope_inputs(self.app, m)
        staged = self._staged_keys(key)
        dates = self._custom_dates() if custom else {}
        ordered = list(names)
        seen = {normalize_path_part(n) for n in ordered}
        for n in extra:
            nk = normalize_path_part(n)
            if nk and nk not in seen:
                seen.add(nk)
                ordered.append(n)
        for name in ordered:
            homes = m["plugin_homes"].get(name.lower(), [])
            pair = None if custom else self.app.replacement_for_plugin(name)
            row = {
                "name": name,
                "custom": custom,
                "homes": homes,
                "is_path": False,
                "locked": (not custom) and name.lower() in VANILLA_MASTERS,
                "pairs": [pair] if pair else [],
                "where": short_path(homes[0], self.app.root_dir) if homes else "-",
                "enabled": True,
                "blocked": False,
                "orphan": False,
                "state": "Active",
                "act": True,
                "pending": False,
                "mtime": self._date_of(homes, dates) if custom else None,
            }
            self._row_state(
                row, m, blocked_set, prepared, full_scope, index_ready, staged
            )
            self.rows[key].append(row)

    def _path_nodes(self, key, paths, custom):
        m = self.app.model
        assert m is not None
        extra_rules = ()
        prepared = []
        if not custom:
            report = baseline_store.validate_rules(
                m["remove_data"],
                paths,
                self.app.root_dir,
                rel=self.app.base_rel_keys(paths),
                index=self.app.base_rule_index(paths),
            )
            self.rule_report = report
            extra_rules = [r["rule"] for r in report if r["stale"]]
            prepared = prepare(m["remove_data"])
        staged = self._staged_keys(key)
        dates = self._custom_dates() if custom else {}
        # Display-only remap overlay (brief 56): the tree shows the new folder
        # for a re-pointed base path. validate_rules above stays on the clean
        # paths so the removeData old rule keeps resolving against the base.
        display_paths = (
            paths if custom
            else base_remap.overlay(paths, m.get("name"), remap=m.get("base_remap"))
        )
        tree = build_display_tree(
            display_paths, self.app.root_dir, custom=custom, extra_rules=extra_rules
        )
        by_key = {}
        for node in flatten(tree):
            node.stale = (not custom) and node.synthetic
            pairs = []
            if not custom:
                for p in node.paths:
                    hit = self.app.replacement_for(p)
                    if hit:
                        pairs.append(hit)
            node.pairs = pairs
            node.replaced = bool(pairs) and len(pairs) == len(node.paths)
            self._node_state(node, m, prepared, custom, staged)
            node.mtime = self._date_of(node.paths, dates) if custom else None
            self.nodes[key].append(node)
            by_key[node.key] = node
        self._overlay_mod_names(key, custom)
        self.pages[key]["by_key"] = by_key
        if not custom:
            self._mark_synthetic_roots(self.nodes[key])

    def _overlay_mod_names(self, key, custom):
        """Display mod names and child labels from the umo cache (brief 61).

        Identity by name, matching by folder. A mod-folder root whose dir is
        cached shows the cache name; its subfolder children are relabeled from
        download_info (child_map: extract_to -> file_name, owner rework 12-13).
        A root with empty download_info (or outside the cache) keeps its
        disk-scan child labels. Search and sort read node.label, so they follow
        the displayed name. A failed query leaves labels as-is. Child folders
        carry no tooltip (owner 12-13).
        """
        from momw_integrator import umo_mods

        tools = getattr(self.app, "tools", None)
        if tools is None:
            return
        pack = "custom" if custom else (self.app.model or {}).get("name", "")
        try:
            index = umo_mods.query(tools.get("umo"), pack)
        except RuntimeError:
            return
        dirmap = index["by_dir"]
        for node in self.nodes[key]:
            if not node.is_root:
                continue
            raw = (node.raw or "").rstrip(os.sep)
            folder = raw.split(os.sep)[-1] if raw else ""
            depth = len(raw.split(os.sep)) if raw else 0
            entry = dirmap.get(folder)
            if entry:
                node.label = entry["name"]
                node.cache_name = True
                cmap = umo_mods.child_map(entry)
                if cmap:
                    self._overlay_children(node, cmap)
            elif custom or depth == 2:
                node.not_in_cache = True

    def _overlay_children(self, root, cmap):
        """Relabel descendants whose on-disk subpath matches an extract_to key.

        Display-only: node.key/raw/paths stay the real folders, so removeData
        staging is unaffected. A descendant with no download_info match keeps
        its folder label.
        """
        base = (root.raw or "").rstrip(os.sep)
        for child in root.walk():
            if child is root:
                continue
            craw = (child.raw or "").rstrip(os.sep)
            sub = os.path.relpath(craw, base).replace(os.sep, "/") if craw else ""
            if sub in cmap:
                child.label = cmap[sub]

    def _mark_synthetic_roots(self, nodes, only=None):
        """A root whose only blocked descendants are stale rules is partly blocked."""
        for node in nodes:
            if not node.is_root or not node.enabled or node.mixed or node.pending:
                continue
            if only is not None and node.key not in only:
                continue
            if any(d.synthetic for d in node.walk() if d is not node):
                node.mixed = True
                node.state = "Partly blocked"

    def _node_colors(self, node):
        """Colour follows the state label, so tint and text cannot disagree."""
        state = node.state
        if state == "Pending":
            return C["pending"], C["row_pending"]
        if state == "Locked":
            return None, None
        if state == "Partly blocked":
            return C["warn"], C["row_warn"]
        if state == "Disabled":
            return C["bad"], C["row_bad"]
        if state in ("Replaced", "Moved"):
            return C["info"], C["row_info"]
        if state == "Missing on disk":
            return C["warn"], C["row_warn"]
        if node.is_root:
            return None, None
        return C["muted"], None

    def _plugin_colors(self, r):
        state = r["state"]
        if state == "Pending":
            return C["pending"], C["row_pending"]
        if state == "Locked":
            return None, None
        if state == "Disabled":
            return C["bad"], C["row_bad"]
        if state in ("Replaced", "Moved"):
            return C["info"], C["row_info"]
        if state in ("Orphan", "Not found on disk"):
            return C["warn"], C["row_warn"]
        return None, None
