"""PacksScreen nav mixin: OpenMW bar, Next/Rebuild mode and row selection."""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from gui.widgets import button
from gui.widgets import step_tip

from momw_integrator import momw_api

from gui.screens.packs_tips import REBUILD_TIP, SYNC_SUFFIX, VERSION_DEBT_TIP, openmw_block_tip, openmw_pending_tip, source_name, unknown_reason


class PacksNav:
    def _hook_next_mode(self):
        """Follow selection and sensitivity without touching the existing handlers.

        The extra row-selected handler is connected after the screen's own, so it
        runs once the selection has already been recorded. notify::sensitive is
        used as the completion signal: nav is re-enabled at the end of every busy
        operation, which is exactly when the rebuild debt may have been cleared.
        no-show-all keeps a later window-wide show_all from showing both buttons.
        """
        if getattr(self, "_next_mode_hooked", False):
            return
        if self._ensure_rebuild_btn() is None:
            return
        self.next_btn.set_no_show_all(True)
        self.listbox.connect("row-selected", lambda *_: self._sync_next_mode())
        self.next_btn.connect("notify::sensitive", lambda *_: self._sync_next_mode())
        self._next_mode_hooked = True

    def _ensure_rebuild_btn(self):
        """Sibling of Next, shown in its place when a rebuild is owed.

        The action is the same call the flags modal drives; the baseline pass
        adds --no-customizations to the chosen flag set.
        """
        if getattr(self, "rebuild_btn", None) is not None:
            return self.rebuild_btn
        parent = self.next_btn.get_parent()
        if not isinstance(parent, Gtk.Box):
            return None
        btn = button(
            "Refresh Baseline",
            lambda *_: self.app.refresh_baseline(self.app.current_list()),
            tip=REBUILD_TIP,
            style="suggested-action",
        )
        btn.set_no_show_all(True)
        parent.pack_start(btn, False, False, 0)
        parent.reorder_child(btn, parent.get_children().index(self.next_btn) + 1)
        self.rebuild_btn = btn
        return btn

    def refresh_rebuild_state(self):
        """Public re-check, for the app to call after a disk change lands."""
        self._sync_next_mode()

    def _openmw_bar_no_anim(self):
        """Kill the Revealer slide: show/hide churn left transient double frames.

        The bar appears and disappears instantly; only the message-type box
        paints, never an intermediate transition frame.
        """
        for child in self.openmw_bar.get_children():
            if isinstance(child, Gtk.Revealer):
                child.set_transition_type(Gtk.RevealerTransitionType.NONE)
                child.set_transition_duration(0)

    def refresh_openmw_bar(self):
        """Four-state engine gate (brief 24): pending lives in the header note.

        pending = a check is in flight or not requested yet: NO bar at all, the
        note carries "Checking OpenMW version...". failed = a settled check
        produced no number: closable yellow WARNING with the reason. block =
        confident installed < required: red ERROR with Check again. ok = no
        bar. The veto re-gates navigation HERE, above the debt swap.
        """
        app = self.app
        gate = app.openmw_gate()
        probe = getattr(app, "_openmw_probe", None)
        req = momw_api.required_version()
        dismissed = (
            gate == "failed"
            and bool(req)
            and getattr(app, "_openmw_dismissed", None) == req
        )
        self._openmw_bar_no_anim()
        if gate in ("ok", "pending") or dismissed:
            self.openmw_bar.hide()
        else:
            if gate == "block":
                inst = (probe or {}).get("version")
                self.openmw_bar.set_message_type(Gtk.MessageType.ERROR)
                self.openmw_bar_label.set_text(
                    "MOMW now requires OpenMW %s, found %d.%d. Update OpenMW, "
                    "then check again." % (req, inst[0], inst[1])
                )
                path = (probe or {}).get("path") or ""
                self.openmw_bar.set_tooltip_text(
                    "Measured binary: %s" % path if path else None
                )
                self.openmw_bar.set_show_close_button(False)
            else:
                self.openmw_bar.set_message_type(Gtk.MessageType.WARNING)
                if req:
                    text = (
                        "MOMW now requires OpenMW %s, but the installed version "
                        "could not be determined." % req
                    )
                else:
                    text = (
                        "Could not determine the OpenMW version required by the "
                        "%s source." % source_name(app)
                    )
                self.openmw_bar_label.set_text(text)
                parts = []
                err = (probe or {}).get("error")
                if err:
                    parts.append(err)
                raw = (probe or {}).get("raw")
                if raw:
                    parts.append("Raw output:\n%s" % raw)
                path = (probe or {}).get("path")
                if path:
                    parts.append("Measured binary: %s" % path)
                self.openmw_bar.set_tooltip_text("\n".join(parts) or None)
                self.openmw_bar.set_show_close_button(True)
            # no_show_all: show_all() would skip the bar, show it explicitly.
            self.openmw_bar.show()
            self.openmw_bar_label.show()
            self.openmw_check.set_visible(gate == "block")
        self._update_nav()
        self._sync_next_mode()

    def _openmw_bar_response(self, bar, response):
        if response == Gtk.ResponseType.CLOSE:
            self.app.dismiss_openmw_warning()
            bar.hide()
        elif response == 1:
            self.app.check_openmw_again()

    def _sync_next_mode(self):
        """Swap Next for Refresh Baseline while a rebuild is owed and unsucceeded.

        Only one of the two occupies the navigation slot. Brief 05: only a clean
        success marks the debt attempted (app._after_baseline) and returns Next;
        a failed, cancelled or interrupted run reopens the debt unattempted
        (freshness.reopen via on_bad), so Refresh Baseline stays in place of Next
        until a run actually succeeds. The button persists across restarts, so
        the obligation cannot be forgotten.
        """
        from momw_integrator import baseline, freshness

        btn = self._ensure_rebuild_btn()
        if btn is None:
            return
        name = self.selected
        session = self.app.session
        selectable = bool(name) and self.installed.get(name)
        # A missing baseline means the pack's configuredness is unknown: that is
        # a debt, not freshness (brief 21). Absence of state never opens Next.
        owed = selectable and (
            freshness.tracker().is_pending(name) or baseline.load(name) is None
        )
        unsynced = (
            selectable
            and name == session.active_list
            and not session.sync_status().in_sync
        )
        # The swap appears only when Refresh Baseline is actually runnable:
        # a grey substituted action in the forward slot is a dead end. Under
        # the engine veto or a version debt/UNKNOWN the slot keeps a grey Next
        # whose tooltip names the acting reason (veto first, then version).
        gate = self.app.openmw_gate()
        runnable = gate not in ("block", "pending") and (
            momw_api.version_verdict(self.app.current_list()) == "clean"
        )
        btn.set_sensitive(self.next_btn.get_sensitive())
        if (owed or unsynced) and runnable:
            btn.set_tooltip_text(REBUILD_TIP + (SYNC_SUFFIX if unsynced and not owed else ""))
            self.next_btn.hide()
            btn.show()
        else:
            btn.hide()
            self.next_btn.show()

    def _row_selected(self, _listbox, row):
        if self._updating:
            return
        name = getattr(row, "ml_name", "") if row is not None else ""
        self.selected = name if self.installed.get(name) else ""
        self._restyle()
        if self.selected:
            self.app.select_pack(self.selected)
        self._update_nav()

    def select(self, name):
        """Select a card programmatically, if it is installed."""
        entry = self.rows_by_name.get(name)
        if entry and self.installed.get(name):
            self.listbox.select_row(entry[0])

    def _update_nav(self):
        ok = bool(self.selected and self.installed.get(self.selected))
        gate = self.app.openmw_gate()
        blocked = gate in ("block", "pending")
        verdict = momw_api.version_verdict(self.app.current_list())
        self.next_btn.set_sensitive(
            self._nav_enabled and ok and not blocked and verdict == "clean"
        )
        tip = step_tip(2) if ok else step_tip(2) + " - select an installed mod pack first"
        if gate == "block":
            tip = openmw_block_tip(self.app)
        elif gate == "pending":
            tip = openmw_pending_tip(self.app)
        elif ok and verdict == "debt":
            tip = VERSION_DEBT_TIP
        elif ok and verdict == "unknown":
            tip = unknown_reason(self.app, self.app.current_list())
        self.next_btn.set_tooltip_text(tip)

    def set_index_status(self, text):
        self.index_info.set_text(text)
