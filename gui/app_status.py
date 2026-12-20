"""App status/progress mixin: the statusbar line, pulse and busy state."""
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

BUSY_MSG = "Busy - wait for the current task to finish."


class AppStatus:
    # ---------- progress ----------
    def _queue_status_resize(self):
        """GTK3 does not guarantee the statusbar label re-allocates when a
        sibling's visibility or request changes, so a narrow share can outlive
        its cause and ellipsize a short text until an unrelated resize
        (owner 12-09, measured). One idle pass at the settled geometry keeps
        the label's allocation equal to its current share."""
        if self._status_resize_src is None:
            self._status_resize_src = GLib.idle_add(self._status_resize)

    def _status_resize(self):
        self._status_resize_src = None
        self._status_label.queue_resize()
        return False

    def _status_share_stale(self):
        """The label must render min(natural text width, message area width).
        The first map can allocate it before text/style settle and later passes
        need not revisit it; a focus round-trip heals it (owner 12-09). An empty
        label renders nothing, and GTK gives it 1 px against natural 0, so
        enforcing the equality there would spin the idle resize forever."""
        if not self._status_label.get_text():
            return False
        nat = self._status_label.get_preferred_width()[1]
        share = self._status_label.get_parent().get_allocation().width
        return self._status_label.get_allocation().width != min(nat, share)

    def _on_status_label_alloc(self, *_args):
        if self._status_share_stale():
            self._queue_status_resize()

    def _on_status_alloc(self, *_args):
        if self._status_share_stale():
            self._queue_status_resize()

    def _on_status_focus(self, *_args):
        self._queue_status_resize()

    def _set_progress(self, fraction, text):
        if self._progress_hide is not None:
            GLib.source_remove(self._progress_hide)
            self._progress_hide = None
        self.progress.show()
        if fraction is None:
            # Indeterminate load: pulse until a real fraction or the finish.
            if self._pulse_src is None:
                self._pulse_src = GLib.timeout_add(100, self._pulse_progress)
        else:
            self._stop_pulse()
            self.progress.set_fraction(max(0.0, min(1.0, fraction)))
        if text:
            self.say(text)
            self._progress_header(text)
        self._queue_status_resize()
        return False

    def _progress_header(self, text):
        """Dynamic request text rides BOTH surfaces (owner 12-16 contract):
        the header note beside the spinner mirrors the statusbar line. The
        text is remembered so the finish clears only our own note."""
        self._catalog_say(text)
        self._progress_note_text = text

    def _clear_progress_header(self):
        """Clear the header note only while it still carries our last text:
        a job/catalog that took the surfaces over keeps its own note."""
        label = getattr(self, "bg_label", None)
        mine = getattr(self, "_progress_note_text", "")
        if label is not None and mine and label.get_text() == mine:
            self._catalog_say("")
        self._progress_note_text = ""

    def _pulse_progress(self):
        self.progress.pulse()
        return True

    def _stop_pulse(self):
        if self._pulse_src is not None:
            GLib.source_remove(self._pulse_src)
            self._pulse_src = None

    def _job_note(self, text, fraction=None):
        """One writer for every in-flight load: the centred loader note during
        the first catalog load, plus the header note and the status line with
        the progress bar carrying the same text (owner 12-09; both surfaces
        for every dynamic request text, owner 12-16). fraction None pulses
        for loads whose length is unknown."""
        screen = self.screens.get("packs")
        if screen is not None and screen.is_loading():
            screen.update_load(text)
        self._set_progress(fraction, text)
        return False

    def _catalog_note_free(self):
        """The catalog renders only while no foreground job owns the surfaces.
        Its own engine probe does not count: that probe is part of the job."""
        return not self.is_busy() and not (
            self._openmw_busy and not getattr(self, "_catalog_busy", False)
        )

    def flag_note_free(self):
        """The flag dialog's fetch is background too: it renders on the main
        surfaces only while no foreground job, catalog or engine probe does."""
        return (
            not self.is_busy()
            and not getattr(self, "_catalog_busy", False)
            and not self._openmw_busy
        )

    def _finish_progress(self, text=""):
        # The result line is statusbar-only; the header note of the finished
        # request is cleared (only our own, never a note another job owns).
        self._clear_progress_header()
        self._set_progress(1.0, "")
        if text:
            self.say(text)
        self._progress_hide = GLib.timeout_add(500, self._hide_progress)

    def _gate_nav(self, enabled):
        for screen in self.screens.values():
            screen.set_nav_enabled(enabled)

    # ---------- umo cache query indicator (owner 12-16) ----------

    def umo_query(self, binary, pack, force=False):
        """umo_mods.query with the running indicator in the header/statusbar.

        The observer marks ONLY the actual run (extraction included): a
        session-cache answer launches nothing and stays silent (owner 12-16).
        Every caller runs this off the UI thread (brief 01): dialog builders
        open on umo_mods.cached() and overlay names on resolution, Open in
        Browser queries in a worker. The note renders only while no
        foreground job, catalog or engine probe owns the surfaces (the same
        guard as the flag-catalog fetch). The header spinner rides the busy()
        owner counting, which never gates is_busy().
        """
        from momw_integrator import umo_mods

        return umo_mods.query(
            binary, pack, force=force, observer=self._umo_query_observer
        )

    def _umo_query_observer(self, pack, running):
        GLib.idle_add(self._umo_query_mark, pack, running)

    def _umo_query_mark(self, pack, running):
        packs = getattr(self, "_umo_query_packs", None)
        if packs is None:
            packs = set()
            self._umo_query_packs = packs
        # Per-pack owners (brief 80): the spinner stops only when the LAST
        # pack query ends, never on the first one.
        owner = "umo-query:" + pack
        if running:
            packs.add(pack)
            self.busy(True, owner=owner)
        else:
            packs.discard(pack)
            self.busy(False, owner=owner)
        self._render_umo_note()
        return False

    def _render_umo_note(self):
        """One note for every in-flight query; the last one closes it.

        A suppressed begin (foreground job owns the surfaces) stays silent;
        a suppressed end only drops the ownership, never overwrites the
        job's own line. A still-active baseline note takes the surfaces over
        on the last end (brief 80): the spinner never spins textless while a
        background owner is active.
        """
        packs = getattr(self, "_umo_query_packs", set())
        shown = getattr(self, "_umo_note_shown", False)
        if packs:
            if self.flag_note_free():
                self._job_note(
                    "Reading installed mods: " + ", ".join(sorted(packs)), None
                )
                self._umo_note_shown = True
            return
        if shown:
            self._umo_note_shown = False
            self._clear_progress_header()
            if getattr(self, "_baseline_fetching", None):
                self._render_baseline_note()
            elif self.flag_note_free():
                self._finish_progress("Installed mods loaded.")

    def _render_bg_notes(self):
        """Catalog/engine ownership ended (brief 80): re-render every
        still-active background note through the same guards, so a begin
        suppressed while the surfaces were owned appears as soon as they
        free up. Idle callback: runs after the releasing job's own clears."""
        self._render_umo_note()
        self._render_baseline_note()
        return False
    # ---------- chrome ----------

    def say(self, text):
        """The single status line, free for foreground jobs and step changes.

        Severity output is neutral theme text (owner 12-15): no coloured text
        and no band on the status line; tables and previews keep their tints.
        """
        if getattr(self, "status", None) is None:
            return
        self.status.pop(self.ctx)
        self.status.push(self.ctx, text)
        self._queue_status_resize()

    def busy(self, on, owner="job"):
        """Spinner with owner counting, so concurrent jobs cannot stop it early.

        Existing callers keep the default owner; the catalog passes its own, so a
        scan finishing no longer halts the spinner while a fetch is still running.
        """
        owners = getattr(self, "_spin_owners", None)
        if owners is None:
            owners = set()
            self._spin_owners = owners
        if on:
            owners.add(owner)
        else:
            owners.discard(owner)
        self._busy_cursor(bool(owners))
        spinner = getattr(self, "spinner", None)
        if spinner is None:
            return
        spinner.start() if owners else spinner.stop()

    def _busy_cursor(self, on):
        """"progress", not "watch": the UI stays responsive while busy.
        The terminal dialog is a separate top-level, so its interactive
        input keeps the normal cursor."""
        win = getattr(self, "win", None)
        if win is None:
            return
        window = win.get_window()
        if window is None:
            return
        try:
            cursor = (
                Gdk.Cursor.new_from_name(win.get_display(), "progress")
                if on
                else None
            )
            window.set_cursor(cursor)
        except (TypeError, AttributeError):
            pass

    def _hide_progress(self):
        self._progress_hide = None
        self._stop_pulse()
        self.progress.hide()
        self._queue_status_resize()
        return False

    def on_network_change(self, available):
        """Gate every request button on live connectivity; while the network
        is down the reason rides in the tooltip (GTK3 shows tooltips on
        insensitive widgets). Screens derive their own busy state on top.
        A lost network also aborts the in-flight requests: each job then
        reports its own short failure instead of waiting out its timeouts."""
        from momw_integrator import momw_api

        if available:
            momw_api.reset_abort()
            # A fetch that failed offline retries on reconnect (brief 76).
            self.ensure_baseline()
        else:
            momw_api.abort_requests()
        self._net_available = available
        self.screens["paths"].set_network_enabled(available)
        self.screens["packs"].set_network_enabled(available)

    def _ensure_bg_label(self):
        """Background text beside the header spinner, in a fixed 260px box.

        size_request sets the minimum while max_width_chars keeps the natural
        request far below it, so minimum and natural both resolve to 260 for any
        text. HeaderBar allocates natural width, therefore the left group never
        changes size and neither the spinner nor the centred title can move.
        Ellipsis is applied against the allocated 260px.
        """
        if getattr(self, "bg_label", None) is not None:
            return self.bg_label
        spinner = getattr(self, "spinner", None)
        if spinner is None:
            return None
        parent = spinner.get_parent()
        if parent is None:
            return None
        from gi.repository import Pango

        label = Gtk.Label(xalign=0.0)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_width_chars(0)
        label.set_max_width_chars(1)
        label.set_size_request(280, -1)
        label.get_style_context().add_class("dim-label")
        label.set_no_show_all(True)
        if isinstance(parent, Gtk.HeaderBar):
            parent.pack_start(label)
        elif isinstance(parent, Gtk.Box):
            parent.pack_start(label, False, False, 0)
            parent.reorder_child(label, parent.get_children().index(spinner) + 1)
        else:
            return None
        label.show()
        self.bg_label = label
        return label
