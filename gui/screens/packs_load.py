"""PacksScreen load mixin: the loader spinner and network/fetch gating."""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from gui.netwatch import OFF_TIP
from gui.widgets import button
from gui.widgets import dim
from gui.widgets import vbox

from gui.screens.packs_tips import CHECK_TIP, RETRY_TIP


class PacksLoad:
    def _ensure_loader(self):
        """Move the whole screen into a Stack: content page and loading page.

        A Stack renders only its visible child, so a later show_all() from goto()
        cannot reveal the content while loading - which is exactly what happened
        with a plain hidden box. Nothing of the screen stays on show: heading,
        hint, cards, index line, separator and the nav row all live on the
        content page.
        """
        if getattr(self, "_loader_stack", None) is not None:
            return self._loader_stack
        children = self.get_children()
        if not children:
            return None
        content = children[0]
        stack = Gtk.Stack()
        stack.set_hexpand(True)
        stack.set_vexpand(True)
        stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.remove(content)
        stack.add_named(content, "content")

        box = vbox(spacing=12)
        box.set_halign(Gtk.Align.CENTER)
        box.set_valign(Gtk.Align.CENTER)
        spin = Gtk.Spinner()
        spin.set_size_request(36, 36)
        spin.set_halign(Gtk.Align.CENTER)
        box.pack_start(spin, False, False, 0)
        note = dim("", wrap=True)
        note.set_halign(Gtk.Align.CENTER)
        box.pack_start(note, False, False, 0)
        retry = button(
            "Retry",
            lambda *_: self.app.refresh_catalog_now(),
            tip=RETRY_TIP,
        )
        retry.set_halign(Gtk.Align.CENTER)
        retry.set_no_show_all(True)
        retry.hide()
        box.pack_start(retry, False, False, 0)
        stack.add_named(box, "loading")

        self.pack_start(stack, True, True, 0)
        stack.show_all()
        stack.set_visible_child_name("content")
        self._loader_stack = stack
        self._loader_spin = spin
        self._loader_note = note
        self._loader_retry = retry
        return stack

    def is_loading(self):
        stack = getattr(self, "_loader_stack", None)
        return bool(stack is not None and stack.get_visible_child_name() == "loading")

    def begin_load(self, text):
        stack = self._ensure_loader()
        if stack is None:
            return
        self._loader_note.set_text(text or "")
        self._loader_retry.hide()
        self._loader_spin.show()
        stack.set_visible_child_name("loading")
        self._loader_spin.start()

    def update_load(self, text):
        if self.is_loading():
            self._loader_note.set_text(text or "")

    def end_load(self):
        stack = getattr(self, "_loader_stack", None)
        if stack is None:
            return
        self._loader_spin.stop()
        self._loader_retry.hide()
        stack.set_visible_child_name("content")

    def fail_load(self, text):
        """Stay on the loading page with a reason and Retry, never empty cards."""
        stack = self._ensure_loader()
        if stack is None:
            return
        self._loader_spin.stop()
        self._loader_spin.hide()
        self._loader_note.set_text(text or "")
        self._loader_retry.show()
        stack.set_visible_child_name("loading")
        self._update_nav()

    def _version_done(self, info=None):
        for badge in self._badges:
            self._apply_badge(badge)
        # A landed pair flips the up-to-date verdict: re-gate the forward slot.
        self._update_nav()
        self._sync_next_mode()
        return False

    def set_check_sensitive(self, enabled):
        """Derive the state instead of latching it.

        _gate_nav(True) from a scan or a model load re-enables every screen, so a
        one-shot disable was undone while the fetch was still running. The action
        stays locked as long as the catalog is busy, whatever else happens.
        A down network locks it too, with the reason in the tooltip.
        """
        busy = bool(getattr(self.app, "_catalog_busy", False))
        net = bool(getattr(self.app, "_net_available", True))
        allowed = bool(enabled) and not busy and net
        tip = CHECK_TIP if net else OFF_TIP
        self.check_btn.set_sensitive(allowed)
        self.check_btn.set_tooltip_text(tip)
        item = getattr(self, "check_item", None)
        if item is not None:
            item.set_sensitive(allowed)
            item.set_tooltip_text(tip)

    def set_network_enabled(self, enabled):
        self.set_check_sensitive(self._nav_enabled)
        retry = getattr(self, "_loader_retry", None)
        if retry is not None:
            retry.set_sensitive(enabled)
            retry.set_tooltip_text(RETRY_TIP if enabled else OFF_TIP)

    def set_nav_enabled(self, enabled):
        self._nav_enabled = enabled
        self.prev_btn.set_sensitive(enabled)
        self.scan_btn.set_sensitive(enabled)
        self.set_check_sensitive(enabled)
        # Busy allowlist (brief 36): Open Config Folder and About only read,
        # never mutate, so they stay usable while a job runs.
        for name in ("config_item", "about_item"):
            item = getattr(self, name, None)
            if item is not None:
                item.set_sensitive(True)
        self._update_nav()

    def begin_fetch(self, text):
        """Progress lives in the header; here only the action locks."""
        self.set_check_sensitive(False)

    def end_fetch(self):
        self.set_check_sensitive(self._nav_enabled)
