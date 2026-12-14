"""Shared context-menu helpers for the step-3 tables (brief 01 B).

Split out of gui/screens/mods.py so the handler mixins import them
without a cycle.
"""

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from gui.widgets import menu_item


def path_at_event(tree, event):
    # Button/motion events arrive on the bin window: x/y are already bin
    # coordinates; converting them would apply the scroll offset twice.
    return tree.get_path_at_pos(int(event.x), int(event.y))


def _menu_item(menu, text, cb, sensitive=True, tip=None):
    menu.append(menu_item(text, lambda *_: cb(), tip=tip, sensitive=sensitive))


def _popup_menu(menu, sel, event):
    """The shared context-menu tail: selection commands, then popup."""
    menu.append(Gtk.SeparatorMenuItem())
    _menu_item(menu, "Select all", lambda: sel.select_all())
    _menu_item(menu, "Clear selection", lambda: sel.unselect_all())
    menu.show_all()
    menu.popup_at_pointer(event)

