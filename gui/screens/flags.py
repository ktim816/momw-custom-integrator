"""Flag dialogs shown right before running umo or momw-configurator.

Flags are read from the tool's local --help ONCE per process (brief 61 owner
rework 12-13): the first open runs it, the result is session-cached until
restart, and there is no refresh button. A successful read also persists
against the binary's identity (owner 12-14), so a warm app start renders from
disk with no --help run and no spinner. The grid shows the app's usage
whitelist (settings owns the constants), long options only. A shown flag with no
upstream help stays visible but disabled.
"""

import os
import threading

import gi

gi.require_version("Pango", "1.0")
from gi.repository import GLib, Gtk

from gui.screens.flags_folders import _FolderPicker
from gui.widgets import SEPARATOR_GAP, bold, button, dim, loading_column, vbox
from momw_integrator import (
    baseline,
    custom_scan,
    display_tree,
    momw_api,
    tool_flags,
    umo_mods,
)
from momw_integrator.settings import (
    DEFAULT_FLAGS,
    REFRESH_LOCKED_FLAGS,
    UMO_DEFAULT_FLAGS,
    UMO_DEFAULT_VALUES,
)

_TOOL_LABELS = {"umo": "umo", "configurator": "momw-configurator"}
_RETRY_TIP = "Retry reading the tool binary"
# Lock reasons live in the switch tooltip, never in the description (owner
# 12-19): the description is always the upstream --help text verbatim.
_LIST_SOURCE_TIP = "Controlled by List Source"
_BASELINE_PIN_TIP = (
    "Always on for Refresh Baseline: the clean capture ignores customizations"
)
_BASELINE_LOCK_TIP = (
    "Always on for Refresh Baseline: the clean capture skips this processing step"
)

# Presentation only (brief 33, owner-approved usefulness order): these lists
# rank the known keys; unknown upstream keys follow in upstream order.
# Membership is the app's usage whitelist (tool_flags.shown_flags), so a ranked
# key outside the whitelist simply never appears.
CONFIGURATOR_FLAG_ORDER = (
    "verbose", "run-validator", "run-navmeshtool", "no-delta-plugin",
    "no-lightfixes", "no-gocoverify", "no-settings-cfg", "no-shaders-yaml",
    "enlightened-flames", "skip-enlightened-flames", "only-tools", "dev",
    "no-umo", "beta",
)
UMO_FLAG_ORDER = (
    "verbose", "sync", "no-notifications", "nexus-premium", "no-nexus-premium",
    "download-only", "skip-momw", "no-presynced", "use-dev-mods",
    "keep-nexus-cache", "no-gui", "beta", "enable-cleanup",
    "enable-postprocessing",
)
UMO_VALUE_ORDER = (
    "threads", "limit-speed", "subset", "skip", "skip-tags", "momw-url",
)

# Value options that take comma-separated mod folder names and offer
# case-insensitive folder completion (owner 12-13).
_FOLDER_VALUES = ("subset", "skip")


def _order_flags(names, order, locked):
    """Three-key sort: locked first (ordinary rows, no separate section),
    the usefulness list within each group, unknown keys last in upstream
    order. Never drops a key."""
    rank = {k: i for i, k in enumerate(order)}
    upstream = {k: i for i, k in enumerate(names)}
    return sorted(
        names,
        key=lambda k: (k not in locked, rank.get(k, len(rank)), upstream[k]),
    )


class _SwitchDialog(Gtk.Dialog):
    def __init__(self, app, pack, title, hint, run_label="Run"):
        super().__init__(title=title + " - " + pack, transient_for=app.win, modal=True)
        self.app, self.pack = app, pack
        self.set_default_size(470, 540)
        close = self.add_button("Close", Gtk.ResponseType.CLOSE)
        close.set_tooltip_text("Keep the flag changes but run nothing")
        self._run_btn = self.add_button(run_label, Gtk.ResponseType.OK)
        self._run_btn.get_style_context().add_class("suggested-action")
        self._run_btn.set_tooltip_text("Run the command below in your own terminal")
        self._updating = False
        self._filled = False
        self._pending = False
        self.body = vbox(spacing=10)

        # Window header: the close cross right (brief 61 owner rework removed the
        # refresh icon - flags read once per process, no refresh button).
        hb = Gtk.HeaderBar()
        hb.set_show_close_button(True)
        hb.set_title(title)
        hb.set_subtitle(pack)
        self.set_titlebar(hb)

        area = self.get_content_area()
        area.set_spacing(8)
        area.set_border_width(14)
        area.pack_start(dim(hint, wrap=True), False, False, 0)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_shadow_type(Gtk.ShadowType.NONE)
        sw.set_vexpand(True)
        sw.add(self.body)
        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self._stack.add_named(sw, "content")
        loading, self._spin, self._note = loading_column()
        self._retry = button(
            "Retry", self._on_retry, tip=_RETRY_TIP
        )
        self._retry.set_halign(Gtk.Align.CENTER)
        self._retry.set_no_show_all(True)
        self._retry.hide()
        loading.pack_start(self._retry, False, False, 0)
        self._stack.add_named(loading, "loading")
        # GtkStack ignores a visible-child name while the child is unshown;
        # show the pages first (the dialog itself is not on screen yet).
        self._stack.show_all()
        self._stack.set_visible_child_name("content")
        area.pack_start(self._stack, True, True, 0)
        self._reset_btn = button(
            "Reset to defaults",
            self._reset,
            tip="Restore the upstream defaults for this pack",
        )
        area.pack_start(self._reset_btn, False, False, 0)
        self.connect("destroy", self._on_destroy)

    def _pack_preview(self):
        """The shared 'Resulting command' footer; _preview is per-subclass."""
        self.body.pack_start(Gtk.Separator(), False, False, SEPARATOR_GAP)
        self.body.pack_start(bold("Resulting command"), False, False, 0)
        self.preview = dim("", wrap=True)
        self.body.pack_start(self.preview, False, False, 0)
        self._preview()

    # ---------- catalog resolution: once-per-process ----------

    def _resolve(self, tool):
        """Brief 61 owner rework 12-13: the local --help runs once per process
        (tool_flags session cache); later opens answer from it, no refresh. A
        warm cache renders immediately with NO loading spinner and NO "Flag
        catalog ready" progress notification (owner 12-13). Owner 12-14: the
        binary-keyed disk cache makes the FIRST open of a new process warm too,
        so the resolved Tools Pack path is passed to the lookup."""
        self._tool = tool
        self._flags = None
        self._empty_help = []
        cached = tool_flags.cached(tool, self.app.tools.get(tool))
        if cached is not None:
            self._flags = cached
            self._empty_help = tool_flags.empty_help_flags(cached, tool)
            self._fill()
            self._end_pending()
            return
        self._start_fetch()

    def _start_fetch(self):
        self.app._flags_gen += 1
        gen = self.app._flags_gen
        self._pending = True
        text = "Reading the %s flag catalog…" % _TOOL_LABELS[self._tool]
        self._note.set_text(text)
        if self.app.flag_note_free():
            self.app._job_note(text, None)
        self._retry.hide()
        self._spin.show()
        self._spin.start()
        self._stack.set_visible_child_name("loading")
        self._reset_btn.set_sensitive(False)
        self._run_btn.set_sensitive(False)
        binary = self.app.tools.get(self._tool)

        def work():
            error, retryable, flags = "", False, None
            try:
                flags = tool_flags.read(self._tool, binary=binary)
            except tool_flags.BinaryError as exc:
                error, retryable = momw_api.brief_error(exc), True
            except Exception as exc:
                error = momw_api.brief_error(exc)
            finally:
                GLib.idle_add(self._fetch_done, gen, error, retryable, flags)

        threading.Thread(target=work, daemon=True).start()

    def _fetch_done(self, gen, error, retryable, flags):
        if gen != self.app._flags_gen:
            return False
        if self.app.flag_note_free():
            self.app._clear_progress_header()
            if error:
                self.app._finish_progress("Flag catalog failed: " + error)
            else:
                self.app._finish_progress("Flag catalog ready.")
        if error:
            self._fail(error, retryable)
        else:
            self._flags = flags
            self._empty_help = tool_flags.empty_help_flags(flags, self._tool)
            if self._empty_help:
                self.app.say(
                    "No upstream help for these flags (shown disabled): "
                    + ", ".join("--" + f for f in self._empty_help)
                )
            self._fill()
            self._end_pending()
        return False

    def _on_retry(self, *_):
        # Only offered for a missing/unreadable binary; re-run the local --help.
        self._start_fetch()

    def _end_pending(self):
        self._pending = False
        self._spin.stop()
        self._stack.set_visible_child_name("content")
        self._reset_btn.set_sensitive(True)
        self._sync_run()

    def _sync_run(self):
        """Run is blocked only while the flag catalog is unresolved."""
        self._run_btn.set_sensitive(not self._pending)

    def _fail(self, reason, retryable=False):
        """Stay on the loading page with a reason; Retry only for a
        missing/unreadable binary. Reset and Run stay blocked unresolved."""
        self._pending = False
        self._spin.stop()
        self._spin.hide()
        self._note.set_text(reason)
        if retryable:
            self._retry.show()
        else:
            self._retry.hide()
        self._stack.set_visible_child_name("loading")

    def _on_destroy(self, *_):
        self.app._flags_gen += 1

    def _fill(self):
        if self._filled:
            return
        self._filled = True
        self._build_body()
        # Rows packed after the dialog's show_all (cold fetch, forced refresh)
        # are unmapped until shown explicitly.
        self.body.show_all()

    def _build_body(self):
        raise NotImplementedError

    # ---------- rows ----------

    def _switch_grid(self, tool, command, current, on_change, order, locked=None,
                     exclusive=()):
        """Switch rows from the once-per-process --help result (self._flags).

        Membership is the app's usage whitelist (tool_flags.shown_flags, settings
        owns the constants) plus the locked keys. A shown flag with no upstream
        help stays VISIBLE but disabled with a "no upstream help" tooltip (never
        hidden, never cut). Long options only. Order from the UI usefulness list
        (locked first, unknown upstream keys last). Mutually exclusive pairs turn
        the partner off.

        The description is ALWAYS the upstream --help text verbatim, never a
        custom rewrite (owner 12-19). Locked flags map to (value, reason): the
        switch is insensitive, its value comes from the lock, and the reason
        lives in the switch tooltip. Locked rows group into a collapsed expander
        at the top so they do not clutter the free toggles below.
        """
        locked = locked or {}
        live = (self._flags or {}).get(command) or {}
        show = tool_flags.shown_flags(tool)
        names = [f for f, info in live.items()
                 if info.get("switch") and (f in show or f in locked)]
        names = _order_flags(names, order, locked)
        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        locked_grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        switches = {}
        li = fi = 0
        for flag in names:
            help_text = (live.get(flag) or {}).get("help") or ""
            no_help = not help_text
            shown = help_text or "no upstream help"
            col = vbox(spacing=0)
            col.set_hexpand(True)
            col.pack_start(bold("--" + flag), False, False, 0)
            desc = dim(shown, wrap=True)
            desc.set_xalign(0)
            col.pack_start(desc, False, False, 0)
            sw = Gtk.Switch()
            if flag in locked:
                value, reason = locked[flag]
                sw.set_active(bool(value))
                sw.set_sensitive(False)
                sw.set_tooltip_text(reason)
                target, row = locked_grid, li
                li += 1
            else:
                sw.set_active(bool(current.get(flag)))
                sw.set_tooltip_text(
                    "no upstream help (disabled)" if no_help else shown
                )
                if no_help:
                    sw.set_sensitive(False)
                switches[flag] = sw
                target, row = grid, fi
                fi += 1
            sw.set_halign(Gtk.Align.END)
            sw.set_valign(Gtk.Align.CENTER)
            target.attach(col, 0, row, 1, 1)
            target.attach(sw, 1, row, 1, 1)
        # Connect after the dict is complete so exclusive partners resolve.
        for flag, sw in switches.items():
            sw.connect(
                "notify::active",
                self._switch_handler(flag, on_change, exclusive, switches),
            )
        container = vbox(spacing=8)
        if li:
            exp = Gtk.Expander(label="Locked flags (%d)" % li)
            # "Fixed for this run" advertises only the locked flags actually ON;
            # an off lock (beta on the release site) is not part of the run.
            on = [f for f in names if f in locked and locked[f][0]]
            exp.set_tooltip_text(
                ("Fixed for this run: " + ", ".join("--" + f for f in on))
                if on
                else "Locked: " + ", ".join("--" + f for f in names if f in locked)
            )
            # Breathing room under the expander label (owner 12-19). The divider
            # below the locked group shows only while the group is expanded.
            locked_grid.set_margin_top(8)
            exp.add(locked_grid)
            container.pack_start(exp, False, False, 0)
            sep = Gtk.Separator()
            sep.set_no_show_all(True)
            container.pack_start(sep, False, False, SEPARATOR_GAP)
            exp.connect(
                "notify::expanded",
                lambda *_: sep.set_visible(exp.get_expanded()),
            )
            sep.set_visible(exp.get_expanded())
        container.pack_start(grid, False, False, 0)
        return container, switches

    def _switch_handler(self, flag, on_change, exclusive, switches):
        """Wrap on_change: turning a flag on turns its exclusive partner off."""
        def handler(sw, *_):
            if self._updating:
                return
            if sw.get_active():
                for a, b in exclusive:
                    partner = b if a == flag else (a if b == flag else None)
                    if partner and switches.get(partner) is not None \
                            and switches[partner].get_active():
                        self._updating = True
                        switches[partner].set_active(False)
                        self._updating = False
            on_change(sw)
        return handler

    def _reset(self, *_):
        raise NotImplementedError


class UmoFlagsDialog(_SwitchDialog):
    def __init__(self, app, pack, action="Install"):
        super().__init__(
            app,
            pack,
            action + " flags (umo install)",
            "Only long options are listed: upstream short flags conflict. "
            "Empty value fields are skipped. Press Run to execute.",
            run_label="Run",
        )
        self.switches = {}
        self.entries = {}
        self.action = action
        self._folder_pickers = {}
        beta_on = bool(app.settings["use_beta_site"])
        # beta/sync are owned by the global site switch. beta ON forces sync ON.
        self._locked = {"beta": (beta_on, _LIST_SOURCE_TIP)}
        if beta_on:
            self._locked["sync"] = (True, _LIST_SOURCE_TIP)
        self._resolve("umo")
        from gui.icons import decorate_dialog

        decorate_dialog(self)
        self.show_all()

    def _build_body(self):
        container, self.switches = self._switch_grid(
            "umo",
            "install",
            self.app.settings.umo_flags(self.pack),
            self._changed,
            UMO_FLAG_ORDER,
            locked=self._locked,
        )
        self.body.pack_start(container, False, False, 0)
        self.body.pack_start(Gtk.Separator(), False, False, SEPARATOR_GAP)
        self.body.pack_start(bold("Value options"), False, False, 0)

        live = (self._flags or {}).get("install") or {}
        self.entries = {}
        self._folder_pickers = {}
        vgrid = Gtk.Grid(row_spacing=8, column_spacing=12)
        current = self.app.settings.umo_values(self.pack)
        # Value options are the usage whitelist (UMO_DEFAULT_VALUES); an
        # empty-help one stays visible but disabled with a "no upstream help"
        # tooltip (never hidden, never cut).
        value_names = _order_flags(
            [k for k, info in live.items()
             if not info.get("switch") and k in UMO_DEFAULT_VALUES],
            UMO_VALUE_ORDER,
            {},
        )
        for i, key in enumerate(value_names):
            help_text = (live.get(key) or {}).get("help") or ""
            no_help = not help_text
            shown = help_text or "no upstream help"
            col = vbox(spacing=0)
            # Left column hugs its longest line; the entry takes the rest of the
            # row so the fields run flush from the text to the right edge
            # (owner 12-14). max_width_chars keeps a long upstream help from
            # eating the row and squeezing the entry again.
            col.set_hexpand(False)
            col.pack_start(bold("--" + key), False, False, 0)
            desc = dim(shown, wrap=True)
            desc.set_xalign(0)
            desc.set_max_width_chars(30)
            col.pack_start(desc, False, False, 0)
            vgrid.attach(col, 0, i, 1, 1)
            entry = Gtk.Entry()
            entry.set_text(current.get(key, ""))
            entry.set_width_chars(14)
            entry.set_hexpand(True)
            entry.set_valign(Gtk.Align.CENTER)
            entry.set_tooltip_text(
                "no upstream help (disabled)" if no_help else shown
            )
            if no_help:
                entry.set_sensitive(False)
            if key in _FOLDER_VALUES and not no_help:
                if self._folders_available():
                    self._attach_folder_picker(entry, key)
                else:
                    # No folder source: the field stays visible but blocked,
                    # the reason lives in the tooltip (owner 12-14 rework).
                    entry.set_sensitive(False)
                    entry.set_tooltip_text(self._folders_blocked_reason())
            entry.connect("changed", self._changed)
            self.entries[key] = entry
            vgrid.attach(entry, 1, i, 1, 1)
        self.body.pack_start(vgrid, False, False, 0)
        self._pack_preview()
        self._sync_run()

    def _folders_available(self):
        """The folder source exists: the custom scan cache for custom, else
        the baseline file. Existence only - the folders themselves load when
        a picker opens, never at dialog open (owner 12-14 rework)."""
        if self.pack == "custom":
            return self.app.custom_index_ready()
        return baseline.exists(self.pack)

    def _folders_blocked_reason(self):
        if self.pack == "custom":
            return ("The custom mods cache is not built yet. Run Update "
                    "custom mods once without --subset/--skip; the scan "
                    "after that run fills the cache.")
        return ("No baseline for this pack - run Refresh Baseline on step 2 "
                "first.")

    def _folder_choices(self):
        """Mod folder names for --subset/--skip, loaded when a picker opens.

        custom: the custom scan cache folders. Otherwise the baseline cards
        (the display-tree roots, vanilla excluded). No disk scan and no umo
        query here: opening the flags dialog itself loads no folders; the
        display-name mapping waits for the pack's index in _await_folder_index.
        """
        mods_dir = self.app.settings["mods_dir"]
        if self.pack == "custom":
            cache = self.app.custom_lists.cache.get("mods") or {}
            return sorted({os.path.basename(k) for k in cache})
        snap = baseline.load(self.pack)
        paths, _content = baseline.base_lists(snap, mods_dir)
        root = os.path.join(mods_dir, self.pack) if mods_dir else ""
        tree = display_tree.build_display_tree(paths, root)
        names, seen = [], set()
        for node in display_tree.flatten(tree):
            if node.is_root and not node.locked and node.label not in seen:
                seen.add(node.label)
                names.append(node.label)
        return names

    def _attach_folder_picker(self, entry, key):
        """Checkbox folder mini-dialog centered OVER this dialog (owner 12-14
        rework): a real modal window, so the GTK grab blocks the windows
        behind; the entry is a read-only open/close trigger. Selection can
        only hold known folders, so there is no error highlight and no Run
        block."""
        note = (
            "Scanning custom mod folders…" if self.pack == "custom"
            else "Loading folders…"
        )
        picker = _FolderPicker(
            entry, "--" + key, self._load_folders, note, self
        )
        self._folder_pickers[entry] = picker
        # Only one folder mini-window at a time: opening one closes the others
        # (owner 12-14), so subset and skip cannot both stay open.
        picker.widget.connect(
            "show", lambda *_: self._close_other_pickers(picker)
        )

    def _load_folders(self, done):
        """Feed an opening picker: the folders plus their umo display names.

        The answer waits for THIS pack's umo cache query (owner 12-16): a
        cold index runs in a worker while the picker's own spinner stays up;
        the flags dialog's spinner belongs to the --help fetch alone. A
        failed query answers unmapped (folder names), never blocks. custom
        first refreshes the scan cache like step 3, then waits the same way.
        """
        if self.pack != "custom":
            self._await_folder_index(done)
            return
        self._scan_then_show(done)

    def _await_folder_index(self, done):
        """Answer once this dialog's pack index is in the session cache.

        The mapping belongs to the pack the flags belong to, never the app's
        active pack (owner 12-16). A warm index answers at once; a cold one
        queries in a worker (the picker shows its spinner); a failed or
        binary-less query answers with an empty mapping.
        """
        index = umo_mods.cached(self.pack)
        if index is not None:
            done(self._folder_choices(), self._folder_labels(index))
            return
        binary = self.app.tools.get("umo")
        if not binary:
            done(self._folder_choices(), {})
            return
        gen = self.app._flags_gen

        def work():
            try:
                self.app.umo_query(binary, self.pack)
            except RuntimeError:
                pass
            GLib.idle_add(finish)

        def finish():
            if gen == self.app._flags_gen:
                index = umo_mods.cached(self.pack)
                done(self._folder_choices(), self._folder_labels(index))
            return False

        threading.Thread(target=work, daemon=True).start()

    def _folder_labels(self, index):
        """{folder: display name} from the pack's umo index; {} when absent."""
        by_dir = (index or {}).get("by_dir") or {}
        return {folder: entry["name"] for folder, entry in by_dir.items()}

    def _scan_then_show(self, done):
        """Incremental custom walk in a worker, then the folders from the
        refreshed cache. Cache-only: no model rebuild, follow blocks or
        migration offers from inside the modal flags dialog. A step-3 scan
        already in flight is awaited instead of racing it; a destroyed or
        superseded dialog (generation bumped) ignores the answer."""
        app = self.app
        gen = app._flags_gen
        reason = None

        def start():
            if gen != app._flags_gen:
                return False
            if getattr(app, "_scanning", False):
                return True
            mods_dir = app.settings["mods_dir"]
            cache = app.custom_lists.cache

            def work():
                nonlocal reason
                try:
                    result = custom_scan.scan_incremental(mods_dir, cache)
                except Exception as exc:
                    result = None
                    reason = str(exc)
                GLib.idle_add(finish, result)

            threading.Thread(target=work, daemon=True).start()
            return False

        def finish(result):
            if result is not None:
                custom_scan.apply_scan(app.custom_lists, result)
            elif reason is not None:
                app.say("Custom scan failed: " + reason)
            if gen == app._flags_gen:
                self._await_folder_index(done)
            return False

        GLib.timeout_add(100, start)

    def _close_other_pickers(self, keep):
        for picker in self._folder_pickers.values():
            if picker is not keep and picker.widget.get_visible():
                picker.close()

    def _on_destroy(self, *_):
        for picker in self._folder_pickers.values():
            picker.close()
            picker.widget.destroy()
        super()._on_destroy()

    def _changed(self, *_):
        if self._updating:
            return
        self._updating = True
        try:
            for flag, sw in self.switches.items():
                self.app.settings.set_umo_flag(self.pack, flag, sw.get_active())
            fresh = self.app.settings.umo_flags(self.pack)
            for flag, sw in self.switches.items():
                if sw.get_active() != fresh.get(flag, False):
                    sw.set_active(fresh.get(flag, False))
            for key, entry in self.entries.items():
                self.app.settings.set_umo_value(self.pack, key, entry.get_text())
        finally:
            self._updating = False
        self._preview()

    def _preview(self):
        self.preview.set_text(self.app.umo_command("install", self.pack))

    def _reset(self, *_):
        self._updating = True
        for flag, sw in self.switches.items():
            sw.set_active(UMO_DEFAULT_FLAGS.get(flag, False))
        for key, entry in self.entries.items():
            entry.set_text(UMO_DEFAULT_VALUES.get(key, ""))
        self._updating = False
        self._changed()


class ConfiguratorFlagsDialog(_SwitchDialog):
    def __init__(self, app, pack, baseline=False):
        self._baseline = bool(baseline)
        if baseline:
            title = "Refresh flags (momw-configurator)"
            hint = (
                "Baseline run: locked flags are grouped at the top, always on. "
                "Tool paths are filled in from the tools pack automatically. "
                "Press Run to execute."
            )
        else:
            title = "Rebuild flags (momw-configurator)"
            hint = (
                "Sorting on step 3 before this run is recommended, not "
                "required. Tool paths are filled in from the tools pack "
                "automatically. Press Run to execute."
            )
        super().__init__(app, pack, title, hint, run_label="Run")
        self.switches = {}
        self._locked = {
            "beta": (bool(app.settings["use_beta_site"]), _LIST_SOURCE_TIP)
        }
        if self._baseline:
            # The clean capture pins --no-customizations and skips the delta
            # plugin, GOCO verify and light fixes; all locked on, reason in the
            # switch tooltip, description from --help (owner 12-19).
            self._locked["no-customizations"] = (True, _BASELINE_PIN_TIP)
            for flag, value in REFRESH_LOCKED_FLAGS.items():
                self._locked[flag] = (value, _BASELINE_LOCK_TIP)
        self._resolve("configurator")
        from gui.icons import decorate_dialog

        decorate_dialog(self)
        self.show_all()

    def _build_body(self):
        current = (
            self.app.settings.refresh_flags(self.pack)
            if self._baseline
            else self.app.settings.flags(self.pack)
        )
        container, self.switches = self._switch_grid(
            "configurator",
            "config",
            current,
            self._changed,
            CONFIGURATOR_FLAG_ORDER,
            locked=self._locked,
            exclusive=tool_flags.CONFIGURATOR_EXCLUSIVE,
        )
        self.body.pack_start(container, False, False, 0)
        self._pack_preview()

    def _changed(self, *_):
        store = (
            self.app.settings.set_refresh_flag
            if self._baseline
            else self.app.settings.set_flag
        )
        for flag, sw in self.switches.items():
            store(self.pack, flag, sw.get_active())
        self._preview()

    def _preview(self):
        self.preview.set_text(
            self.app.configurator_command(self.pack, baseline_refresh=self._baseline)
        )

    def _reset(self, *_):
        defaults = (
            self.app.settings.refresh_defaults() if self._baseline else DEFAULT_FLAGS
        )
        for flag, sw in self.switches.items():
            sw.set_active(defaults.get(flag, False))
