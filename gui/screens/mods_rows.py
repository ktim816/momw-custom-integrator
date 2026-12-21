"""ModsScreen row/node builders mixin: states, paths, plugins, overlays, colours."""
import os

from gui.widgets import short_path

from momw_integrator import baseline as baseline_store
from momw_integrator import mlox_sort
from momw_integrator import umo_mods
from momw_integrator.blacklist import prepare
from momw_integrator.blacklist import state_pre
from momw_integrator.display_tree import build_display_tree
from momw_integrator.display_tree import flatten
from momw_integrator.text import norm_key
from momw_integrator.text import normalize_path_part
from momw_integrator.theme import C

from gui.screens.mods_state import VANILLA_MASTERS, scope_inputs


class ModsRows:
    def _umo_date(self, paths, custom):
        """Epoch date of the row's home mod from the umo cache, or None.

        The first cached folder component of any path wins (the same matching
        the browser item uses); a cold cache or an uncached mod dates None and
        the column shows "-". Reads the session index only, never launches umo.
        """
        pack = "custom" if custom else (self.app.model or {}).get("name", "")
        index = umo_mods.cached(pack)
        if not index or not index["by_dir"]:
            return None
        root = (
            os.path.join(self.app.mods_dir or "", "custom")
            if custom
            else self.app.root_dir
        )
        for p in paths:
            rel = os.path.relpath(p, root)
            if rel.startswith(".."):
                continue
            for comp in rel.split(os.sep):
                entry = index["by_dir"].get(comp)
                if entry:
                    return umo_mods.entry_date(entry)
        return None

    def _row_state(
        self, r, m, blocked_set, prepared, full_scope, index_ready, staged=()
    ):
        """Recompute enable/state flags for a plugin row."""
        name = r["name"]
        homes = r["homes"]
        # One membership source with the sort and the Sort result tag (brief 84):
        # the owner's GENERATED overrides, read from the live settings object.
        generated = mlox_sort.is_pinned_tail(
            name, self.app.settings.generative_plugins(),
            self.app.settings.generative_off())
        if r["custom"]:
            r["enabled"] = self.app.custom_enabled(False, name)
            r["blocked"] = not r["enabled"]
            r["orphan"] = index_ready and not homes
            if not r["enabled"]:
                state = "Disabled"
            elif generated:
                state = "Generated"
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
            if r["locked"]:
                state = "Locked"
            elif r["blocked"]:
                state = "Disabled"
            elif r["pairs"]:
                state = "Replaced"
            elif generated:
                state = "Generated"
            elif r["orphan"]:
                state = "Orphan"
            else:
                state = "Active"
        r["pending"] = self._row_pending(r, staged)
        r["state"] = "Pending" if r["pending"] else state
        r["act"] = (not r["locked"]) or (not r["enabled"])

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

    def _plugins(self, key, names, custom, extra=()):
        m = self.app.model
        assert m is not None
        full_scope, index_ready, blocked_set, prepared = scope_inputs(self.app, m)
        staged = self._staged_keys(key)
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
                "date": self._umo_date(homes, custom),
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
        tree = build_display_tree(
            paths, self.app.root_dir, custom=custom, extra_rules=extra_rules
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
            node.date = self._umo_date(node.paths, custom)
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
        the displayed name. The index is warmed off the UI thread (startup
        prefetch + the step-3 reader, owner 12-14); a cold cache leaves labels
        as-is, this never launches umo. Child folders carry no tooltip
        (owner 12-13).
        """
        from momw_integrator import umo_mods

        pack = "custom" if custom else (self.app.model or {}).get("name", "")
        index = umo_mods.cached(pack)
        if index is None:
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
        if state == "Replaced":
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
        if state == "Replaced":
            return C["info"], C["row_info"]
        if state == "Generated":
            return C["warn"], C["row_warn"]
        if state in ("Orphan", "Not found on disk"):
            return C["warn"], C["row_warn"]
        return None, None
