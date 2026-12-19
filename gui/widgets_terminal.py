"""Run-in-terminal dialog with an embedded VTE terminal (owner 12-14).

The command runs inside this window, not in a separate emulator process: the
log stays in view and the user decides the outcome. Continue unlocks only when
the command finishes; Stop (relabeled Cancel once finished) and the window's
close cross stop a running command and close the dialog as not-success.
Stopping never rolls anything back: changes already made stay on disk. One
pinned footprint for every task, sized for the embedded terminal (the old
470x266 notice predates it).
"""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Vte", "2.91")
from gi.repository import Gtk, Pango, Vte

from gui.icons import ICON_BY_LABEL, ICON_GAP, LABEL_PIXELS, button_image
from gui.widgets import button, dim, hbox, set_button_label

TERMINAL_WIDTH = 680
TERMINAL_HEIGHT = 520
# Wrap cap keeps the note's natural width inside the 680 pin (resizable=False
# sizes to natural, so a wider cap would widen the window past the pin).
TERMINAL_LABEL_CHARS = 70


class TerminalProgressDialog(Gtk.Dialog):
    """Modal, fixed, parent-attached dialog whose embedded terminal owns the
    workflow. Input is always enabled (tool prompts need it); the caret never
    blinks. Modal + CENTER_ON_PARENT so the WM dims and glues it to the parent
    (Muffin attach-modal-dialogs). The close cross behaves like Stop/Cancel."""

    def __init__(self, parent, title, note=""):
        super().__init__(title=title, transient_for=parent,
                         modal=True, destroy_with_parent=True)
        self.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        self.set_default_size(TERMINAL_WIDTH, TERMINAL_HEIGHT)
        self.set_resizable(False)
        self.set_size_request(TERMINAL_WIDTH, TERMINAL_HEIGHT)
        self.set_deletable(True)
        # HeaderBar: the task name is the title, a mini spinner sits in the left
        # corner. The close cross behaves like Stop/Cancel (delete-event, wired
        # in connect_reject).
        hb = Gtk.HeaderBar()
        hb.set_title(title)
        hb.set_show_close_button(True)
        self.spinner = Gtk.Spinner()
        self.spinner.set_size_request(16, 16)
        self.spinner.start()
        hb.pack_start(self.spinner)
        self.set_titlebar(hb)
        area = self.get_content_area()
        area.set_spacing(10)
        area.set_border_width(16)
        # no_show_all: show_all() must not resurrect the empty action-area box
        action_box = area.get_children()[0]
        action_box.set_no_show_all(True)
        action_box.hide()
        if note:
            note_label = dim(note, wrap=True)
            note_label.set_max_width_chars(TERMINAL_LABEL_CHARS)
            area.pack_start(note_label, False, False, 0)

        self.terminal = Vte.Terminal()
        self.terminal.set_font(Pango.FontDescription("Monospace 10"))
        self.terminal.set_scrollback_lines(10000)
        # Native VTE colours (no custom palette). Input stays enabled so tool
        # prompts (umo setup, configurator paths) can be answered. The caret is
        # hidden (cursor colour = background) and never blinks, so the log reads
        # cleanly; typing still echoes at a prompt.
        self.terminal.set_cursor_blink_mode(Vte.CursorBlinkMode.OFF)
        self.terminal.set_color_cursor(self.terminal.get_color_background_for_draw())
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_shadow_type(Gtk.ShadowType.IN)
        scroll.add(self.terminal)
        area.pack_start(scroll, True, True, 0)

        self.status = dim("Running… Continue unlocks when the command finishes.", wrap=True)
        self.status.set_max_width_chars(TERMINAL_LABEL_CHARS)
        area.pack_start(self.status, False, False, 0)

        self.accept_btn = button(
            "Continue", tip="Accept the result as success and continue",
            style="suggested-action",
        )
        self.accept_btn.set_sensitive(False)
        # Neutral, not destructive: Stop interrupts but never undoes anything,
        # so a red "danger" colour would overpromise a rollback (owner 12-19).
        self.reject_btn = button(
            "Stop", tip="Stop the command; changes already made stay on disk",
        )
        bar = hbox()
        bar.pack_end(self.accept_btn, False, False, 0)
        bar.pack_end(self.reject_btn, False, False, 0)
        area.pack_end(bar, False, False, 0)

    def set_finished(self, code):
        """The command exited: unlock Continue, show the exit code for review,
        and relabel Stop to Cancel - there is nothing left to stop."""
        self.spinner.stop()
        text = "Finished (exit code %d). Review the log, then Continue or Cancel." % code
        self.status.set_text(text)
        self.accept_btn.set_sensitive(True)
        # Re-icon before the rename: set_image rebuilds the label from the
        # button's label property, discarding an in-place rename (paths.py
        # pattern). The cross keeps its stock 16 px, not the 14 px button size.
        image = button_image(
            self.reject_btn, ICON_BY_LABEL["Cancel"], pixels=LABEL_PIXELS["Cancel"]
        )
        image.set_margin_end(ICON_GAP)
        set_button_label(self.reject_btn, "Cancel")
        self.reject_btn.set_tooltip_text(
            "Dismiss the result as not success; changes stay on disk"
        )

    def connect_accept(self, callback):
        self.accept_btn.connect("clicked", lambda *_: callback())

    def connect_reject(self, callback):
        self.reject_btn.connect("clicked", lambda *_: callback())
        # The close cross is Stop/Cancel: stop the command, close as not-success.
        self.connect("delete-event", lambda *_: (callback(), True)[1])
