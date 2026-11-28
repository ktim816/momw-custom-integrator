"""Read-only regression gate for New/Existing group fold/unfold.

Must FAIL before the fix (plain text renderers, no marker slot, no fold
state, no arrow handler) and PASS after. Checks alignment and lettering
from the rendered model state on synthetic display-tree nodes and plugin
rows; never reads or writes user state. Requires an X display (GTK).

Run from the project root:
    python3 tools/check_mods_fold.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "gui" / "screens" / "mods_view.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, Gtk, Pango  # noqa: E402

from gui.screens import mods_state  # noqa: E402
from gui.screens.mods_state import (  # noqa: E402
    GROUP_NEW,
    GROUP_OLD,
    GROUP_TITLE,
    L_HEADER,
    L_NAME,
    L_STATE,
    TABS,
    T_HEADER,
    T_NAME,
    T_STATE,
)

GROUP_BY_TITLE = getattr(mods_state, "GROUP_BY_TITLE", {})
from gui.screens.mods_view import ModsView  # noqa: E402
from gui.screens.rule_migration import MARKER_WIDTH  # noqa: E402
from gui.strike import StrikeCellRenderer  # noqa: E402
from momw_integrator.display_tree import build_display_tree, flatten  # noqa: E402
from momw_integrator.text import norm_key  # noqa: E402

FAILURES = []


def check(label, ok):
    print("  %s %s" % ("PASS" if ok else "FAIL", label))
    if not ok:
        FAILURES.append(label)


class Harness(ModsView):
    def __init__(self):
        self.pages = {}
        self.nodes = {key: [] for key, _t in TABS}
        self.rows = {key: [] for key, _t in TABS}
        self.fresh_paths = set()
        self.fresh_plugins = set()
        self.collapsed_groups = set()
        self._toggled = lambda *a: None
        self._click = lambda *a: None


def pump():
    for _ in range(50):
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)


def invoke(screen, name, column, cell, model, it, data):
    func = getattr(screen, name, None)
    if not callable(func):
        return False
    func(column, cell, model, it, data)
    return True


def top_rows(store):
    out = []
    for i in range(store.iter_n_children(None)):
        out.append(store.iter_nth_child(None, i))
    return out


def member_names(store, header_col, name_col):
    return {
        store.get_value(it, name_col)
        for it in top_rows(store)
        if not store.get_value(it, header_col)
    }


def header_iters(store, header_col):
    return [it for it in top_rows(store) if store.get_value(it, header_col)]


def strike_in(column):
    for cell in column.get_cells():
        if isinstance(cell, StrikeCellRenderer):
            return cell
    return None


def main():
    h = Harness()
    paths = [
        "/mods/custom/umo/NewMod/Data Files",
        "/mods/custom/umo/OldMod/Data Files",
        "/mods/custom/umo/OldMod/Light Armor/Data Files",
        "/mods/custom/umo/OldMod/Medium Armor/Data Files",
    ]
    nodes = flatten(build_display_tree(paths, "/mods", custom=True))
    for n in nodes:
        n.enabled = True
        n.mixed = False
        n.state = "Active"
        n.kind = ""
        n.rule = ""
    h.nodes["custom_paths"] = nodes
    h.fresh_paths = {norm_key(paths[0])}
    h.rows["custom_plugins"] = [
        {"name": "new.esp", "state": "Active", "where": "custom", "enabled": True},
        {"name": "old.esp", "state": "Active", "where": "custom", "enabled": True},
    ]
    h.fresh_plugins = {norm_key("new.esp")}

    for key in ("custom_paths", "custom_plugins"):
        h.pages[key] = h._build(key)
        if key == "custom_paths":
            h._render_tree(key, h.pages[key])
        else:
            h._render_list(key, h.pages[key])

    win = Gtk.Window()
    box = Gtk.Box()
    for key in ("custom_paths", "custom_plugins"):
        box.pack_start(h.pages[key]["root"], True, True, 0)
    win.add(box)
    win.set_default_size(900, 400)
    win.show_all()
    pump()

    print("=== marker slot and shared renderer")
    for key, header_col in (("custom_paths", T_HEADER), ("custom_plugins", L_HEADER)):
        page = h.pages[key]
        cells = page["name_col"].get_cells()
        check(
            "%s: one renderer owns the fixed %dpx slot" % (key, MARKER_WIDTH),
            len(cells) == 1
            and isinstance(cells[0], StrikeCellRenderer)
            and cells[0].marker_slot == MARKER_WIDTH,
        )
        if page["is_tree"]:
            check(
                "%s: no native expanders left" % key,
                not page["tree"].get_show_expanders(),
            )
        check(
            "%s: name text uses StrikeCellRenderer" % key,
            strike_in(page["name_col"]) is not None,
        )
        check(
            "%s: state text uses StrikeCellRenderer" % key,
            strike_in(page["state_col"]) is not None,
        )

    print("=== lettering from the model state")
    for key, header_col, name_col, state_col in (
        ("custom_paths", T_HEADER, T_NAME, T_STATE),
        ("custom_plugins", L_HEADER, L_NAME, L_STATE),
    ):
        page = h.pages[key]
        store = page["store"]
        headers = header_iters(store, header_col)
        elements = [it for it in top_rows(store) if not store.get_value(it, header_col)]
        check("%s: group headers rendered" % key, bool(headers) and bool(elements))
        if not (headers and elements):
            continue
        hit, eit = headers[0], elements[0]
        is_tree = page["is_tree"]
        tint_data = (is_tree, page["tree"])
        name_data = (is_tree, page["tree"], key)
        ncell = strike_in(page["name_col"])
        scell = strike_in(page["state_col"])
        ok = ncell is not None and invoke(
            h, "_name_state", page["name_col"], ncell, store, hit, name_data
        )
        check(
            "%s: group name bold, not italic" % key,
            ok and ncell.bold and not ncell.italic
            and ncell.lines == [store.get_value(hit, name_col)],
        )
        ok = ncell is not None and invoke(
            h, "_name_state", page["name_col"], ncell, store, eit, name_data
        )
        check(
            "%s: element name plain" % key,
            ok and not ncell.bold and not ncell.italic,
        )
        ok = scell is not None and invoke(
            h, "_state_state", page["state_col"], scell, store, hit, tint_data
        )
        check(
            "%s: group count italic, not bold" % key,
            ok and scell.italic and not scell.bold
            and scell.lines == [store.get_value(hit, state_col)],
        )
        ok = scell is not None and invoke(
            h, "_state_state", page["state_col"], scell, store, eit, tint_data
        )
        check("%s: element state plain" % key, ok and not scell.italic and not scell.bold)
        ok = ncell is not None and invoke(
            h, "_name_state", page["name_col"], ncell, store, hit, name_data
        )
        check(
            "%s: group row carries an arrow in the slot" % key,
            ok and ncell.marker is not None,
        )
        ok = ncell is not None and invoke(
            h, "_name_state", page["name_col"], ncell, store, eit, name_data
        )
        check(
            "%s: element row keeps the slot empty" % key,
            ok and ncell.marker is None,
        )
        area_h = page["tree"].get_cell_area(store.get_path(hit), page["name_col"])
        area_e = page["tree"].get_cell_area(store.get_path(eit), page["name_col"])
        check(
            "%s: group and element text share one x" % key,
            area_h.x == area_e.x,
        )

    print("=== italic reaches the Pango layout")
    probe = StrikeCellRenderer()
    tree_widget = h.pages["custom_paths"]["tree"]
    probe.italic = True
    desc = probe._layout(tree_widget, "1 mods", -1).get_font_description()
    check(
        "italic attribute styles the layout",
        desc is not None and desc.get_style() == Pango.Style.ITALIC,
    )
    probe.italic = False
    probe.bold = True
    desc = probe._layout(tree_widget, "New mods", -1).get_font_description()
    check(
        "bold attribute weights the layout",
        desc is not None and desc.get_weight() == Pango.Weight.BOLD,
    )

    print("=== fold/unfold keeps membership and count")
    check("fold state lives on the screen state", hasattr(h, "collapsed_groups"))
    for key, header_col, name_col, render in (
        ("custom_paths", T_HEADER, T_NAME, h._render_tree),
        ("custom_plugins", L_HEADER, L_NAME, h._render_list),
    ):
        page = h.pages[key]
        store = page["store"]
        before = member_names(store, header_col, name_col)
        h.collapsed_groups.add((key, GROUP_NEW))
        render(key, page)
        headers = header_iters(store, header_col)
        titles = [store.get_value(it, name_col) for it in headers]
        check(
            "%s: collapsed group hides only its members" % key,
            member_names(store, header_col, name_col) == before - {"NewMod", "new.esp"},
        )
        check(
            "%s: both headers survive the fold" % key,
            GROUP_TITLE[GROUP_NEW] in titles and GROUP_TITLE[GROUP_OLD] in titles,
        )
        new_header = next(
            (it for it in headers if store.get_value(it, name_col) == GROUP_TITLE[GROUP_NEW]),
            None,
        )
        check(
            "%s: collapsed group keeps its count" % key,
            new_header is not None
            and store.get_value(new_header, T_STATE if key == "custom_paths" else L_STATE)
            == "1 mods",
        )
        h.collapsed_groups.discard((key, GROUP_NEW))
        render(key, page)
        check(
            "%s: unfold restores the exact membership" % key,
            member_names(store, header_col, name_col) == before,
        )

    print("=== arrow click handler")
    from gui.screens.mods import ModsScreen

    check("ModsScreen exposes the fold click handler", callable(getattr(ModsScreen, "_fold_click", None)))
    check("group titles map back to group keys", GROUP_BY_TITLE.get(GROUP_TITLE[GROUP_NEW]) == GROUP_NEW)

    print("=== slot clicks fold folder and group")
    from types import SimpleNamespace

    h.nb = SimpleNamespace(get_current_page=lambda: -1)
    h._fold_last = None
    h._fold_last_time = 0
    page = h.pages["custom_paths"]
    tree, store = page["tree"], page["store"]

    def slot_event(it):
        path = store.get_path(it)
        area = tree.get_cell_area(path, page["name_col"])
        # Button presses arrive in bin-window coordinates, like get_path_at_pos.
        return path, SimpleNamespace(
            button=1,
            type=Gdk.EventType.BUTTON_PRESS,
            time=1000,
            x=area.x + 4,
            y=area.y + area.height // 2,
        )

    folder = next(
        it
        for it in top_rows(store)
        if not store.get_value(it, T_HEADER) and store.iter_has_child(it)
    )
    path, ev = slot_event(folder)
    before = tree.row_expanded(path)
    ok = ModsScreen._fold_click(h, tree, ev, "custom_paths")
    check("folder slot click toggles expansion", ok and tree.row_expanded(path) != before)
    hit = header_iters(store, T_HEADER)[0]
    path, ev = slot_event(hit)
    mark = ("custom_paths", GROUP_NEW)
    before = mark in h.collapsed_groups
    ok = ModsScreen._fold_click(h, tree, ev, "custom_paths")
    check("group slot click toggles fold", ok and (mark in h.collapsed_groups) != before)

    if FAILURES:
        print("%d failure(s)" % len(FAILURES))
        return 1
    print("all mods-fold checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
