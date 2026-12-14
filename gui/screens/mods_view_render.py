"""ModsView rendering mixin: tree/list render and group skin."""
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gtk, Pango

from gui.screens.mods_state import GROUP_NEW
from gui.screens.mods_state import GROUP_TITLE
from gui.screens.rule_migration import MARKER_WIDTH

from momw_integrator.theme import C
from momw_integrator.theme import mix

from gui.screens.mods_view_util import _mtime_key, _rgba_hex


class ModsViewRender:
    def _render_tree(self, key, page):
        tree = page["tree"]
        store = page["store"]
        scroll = tree.get_vadjustment().get_value()
        expanded = []
        tree.map_expanded_rows(
            lambda _t, path, acc: acc.append(path.to_string()), expanded
        )
        first_render = not page.get("rendered")

        nodes = self.nodes.get(key, [])
        refs = {}
        if not nodes:
            tree.freeze_child_notify()
            try:
                store.clear()
            finally:
                tree.thaw_child_notify()
            page["row_refs"] = refs
            page["has_expandable"] = False
            tree.set_level_indentation(0)
            page["rendered"] = True
            return 0
        keep = self._visible_keys(key, page)
        skin_fg, band_new, band_old = self._group_skin(page)
        shown = 0
        first_real = []
        has_expandable = False
        has_hierarchy = False

        def emit(node, parent_iter):
            nonlocal shown, has_expandable, has_hierarchy
            if node.key not in keep:
                return
            fg, bg = self._node_colors(node)
            weight = Pango.Weight.BOLD if node.is_root else Pango.Weight.NORMAL
            it = store.append(
                parent_iter,
                [
                    node.label,
                    weight,
                    node.enabled,
                    node.mixed,
                    node.state,
                    fg,
                    bg,
                    node.key,
                    node.raw,
                    node.kind or "",
                    node.is_root,
                    not getattr(node, "locked", False),
                    True,
                    0.0,
                    False,
                ],
            )
            refs[node.key] = Gtk.TreeRowReference.new(store, store.get_path(it))
            shown += 1
            if parent_iter is None and not first_real:
                first_real.append(store.get_path(it).to_string())
            for child in sorted(node.children.values(), key=lambda n: n.order):
                emit(child, it)
            if store.iter_has_child(it):
                has_hierarchy = True
                has_expandable = True

        roots = [n for n in nodes if n.is_root]
        sort = page["sort"]
        if sort["key"] == "name":
            roots.sort(key=lambda n: n.label.lower(), reverse=sort["desc"])
        elif sort["key"] == "state":
            roots.sort(key=lambda n: n.state.lower(), reverse=sort["desc"])
        elif key == "custom_paths":
            roots.sort(
                key=lambda n: _mtime_key(
                    getattr(n, "mtime", None), n.label.lower(), n.order
                )
            )
        else:
            roots.sort(key=lambda n: n.order)
        grouped = bool(self.fresh_paths) and key == "custom_paths"
        if grouped:
            roots.sort(key=lambda n: 0 if self._group_of(key, n) == GROUP_NEW else 1)

        tree.freeze_child_notify()
        try:
            store.clear()
            group = None
            for node in roots:
                want = self._group_of(key, node) if grouped else None
                if grouped and want is not None and want != group:
                    group = want
                    total = sum(1 for n in roots if self._group_of(key, n) == want)
                    band = band_new if want == GROUP_NEW else band_old
                    store.append(
                        None,
                        [
                            GROUP_TITLE[want],
                            Pango.Weight.BOLD,
                            False,
                            False,
                            "%d mods" % total,
                            skin_fg,
                            band,
                            "",
                            "",
                            "",
                            True,
                            False,
                            False,
                            0.0,
                            True,
                        ],
                    )
                    has_expandable = True
                if (key, want) in self.collapsed_groups:
                    continue
                emit(node, None)
            for text in expanded:
                tree.expand_row(Gtk.TreePath.new_from_string(text), False)
            if not expanded and first_render and first_real:
                tree.expand_row(Gtk.TreePath.new_from_string(first_real[0]), False)
        finally:
            tree.thaw_child_notify()
        page["row_refs"] = refs
        page["has_expandable"] = has_expandable
        tree.set_level_indentation(MARKER_WIDTH if has_hierarchy else 0)
        page["rendered"] = True
        self._restore_view(tree, scroll)
        return shown

    def _render_list(self, key, page):
        tree = page["tree"]
        store = page["store"]
        scroll = tree.get_vadjustment().get_value()
        visible = self._visible_indices(key, page)
        rows = list(enumerate(self.rows.get(key, [])))
        grouped = bool(self.fresh_plugins) and key == "custom_plugins"
        sort = page["sort"]
        if sort["key"]:
            field = "name" if sort["key"] == "name" else "state"
            rows.sort(key=lambda pair: pair[1][field].lower(), reverse=sort["desc"])
        elif key == "custom_plugins":
            rows.sort(
                key=lambda pair: _mtime_key(
                    pair[1].get("mtime"), pair[1]["name"].lower(), pair[0]
                )
            )
        if grouped:
            rows.sort(
                key=lambda pair: 0 if self._group_of(key, pair[1]) == GROUP_NEW else 1
            )
        skin_fg, band_new, band_old = self._group_skin(page)
        refs = {}
        has_expandable = False
        tree.freeze_child_notify()
        try:
            store.clear()
            group = None
            for i, r in rows:
                want = self._group_of(key, r) if grouped else None
                if grouped and want is not None and want != group:
                    group = want
                    total = sum(1 for _i, x in rows if self._group_of(key, x) == want)
                    band = band_new if want == GROUP_NEW else band_old
                    store.append(
                        [
                            False,
                            GROUP_TITLE[want],
                            "%d mods" % total,
                            skin_fg,
                            band,
                            -1,
                            False,
                            False,
                            False,
                            0.0,
                            True,
                        ]
                    )
                    has_expandable = True
                if (key, want) in self.collapsed_groups:
                    continue
                if i not in visible:
                    continue
                fg, bg = self._plugin_colors(r)
                it = store.append(
                    [
                        r["enabled"],
                        r["name"],
                        r["state"],
                        fg,
                        bg,
                        i,
                        r.get("act", True),
                        False,
                        True,
                        0.0,
                        False,
                    ]
                )
                refs[i] = Gtk.TreeRowReference.new(store, store.get_path(it))
        finally:
            tree.thaw_child_notify()
        page["row_refs"] = refs
        page["has_expandable"] = has_expandable
        page["rendered"] = True
        self._restore_view(tree, scroll)
        return len(refs)

    def _group_skin(self, page):
        """Group band and text derived from the live system theme.

        Cell renderers cannot use CSS, so the band mixes the theme's own base
        and foreground; the New group borrows the selection hue so it still
        reads as the fresh batch.
        """
        tree = page.get("tree")
        if tree is None:
            return (C["muted"], C["card_hover"], C["card_hover"])
        ctx = tree.get_style_context()
        base = ctx.lookup_color("theme_base_color")[1]
        fore = ctx.lookup_color("theme_fg_color")[1]
        sel = ctx.lookup_color("theme_selected_bg_color")[1]
        plain = mix(base, fore, 0.07)
        fresh = mix(base, sel, 0.16)
        label = mix(fore, base, 0.28)
        return (_rgba_hex(label), _rgba_hex(fresh), _rgba_hex(plain))
