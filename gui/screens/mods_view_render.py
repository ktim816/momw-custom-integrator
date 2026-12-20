"""ModsView rendering mixin: tree/list render."""
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gtk, Pango

from gui.date_format import format_date
from gui.strike import MARKER_WIDTH

from gui.screens.mods_view_util import _date_key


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
            date = getattr(node, "date", None)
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
                    format_date(date) if date is not None else "-",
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
        elif sort["key"] == "date":
            roots.sort(
                key=lambda n: _date_key(
                    getattr(n, "date", None), n.label.lower(), n.order, sort["desc"]
                )
            )
        elif key == "custom_paths":
            roots.sort(
                key=lambda n: _date_key(
                    getattr(n, "date", None), n.label.lower(), n.order
                )
            )
        else:
            roots.sort(key=lambda n: n.order)

        tree.freeze_child_notify()
        try:
            store.clear()
            for node in roots:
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
        sort = page["sort"]
        if sort["key"] == "date":
            rows.sort(
                key=lambda pair: _date_key(
                    pair[1].get("date"), pair[1]["name"].lower(), pair[0],
                    sort["desc"],
                )
            )
        elif sort["key"]:
            field = "name" if sort["key"] == "name" else "state"
            rows.sort(key=lambda pair: pair[1][field].lower(), reverse=sort["desc"])
        elif key == "custom_plugins":
            rows.sort(
                key=lambda pair: _date_key(
                    pair[1].get("date"), pair[1]["name"].lower(), pair[0]
                )
            )
        refs = {}
        has_expandable = False
        tree.freeze_child_notify()
        try:
            store.clear()
            for i, r in rows:
                if i not in visible:
                    continue
                fg, bg = self._plugin_colors(r)
                date = r.get("date")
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
                        format_date(date) if date is not None else "-",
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