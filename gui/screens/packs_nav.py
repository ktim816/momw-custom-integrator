"""PacksScreen nav mixin: OpenMW bar, Next/Retry mode and row selection."""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from gui.icons import decorate
from gui.widgets import step_tip

from momw_integrator import baseline
from momw_integrator import momw_api

from gui.screens.packs_tips import BASELINE_RETRY_TIP, VERSION_DEBT_TIP, openmw_block_tip, openmw_pending_tip, source_name, unknown_reason


class PacksNav:
    def _hook_next_mode(self):
        """Follow selection and sensitivity without touching the existing handlers.

        The extra row-selected handler is connected after the screen's own, so it
        runs once the selection has already been recorded. notify::sensitive is
        used as the completion signal: nav is re-enabled at the end of every busy
        operation, which is exactly when a baseline fetch may have landed.
        no-show-all keeps a later window-wide show_all from showing the button
        before the first sync.
        """
        if getattr(self, "_next_mode_hooked", False):
            return
        self.next_btn.set_no_show_all(True)
        self.listbox.connect("row-selected", lambda *_: self._sync_next_mode())
        self.next_btn.connect("notify::sensitive", lambda *_: self._sync_next_mode())
        self._next_mode_hooked = True

    def _next_clicked(self, *_):
        """One slot, two actions (owner 12-20): the Retry face re-runs the
        fetch, the Next face advances to step 3."""
        if getattr(self, "_next_retry", False):
            self.app.ensure_baseline(force=True)
        else:
            self.app.goto("mods")

    def refresh_rebuild_state(self):
        """Public re-check, for the app to call after a disk change lands."""
        self._update_nav()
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
        note carries "Checking OpenMW version…". failed = a settled check
        produced no number: closable yellow WARNING with the reason. block =
        confident installed < required: red ERROR with Check again. ok = no
        bar. The veto re-gates navigation HERE, above the baseline gate.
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
                    "Checked binary: %s" % path if path else None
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
                    parts.append("Checked binary: %s" % path)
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
        """Retry takes the Next slot when the baseline fetch failed (owner 12-20).

        Brief 76: the rebuild debt never swaps Next away - it lives as the
        step-3 Rebuild chip. The slot keeps one button at all times: Next,
        visible and grey while the baseline is absent or a fetch is in
        flight; a recorded fetch error turns the same button into Retry,
        which re-runs the fetch the automatic triggers use.
        """
        # no_show_all keeps the window-wide show_all off the nav button;
        # the slot is never empty now, so it is always shown here.
        self.next_btn.show()
        name = self.selected
        selectable = bool(name) and self.installed.get(name)
        error = (
            getattr(self.app, "_baseline_error", {}).get(name)
            if selectable
            else None
        )
        fetching = name in getattr(self.app, "_baseline_fetching", set())
        retry = bool(error) and not fetching
        if retry != getattr(self, "_next_retry", False):
            self._next_retry = retry
            # set_label rebuilds the child so decorate resolves the icon,
            # gap and side from the NEW face. The nav row sits outside any
            # scrolled window, so the 12-13 blank-expose caveat behind
            # set_button_label does not apply here.
            self.next_btn.set_label("Retry" if retry else "Next")
            decorate(self.next_btn)
            # set_label keeps the old image side; Next trails its arrow,
            # Retry leads with the refresh glyph.
            self.next_btn.set_image_position(
                Gtk.PositionType.LEFT if retry else Gtk.PositionType.RIGHT
            )
        if retry:
            # Engine/version reasons outrank the fetch retry tip (contract
            # priority engine -> version -> baseline); _update_nav owns them.
            if not getattr(self, "_nav_veto_tip", False):
                self.next_btn.set_tooltip_text(BASELINE_RETRY_TIP % error)
            self.next_btn.set_sensitive(
                bool(getattr(self.app, "_net_available", True))
            )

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
        # Brief 76: Next opens only with the active (pack, site) baseline on
        # disk; the rebuild debt never blocks it. Reason priority: engine
        # veto, then version, then baseline.
        baselined = ok and baseline.load(self.selected) is not None
        self.next_btn.set_sensitive(
            self._nav_enabled and ok and not blocked and verdict == "clean"
            and baselined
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
        elif ok and not baselined:
            name = self.selected
            if name in getattr(self.app, "_baseline_fetching", set()):
                tip = "Fetching the baseline for %s…" % name
            else:
                err = getattr(self.app, "_baseline_error", {}).get(name)
                if err:
                    tip = "Baseline fetch failed: %s" % err
                else:
                    tip = "No baseline for %s on this site yet." % name
        self._nav_veto_tip = blocked or (ok and verdict != "clean")
        self.next_btn.set_tooltip_text(tip)

    def set_index_status(self, text):
        self.index_info.set_text(text)
