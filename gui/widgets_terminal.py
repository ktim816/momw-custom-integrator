"""Run-in-terminal progress dialog (one pinned footprint, brief 58).

Split out of gui/widgets.py (brief 01 B).
"""

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from gui.widgets import bold, button, dim, hbox

# Run in terminal: one pinned footprint for every task, measured from Refresh
# Baseline (brief 58). The wrap cap keeps the labels' natural width inside it.
TERMINAL_WIDTH = 470
TERMINAL_HEIGHT = 266
TERMINAL_LABEL_CHARS = 54


class TerminalProgressDialog(Gtk.Dialog):
    """Non-modal notice shown while an external terminal owns the workflow."""

    def __init__(self, parent, title, note=""):
        super().__init__(title="Running in terminal", transient_for=parent, modal=False)
        # One pinned footprint for every task (brief 58). resizable=False sizes
        # to the content's NATURAL request, so the wrap cap below keeps the
        # natural width inside the pin instead of widening the window.
        self.set_default_size(TERMINAL_WIDTH, TERMINAL_HEIGHT)
        self.set_resizable(False)
        self.set_size_request(TERMINAL_WIDTH, TERMINAL_HEIGHT)
        self.set_deletable(False)
        # The notice must not steal focus from the terminal it announces: under
        # focus-stealing prevention a focused dialog makes the asynchronously
        # mapped terminal open behind it (brief 21).
        self.set_focus_on_map(False)
        area = self.get_content_area()
        area.set_spacing(10)
        area.set_border_width(16)
        # no_show_all: show_all() must not resurrect the empty action-area box
        action_box = area.get_children()[0]
        action_box.set_no_show_all(True)
        action_box.hide()
        row = hbox(spacing=10)
        spinner = Gtk.Spinner()
        spinner.start()
        row.pack_start(spinner, False, False, 0)
        row.pack_start(bold(title), True, True, 0)
        area.pack_start(row, False, False, 0)
        body = dim(
            "The command runs in your own terminal window and closes automatically "
            "on success. On failure the window stays open so you can read the log.",
            wrap=True,
        )
        body.set_max_width_chars(TERMINAL_LABEL_CHARS)
        area.pack_start(body, False, False, 0)
        if note:
            note_label = dim(note, wrap=True)
            note_label.set_max_width_chars(TERMINAL_LABEL_CHARS)
            area.pack_start(note_label, False, False, 0)
        self.cancel_btn = button(
            "Cancel", tip="Stop waiting and terminate the running command"
        )
        bar = hbox()
        bar.pack_end(self.cancel_btn, False, False, 0)
        area.pack_end(bar, False, False, 0)

    def connect_cancel(self, callback):
        self.cancel_btn.connect("clicked", lambda *_: callback())
