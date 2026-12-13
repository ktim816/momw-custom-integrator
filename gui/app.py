"""Main window: three-step wizard with a statusbar progress bar.

Every command is preceded by its flag dialog, which carries the Run button.
"""

import contextlib
import os
import queue
import subprocess
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from gui.screens.mods import ModsScreen
from gui.screens.mods_dialogs import NoCustomModsDialog
from gui.screens.packs import CHECK_TIP, PacksScreen, RemoveDialog, source_name
from gui.screens.paths import PathsScreen
from gui.netwatch import OFF_TIP, NetWatch
from gui.widgets import (
    TerminalProgressDialog,
    ensure_card_style,
    menu_button,
    popover_row,
    popover_separator,
    vbox,
)
from momw_integrator import baseline as baseline_store
from momw_integrator import (
    commands,
    custom_scan,
    discovery,
    model,
    mlox_cli,
    pack_store,
    pending_rules,
    pipeline,
    preflight,
    replacements,
    rule_coverage,
    rule_migration,
    rule_paths,
    rules_updater,
    run_log,
    sandbox,
    theme,
)
from momw_integrator.blacklist import scan_plugin_homes
from momw_integrator.config import TOML_PATH
from momw_integrator.custom_scan import scan_incremental
from momw_integrator.customizations import collect_removes, load_replace_map, read_toml
from momw_integrator.openmw_cfg import read_cfg
from momw_integrator.pending import PendingEdits
from momw_integrator.session import PackSession
from momw_integrator.settings import Settings
from momw_integrator.state import CustomState
from momw_integrator.terminal import TerminalJob, classify_outcome
from momw_integrator.toml_edit import set_removes
from momw_integrator.tools import ToolSet, pack_versions
from momw_integrator.window_state import WindowState

# Catalog job stages are state, not display text: one renderer derives every
# surface from the stage, so they cannot disagree mid-job (owner 12-09).
# "done"/"failed" are terminal and carry no note.
CATALOG_STAGE_TEXT = {
    "check": "Checking the MOMW GitLab repository...",
    "fetch": "Fetching list data%s",
    "versions": "Fetching versions%s",
    "engine": "Checking OpenMW version...",
}

STEPS = (("paths", "Paths"), ("packs", "Mod Packs"), ("mods", "Mods"))


class App:
    def __init__(self):
        self.settings = Settings()
        if not self.settings["customizations"] and TOML_PATH.is_file():
            self.settings["customizations"] = str(TOML_PATH)
        self.session = PackSession(self.settings)
        self.window_state = WindowState(self.settings)
        self.custom_lists = CustomState()
        self.tools = ToolSet("")
        self.packs = []
        self.model = None
        self._caches = rule_coverage.Caches()
        self.root_dir = str(Path.home())
        self.mods_dir = self.settings["mods_dir"]
        self.replace_map = {}
        self.cfg_data = []
        self.index_scope = "custom"
        self._cfg_content = []
        self._remove_data = []
        self._remove_content = []
        self._job = None
        self._last_outcome = ""
        self._loading = False
        self._packs_loaded = False
        self._mods_loaded = False
        self._mods_gen = 0
        self._scan_q = queue.Queue()
        self._scan_poll = None
        self._scanning = False
        self._pulling = False
        self._net_available = True
        self._auto_checked = False
        self._startup_done = False
        self._version_state = {}
        self._catalog_gen = 0
        self._catalog_stage = "idle"
        self._flags_gen = 0
        self._openmw_gen = 0
        self._openmw_probe = None
        self._openmw_busy = False
        self._openmw_dismissed = None
        self._openmw_settled = False
        self._openmw_deadline_src = None
        self._openmw_deadline_gen = None
        self._openmw_deadline_ms = 30000
        self._custom_auto_scanned = False
        self._sorting = False
        self._tasking = False
        self._progress_hide = None
        self._pulse_src = None

        self.win = Gtk.Window(title="MOMW Custom Integrator")
        # Returning from the terminal is the completion signal for umo.
        self.win.connect("focus-in-event", self._poll_freshness)
        self.win.connect("destroy", self._quit)
        self.win.connect("key-press-event", self._key)
        self.window_state.attach(self.win)
        theme.init(self.win)
        self.win.connect("realize", lambda *_: theme.init(self.win))

        hb = Gtk.HeaderBar()
        hb.set_show_close_button(True)
        hb.set_title("MOMW Custom Integrator")
        hb.set_subtitle("no pack selected")
        self.hb = hb
        self.spinner = Gtk.Spinner()
        hb.pack_start(self.spinner)
        self.win.set_titlebar(hb)

        root = vbox(spacing=0)
        self.win.add(root)
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self.stack.set_transition_duration(180)
        self.screens = {
            "paths": PathsScreen(self),
            "packs": PacksScreen(self),
            "mods": ModsScreen(self),
        }
        for key, _title in STEPS:
            self.stack.add_named(self.screens[key], key)
        root.pack_start(self.stack, True, True, 0)
        # The header menu belongs to the window, not to step 2: place it once
        # the screens exist so it is visible on step 1 of a first run.
        self._place_check_button()

        self.status = Gtk.Statusbar()
        self.ctx = self.status.get_context_id("main")
        # The status line is a left-aligned log line; pin it explicitly so no
        # theme or transient allocation can center it (owner 12-09).
        area = self.status.get_message_area()
        area.set_halign(Gtk.Align.FILL)
        status_label = area.get_children()[0]
        status_label.set_halign(Gtk.Align.START)
        status_label.set_xalign(0.0)
        self._status_label = status_label
        self._status_resize_src = None
        status_label.connect_after("size-allocate", self._on_status_label_alloc)
        self.status.connect_after("size-allocate", self._on_status_alloc)
        self.win.connect("notify::is-active", self._on_status_focus)
        self.progress = Gtk.ProgressBar()
        self.progress.set_size_request(150, -1)
        self.progress.set_valign(Gtk.Align.CENTER)
        self.progress.set_show_text(False)
        self.status.pack_end(self.progress, False, False, 6)
        root.pack_start(self.status, False, False, 0)

        self.netwatch = NetWatch(self)
        self.on_network_change(self.netwatch.available)
        self.window_state.apply(self.win)
        self.win.show_all()
        ensure_card_style(self.win)
        self.progress.hide()
        self._queue_status_resize()
        theme.init(self.win)
        # No disk work here: only settings and state were read.
        self.goto("paths" if not self.settings.ready() else "packs")
        GLib.idle_add(self._auto_update_check)
        GLib.idle_add(self._mark_startup_done)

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

    def _set_progress(self, fraction, text, level=""):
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
            self.say(text, level)
        self._queue_status_resize()
        return False

    def _pulse_progress(self):
        self.progress.pulse()
        return True

    def _stop_pulse(self):
        if self._pulse_src is not None:
            GLib.source_remove(self._pulse_src)
            self._pulse_src = None

    def _job_note(self, text, fraction=None):
        """One writer for every in-flight load: the centred loader note during
        the first catalog load, otherwise the header note, plus the status line
        and the progress bar with the same text (owner 12-09). fraction None
        pulses for loads whose length is unknown."""
        screen = self.screens.get("packs")
        if screen is not None and screen.is_loading():
            screen.update_load(text)
        else:
            self._catalog_say(text)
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

    def _finish_progress(self, text="", level=""):
        self._set_progress(1.0, text, level)
        self._progress_hide = GLib.timeout_add(500, self._hide_progress)

    def _gate_nav(self, enabled):
        for screen in self.screens.values():
            screen.set_nav_enabled(enabled)

    # ---------- chrome ----------
    def say(self, text, level=""):
        """The single status line, free for foreground jobs and step changes.

        level: "" neutral, "warn" or "error" tints the line with the theme's
        warning/error token. Every call resets the previous tint, so a new
        message always carries its own severity.
        """
        if getattr(self, "status", None) is None:
            return
        self.status.pop(self.ctx)
        self.status.push(self.ctx, text)
        ctx = self.status.get_style_context()
        ctx.remove_class("momw-status-warn")
        ctx.remove_class("momw-status-error")
        if level == "warn":
            ctx.add_class("momw-status-warn")
        elif level == "error":
            ctx.add_class("momw-status-error")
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
        spinner = getattr(self, "spinner", None)
        if spinner is None:
            return
        spinner.start() if owners else spinner.stop()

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

    def _catalog_say(self, text):
        """Background progress belongs in the header, not the status bar."""
        label = self._ensure_bg_label()
        if label is not None:
            label.set_text(text or "")

    def _refresh_catalog_async(self, force=False, auto=False):
        """One job for everything upstream: catalog, shared version, tool flags.

        Flag reading is fenced off separately: a broken source file must not
        cancel a perfectly good catalog refresh. The generation token and the
        pinned base travel with the job: a site switch mid-flight revokes its
        UI rights, and its fetches never drift to the newly chosen site.
        """
        from momw_integrator import momw_api, openmw_version

        if getattr(self, "_catalog_busy", False):
            if force:
                self.say("Already checking the MOMW GitLab repository.")
            return
        self._catalog_busy = True
        self._catalog_auto = auto
        self._catalog_gen += 1
        gen = self._catalog_gen
        ogen = self._openmw_gen
        base = momw_api.current_base()
        screen = self.screens.get("packs")
        if screen is not None:
            screen.begin_fetch(CATALOG_STAGE_TEXT["check"])
        if screen is None or not screen.is_loading():
            self.busy(True, "catalog")
        self._catalog_phase("check", None)

        def note(done, total, label):
            if total:
                label = " %d/%d: %s" % (done, total, label)
                fraction = 0.05 + 0.35 * done / total
            else:
                label = ": %s" % label
                fraction = 0.05
            GLib.idle_add(self._catalog_phase, "fetch", fraction, label)

        def work():
            result = None
            error = ""
            versions = {}
            version_errors = []
            momw_api.reset_stale()
            try:
                versions = pack_versions(self.settings["tools_pack"])
                with momw_api.forced() if force else contextlib.nullcontext():
                    result = momw_api.refresh_catalog(
                        base=base, force=force, progress=note
                    )
                    # Installed-ness comes from disk under the fetched catalog:
                    # self.packs is empty on a cold load or a site switch, and
                    # an uninstalled pack never gets a changelog request.
                    custom = [
                        (p.get("name") if isinstance(p, dict) else str(p))
                        for p in self.settings.custom_packs()
                    ]
                    names = sorted(set(result or {}) | {n for n in custom if n})
                    found = discovery.discover_lists(
                        (), self.settings["mods_dir"] or "", names
                    )
                    targets = sorted(m.name for m in found if m.installed)
                    total = len(targets)
                    for i, slug in enumerate(targets, 1):
                        GLib.idle_add(
                            self._version_stage, gen, slug, "fetching", i, total, ""
                        )
                        info = momw_api.list_version(slug, base=base)
                        err = info.get("error") or ""
                        if err:
                            version_errors.append("%s: %s" % (slug, err))
                        GLib.idle_add(
                            self._version_stage, gen, slug,
                            "error" if err else "done", i, total, err,
                        )
            except Exception as exc:
                error = momw_api.brief_error(exc)

            def finish():
                GLib.idle_add(
                    self._catalog_done, error, versions, version_errors,
                    gen, momw_api.stale_fallback(),
                    momw_api.degraded_fallback(),
                )

            # A fetch that brought no data ends the job: the engine stage
            # depends on it (owner 12-09). Tool flags are lazy (brief 54):
            # only a flags dialog fetches them, never the catalog job.
            if error or not result:
                GLib.idle_add(self._catalog_phase, "failed", 1.0, "", gen)
                finish()
                return
            # Both sources run the engine stage (brief 60).
            GLib.idle_add(self._catalog_phase, "engine", None, "", gen)
            GLib.idle_add(self._openmw_begin, ogen)
            try:
                version, raw, omw_error, omw_path = openmw_version.probe()
            except Exception as exc:
                version, raw, omw_error, omw_path = (
                    None, "", "version check failed: %s" % exc, ""
                )
            GLib.idle_add(
                self._openmw_done, ogen, version, raw, omw_error, omw_path
            )
            GLib.idle_add(self._catalog_phase, "done", 1.0, "", gen)
            finish()

        threading.Thread(target=work, daemon=True).start()
        self._refresh_openmw_gate()

    def _version_stage(self, gen, slug, status, done, total, error):
        """One version request's state: badge text, header note, progress bar."""
        if gen != self._catalog_gen:
            return False
        self._version_state[slug] = {"status": status, "error": error}
        self._catalog_phase(
            "versions", 0.4 + 0.5 * done / total, " %d/%d: %s" % (done, total, slug)
        )
        screen = self.screens.get("packs")
        if screen is not None and hasattr(screen, "_version_done"):
            screen._version_done()
        return False

    def _missing_version_slugs(self, base=None):
        """Installed packs whose changelog was never cached on this site."""
        from momw_integrator import momw_api

        missing = []
        for m in getattr(self, "packs", []) or []:
            if not m.installed:
                continue
            info = momw_api.list_version(m.name, cached_only=True, base=base)
            if info.get("error") == "changelog not cached":
                missing.append(m.name)
        return missing

    def _catalog_done(self, error="", versions=None, version_errors=None,
                      gen=None, stale=False, degraded=False):
        auto = getattr(self, "_catalog_auto", False)
        self._catalog_auto = False
        self._catalog_busy = False
        superseded = gen is not None and gen != self._catalog_gen
        if not superseded:
            self._openmw_settled = True
        self._catalog_job_teardown()
        self._catalog_say("")
        self.busy(False, "catalog")
        # New pairs (or a failed fetch over a valid cache) change the up-to-date
        # verdict; re-gate step 3 even when the user never left it.
        self._sync_actions()
        screen = self.screens.get("packs")
        if screen is not None:
            screen.end_fetch()
        if superseded:
            # The site switched mid-flight: this job's cache writes are keyed
            # by the site it fetched and stay valid there, but the cards now
            # belong to the new generation.
            return False
        if self._catalog_stage == "done":
            self._packs_from_catalog()
            for m in self.packs:
                if m.installed:
                    rule_paths.ensure_pack_rules(m.name)
            rule_paths.ensure_pack_rules(self.current_list())
            if screen is not None:
                screen.populate(self.packs)
                screen.set_index_status(self.custom_summary())
            summary = "MOMW data refreshed: %d pack(s)." % len(self.packs)
            level = ""
            if auto and (versions or {}).get("pack"):
                summary += " Tools pack %s." % versions["pack"]
            if version_errors:
                summary += " Version unknown - %s" % version_errors[0]
                if len(version_errors) > 1:
                    summary += " (+%d more)" % (len(version_errors) - 1)
                level = "warn"
            if stale:
                summary += " Network failed - cached data shown."
                level = "warn"
            if degraded:
                summary += " Degraded: GraphQL unavailable, REST fallback."
                level = "warn"
        elif auto and self.packs:
            # Silent contract: keep the content, leave only a dim header note.
            if self._catalog_note_free():
                self._catalog_say("Update check failed - offline?")
                self._say_pack_state()
            return False
        elif error:
            summary = "Update failed - " + error
            level = "error"
        else:
            summary = (
                "The MOMW GitLab repository returned no list data. "
                "Check the connection and press Retry."
            )
            level = "error"
        if screen is not None:
            if self.packs:
                screen.end_load()
            else:
                screen.fail_load(summary)
        if self._catalog_note_free():
            if self._catalog_stage == "done":
                self._say_pack_state()
            self.say(summary, level)
        return False

    def _catalog_job_teardown(self):
        """Shared job-end cleanup: the progress bar and a deferred site switch."""
        if self._catalog_note_free():
            self._finish_progress()
        if getattr(self, "_site_switch_pending", False):
            self._site_switch_pending = False
            GLib.idle_add(self.apply_site_switch)

    def pack_title(self, name):
        ml = next((m for m in self.packs if m.name == name), None)
        return ml.title if ml else name

    def ensure_packs(self):
        """Step 2: the catalog is the only source of packs.

        On a cold cache the screen switches to its loading page, so the window
        shows nothing but the header bar and a centred spinner until every card
        can be built. The status line is cleared for the same reason.
        """
        if self._packs_loaded:
            return
        from momw_integrator import momw_api

        self.tools = ToolSet(self.settings["tools_pack"])
        self.mods_dir = self.settings["mods_dir"] or ""
        self.packs = []
        self._packs_loaded = True
        screen = self.screens["packs"]
        if momw_api.catalog():
            self._packs_from_catalog()
            screen.populate(self.packs)
            screen.set_index_status(self.custom_summary())
            self._say_pack_state()
            if self._missing_version_slugs():
                self._refresh_catalog_async(auto=True)
        else:
            screen.begin_load("Fetching mod lists from the MOMW GitLab repository...")
            self.say("")
            self._refresh_catalog_async(force=True)

    def _packs_from_catalog(self):
        self.packs = discovery.packs_from_catalog(
            self.mods_dir, self.settings.custom_packs()
        )

    def _say_pack_state(self):
        self.say(
            "Installed packs: %d - configurator: %s - umo: %s"
            % (
                sum(1 for m in self.packs if m.installed),
                "ready" if self.tools.get("configurator") else "MISSING",
                "ready" if self.tools.get("umo") else "MISSING",
            )
        )

    def _catalog_phase(self, stage, fraction=0.0, label="", gen=None):
        """Advance the job stage and render it on every surface: the centred
        loader note during the first load, otherwise the header, plus the
        status line and the progress bar. The text is derived from the stage
        here, once, for every surface (owner 12-09). A foreground job owns the
        surfaces while it runs, so a background catalog stays silent then.
        Terminal stages carry no note: they are the outcome _catalog_done
        reads."""
        if gen is not None and gen != self._catalog_gen:
            return False
        self._catalog_stage = stage
        text = CATALOG_STAGE_TEXT.get(stage)
        if text is None:
            return False
        if "%s" in text:
            text = text % label
        if self._catalog_note_free():
            self._job_note(text, fraction)
        return False

    def _place_check_button(self):
        """Host the catalog action in a header popover beside the window controls.

        pack_end keeps the left side of the HeaderBar untouched, so the busy
        spinner is never displaced. The rows are ModelButtons (brief 50): a
        MenuItem only activates inside a MenuShell, so the popover is composed
        by hand like the State popover, with native theme separators.
        """
        if getattr(self, "_check_placed", False):
            return
        screen = self.screens.get("packs")
        if screen is None or getattr(screen, "check_btn", None) is None:
            return
        bar = self.win.get_titlebar()
        if not isinstance(bar, Gtk.HeaderBar):
            screen.pack_check_fallback()
            self._check_placed = True
            return

        burger = menu_button(
            tip="More actions", icon="open-menu-symbolic", fallback="\u22ee"
        )

        pop = Gtk.Popover.new(burger)
        pop.set_position(Gtk.PositionType.BOTTOM)
        box = vbox(spacing=0)
        box.set_border_width(6)

        def row(label, action, tip):
            return popover_row(label, lambda *_: (pop.popdown(), action()), tip=tip)

        item = row("Check for updates", self.refresh_catalog_now, CHECK_TIP)
        custom_item = row(
            "Update custom mods",
            self.scan_custom_mods,
            "Run umo install for the custom list, then walk custom/umo again "
            "and group newly appeared mods as New",
        )
        config_item = row(
            "Open Config Folder",
            self.open_config_folder,
            "Open the app's settings folder in the file manager",
        )
        about_item = row(
            "About",
            self.open_about,
            "Application name, version and the GitHub repository link",
        )
        box.pack_start(item, False, False, 0)
        box.pack_start(custom_item, False, False, 0)
        box.pack_start(popover_separator(), False, False, 0)
        box.pack_start(config_item, False, False, 0)
        box.pack_start(popover_separator(), False, False, 0)
        box.pack_start(about_item, False, False, 0)
        box.show_all()
        pop.add(box)
        burger.set_popover(pop)
        bar.pack_end(burger)
        burger.show_all()

        screen.check_item = item
        screen.config_item = config_item
        screen.about_item = about_item
        self._check_placed = True

    def open_config_folder(self):
        from gui.screens.about import open_external
        from momw_integrator import config

        folder = config.APP_STATE_DIR
        if not folder.is_dir():
            self.say("Config folder does not exist yet: %s" % folder)
            return
        if open_external(folder):
            self.say("Opened: %s" % folder)
        else:
            self.say("Could not open folder: %s" % folder)

    def open_about(self):
        from gui.screens.about import show_about

        show_about(self)

    def apply_site_switch(self):
        """The source toggle flipped: step 2 reloads from the newly chosen branch.

        A cached catalog for the new source rebuilds the cards in place: no
        loading page, and no spinner at all when every version is cached too.
        A cold catalog drops the old cards and enters the loading state; a
        failed fetch lands on the Retry page, never on the previous site's
        content. The generation token revokes an in-flight job's UI rights so
        its answer cannot overwrite the new site's cards.
        """
        from momw_integrator import momw_api

        self._catalog_gen += 1
        self._openmw_gen += 1
        self._mods_gen += 1
        self._version_state = {}
        self._openmw_settled = False
        # The cached probe re-gates the new source at once, before any fetch.
        self._refresh_openmw_gate()
        screen = self.screens.get("packs")
        hook = getattr(screen, "refresh_source_btn", None)
        if callable(hook):
            hook()
        # A site switch invalidates nothing (brief 35): the disk and cfg did not
        # move. populate() re-runs _sync_next_mode, which SELECTS the new site's
        # own baseline and debt; absence of that site's baseline owes the capture.
        base = momw_api.current_base()
        if momw_api.catalog(base):
            self._packs_from_catalog()
            if screen is not None:
                screen.end_load()
                screen.populate(self.packs)
                screen.set_index_status(self.custom_summary())
            self._say_pack_state()
            # The probe measures the installed binary, not the site: a warm
            # switch keeps the session cache and re-gates against the new
            # source's requirement (brief 60).
            self._openmw_probe_async()
            if getattr(self, "_catalog_busy", False):
                self._site_switch_pending = True
                return
            if self._missing_version_slugs(base):
                self._refresh_catalog_async()
            return
        if getattr(self, "_catalog_busy", False):
            self._site_switch_pending = True
            return
        self.packs = []
        if screen is not None:
            screen.begin_load("Fetching mod lists from the MOMW GitLab repository...")
        self.say("")
        self._refresh_catalog_async()

    def refresh_catalog_now(self):
        """Header menu action: fetch again regardless of cache freshness."""
        if not getattr(self, "_net_available", True):
            self.say(OFF_TIP, "warn")
            return
        self._refresh_catalog_async(force=True)

    # ---------- OpenMW engine gate (brief 24) ----------
    def openmw_gate(self):
        """Four-state engine verdict on the ACTIVE site: ok|pending|failed|block.

        pending = not checked yet (requirement unfetched or probe in flight);
        failed = a settled check could not produce a number; block = confident
        installed < required. Only block vetoes; pending holds the buttons
        until the check settles, failed never blocks. Both sources run the
        same check (brief 60).
        """
        from momw_integrator import momw_api, openmw_version

        required = openmw_version.parse_installed(momw_api.required_version())
        if required is None:
            if momw_api.requirement_fetched():
                return "failed"
            if self._openmw_busy or getattr(self, "_catalog_busy", False):
                return "pending"
            return "pending" if not self._openmw_settled else "failed"
        probe = self._openmw_probe
        if probe is None or self._openmw_busy:
            return "pending"
        installed = probe.get("version")
        if installed is None:
            return "failed"
        return "block" if installed < required else "ok"

    def _openmw_veto_ok(self):
        """Entrance guarantee: no configurator run under the engine veto.

        Button sensitivity is UX; this predicate is the guarantee, so a future
        dialog cannot bypass the ban the way configure_btn and the post-Apply
        prompt did. Pattern: _preflight_ok.
        """
        if self.openmw_gate() == "block":
            self.say(
                "Blocked: the %s source requires a newer OpenMW - update it, "
                "then Check again on step 2." % source_name(self)
            )
            return False
        return True

    def _version_gate_ok(self, pack, action):
        """Entrance guarantee: the disk matches the active site before any
        configurator run (owner follow-up to brief 34). The caller checks the
        engine veto FIRST, so the refusal reason order stays deterministic.
        UNKNOWN blocks like a debt; a valid cached pair decides even when the
        latest fetch failed. Pattern: _openmw_veto_ok.
        """
        from momw_integrator import momw_api

        verdict = momw_api.version_verdict(pack)
        if verdict == "clean":
            return True
        if verdict == "debt":
            self.say(
                "%s blocked: run Update on the %s card first - the "
                "site's version pair differs from the recorded one." % (action, pack)
            )
        else:
            self.say(
                "%s blocked: the %s version pair is unknown - run Check for "
                "updates, then Update on the card." % (action, pack)
            )
        return False

    def _refresh_openmw_gate(self):
        screen = self.screens.get("packs")
        if screen is not None:
            screen.refresh_openmw_bar()
        self._sync_actions()

    def _openmw_begin(self, gen):
        """Mark the probe in flight and arm its deadline (main thread)."""
        if gen != self._openmw_gen:
            return False
        self._openmw_busy = True
        self.busy(True, "openmw")
        if self._openmw_deadline_src is not None:
            GLib.source_remove(self._openmw_deadline_src)
        self._openmw_deadline_src = GLib.timeout_add(
            self._openmw_deadline_ms, self._openmw_deadline, gen
        )
        self._openmw_deadline_gen = gen
        self._refresh_openmw_gate()
        return False

    def _openmw_deadline(self, gen):
        """The probe died silently: force a failed outcome, release the buttons."""
        self._openmw_deadline_src = None
        self._openmw_deadline_gen = None
        if gen != self._openmw_gen:
            # A switch revoked this probe, but its busy flag and pulse are still
            # ours: no newer begin re-armed this deadline, so release them here
            # or the gate stays pending forever (owner 12-09).
            if self._openmw_busy:
                self._openmw_busy = False
                self.busy(False, "openmw")
                if not getattr(self, "_catalog_busy", False):
                    self._finish_progress()
            return False
        if self._openmw_probe is not None and not self._openmw_busy:
            return False
        self._openmw_busy = False
        self.busy(False, "openmw")
        self._catalog_say("")
        if not getattr(self, "_catalog_busy", False):
            self._finish_progress("OpenMW version check timed out", "warn")
        self._openmw_probe = {
            "version": None,
            "raw": "",
            "error": "OpenMW version check timed out",
            "path": "",
        }
        self._refresh_openmw_gate()
        return False

    def _openmw_probe_async(self, force=False):
        """Session-cached engine probe off the UI thread.

        The catalog worker probes itself; this covers Check again and a site
        switch. A revoked generation drops its answer.
        """
        from momw_integrator import openmw_version

        if self._openmw_probe is not None and not force:
            self._refresh_openmw_gate()
            return
        if self.is_busy() or self._openmw_busy or getattr(self, "_catalog_busy", False):
            return
        gen = self._openmw_gen
        self._openmw_begin(gen)
        self._job_note(CATALOG_STAGE_TEXT["engine"], None)

        def work():
            try:
                version, raw, error, path = openmw_version.probe()
            except Exception as exc:
                version, raw, error, path = (
                    None, "", "version check failed: %s" % exc, ""
                )
            GLib.idle_add(self._openmw_done, gen, version, raw, error, path)

        threading.Thread(target=work, daemon=True).start()

    def _openmw_done(self, gen, version, raw, error, path=""):
        # Only the probe that owns the armed deadline may clear busy: an older
        # revoked answer must not release a newer probe's gate (owner 12-09).
        mine = self._openmw_deadline_gen == gen
        if mine:
            self._openmw_busy = False
            self.busy(False, "openmw")
            if self._openmw_deadline_src is not None:
                GLib.source_remove(self._openmw_deadline_src)
                self._openmw_deadline_src = None
            self._openmw_deadline_gen = None
        if gen != self._openmw_gen:
            # The pulse this probe started must not outlive its revocation:
            # with no catalog job running, nothing else would stop it.
            if mine and not getattr(self, "_catalog_busy", False):
                self._finish_progress()
            return False
        self._catalog_say("")
        self._openmw_probe = {
            "version": version, "raw": raw, "error": error, "path": path,
        }
        if not getattr(self, "_catalog_busy", False):
            if error:
                self._finish_progress("OpenMW check failed: " + error, "warn")
            else:
                self._finish_progress(
                    "OpenMW version: %d.%d" % version
                    if version
                    else "OpenMW version: unknown"
                )
        self._refresh_openmw_gate()
        return False

    def dismiss_openmw_warning(self):
        """Remember a closed yellow bar per requirement key.

        Never record during pending or with an unknown key: an "unknown"
        dismissal would suppress a future real bar.
        """
        from momw_integrator import momw_api

        if self.openmw_gate() == "pending":
            return
        key = momw_api.required_version()
        if key:
            self._openmw_dismissed = key

    def check_openmw_again(self):
        self._openmw_probe_async(force=True)

    def _auto_update_check(self):
        """One silent cache-first update check per session, after the first frame."""
        if self._auto_checked:
            return False
        self._auto_checked = True
        self._refresh_catalog_async(auto=True)
        return False

    def _auto_custom_scan(self):
        """One custom walk per session, after step 3 settles for the first time."""
        if self._custom_auto_scanned:
            return False
        if self.is_busy() or not self.mods_dir:
            return False
        self._custom_auto_scanned = True
        self._run_custom_scan()
        return False

    def ensure_mods(self):
        """Step 3 is the only place openmw.cfg and the TOML are read."""
        if self._mods_loaded or self._loading:
            return
        if not self.settings.ready():
            self.say("Set the config paths on step 1 first.")
            return
        # The loader rides the SAME event as the read (brief 35), never map/expose.
        self._mods_gen += 1
        gen = self._mods_gen
        self.screens["mods"].show_loading()
        self._loading = True
        self._gate_nav(False)
        self.busy(True)
        self._set_progress(0.10, "Reading openmw.cfg")
        cfg_path = self.settings["openmw_cfg"]
        pack = self.current_list()

        def runner():
            data, error = None, ""
            try:
                cfg_data, cfg_content = read_cfg(cfg_path)
                GLib.idle_add(self._set_progress, 0.45, "Reading customizations")
                doc, err = read_toml()
                rd, rc, _rg, _rf = collect_removes(doc, pack)
                replaces = load_replace_map(pack)
                pairs = replacements.pairs_from_doc(doc, pack)
                _root, _snap, base_paths, _bc = self._base_paths_for(
                    pack, cfg_data, cfg_content
                )
                scan_plugin_homes(
                    base_paths,
                    pack,
                    progress=lambda i, t: GLib.idle_add(
                        self._set_progress,
                        0.5 + 0.4 * i / max(1, t),
                        "Locating base plugins",
                    ),
                    root=self.mods_dir,
                )
                data = {
                    "cfg_data": cfg_data,
                    "cfg_content": cfg_content,
                    "remove_data": rd,
                    "remove_content": rc,
                    "replaces": replaces,
                    "replace_pairs": pairs,
                    "toml_error": err,
                    "scan_pack": pack,
                }
            except Exception as exc:
                error = str(exc)
            finally:
                # Any outcome clears the loader, including a parse crash.
                if error:
                    GLib.idle_add(self._mods_failed, gen, error)
                else:
                    GLib.idle_add(self._mods_ready, gen, data)

        threading.Thread(target=runner, daemon=True).start()

    def _release_stale_mods(self):
        """A revoked read finished: release its busy hold, never fill step 3.

        The user left the step or changed pack/site mid-read. If they are back on
        step 3, start a fresh read for the current context instead of stranding
        the loader (brief 35).
        """
        self._loading = False
        self._gate_nav(True)
        self.busy(False)
        if self.stack.get_visible_child_name() == "mods" and not self._mods_loaded:
            self.ensure_mods()

    def _mods_ready(self, gen, data):
        if gen != self._mods_gen:
            self._release_stale_mods()
            return False
        self.cfg_data = data["cfg_data"]
        self._cfg_content = data["cfg_content"]
        self._remove_data = data["remove_data"]
        self._remove_content = data["remove_content"]
        self.replace_map = data["replaces"]
        self.replace_pairs = data["replace_pairs"]
        self.invalidate_caches()
        self.settings["configured_packs"] = discovery.configured_packs(
            self.packs, self.cfg_data, self.mods_dir, self.current_list(),
            self.settings.data.get("configured_packs") or [],
        )
        self.settings.save()
        pack_store.prune(self.mods_dir, self.current_list())
        self._loading = False
        self._mods_loaded = True
        self._gate_nav(True)
        self.busy(False)
        self.index_scope = (
            "full" if data.get("scan_pack") == self.current_list() else "custom"
        )
        self.screens["mods"].show_ready()
        self._build_model()
        status = self.session.sync_status()
        if self.model and not self.model.get("base_paths") and not status.in_sync:
            self.say(
                "Base data skipped: openmw.cfg describes %s, not %s."
                % (status.cfg_pack or "another pack", status.selected)
            )
        if self._packs_loaded:
            self.screens["packs"].populate(self.packs)
        if data["toml_error"]:
            self._finish_progress("TOML parse problem: " + data["toml_error"])
        else:
            self._finish_progress(
                "Loaded %d data paths, %d content entries."
                % (len(self.cfg_data), len(self._cfg_content))
            )
        GLib.idle_add(self._settle_migration)
        return False

    def _mods_failed(self, gen, message):
        if gen != self._mods_gen:
            self._release_stale_mods()
            return False
        self._loading = False
        self._gate_nav(True)
        self.busy(False)
        self.screens["mods"].show_failed(message)
        self._finish_progress("Could not read configuration: " + message)
        after = getattr(self, "_after_migration", None)
        self._after_migration = None
        if callable(after):
            GLib.idle_add(after)
        return False

    def invalidate_mods(self):
        """Force step 3 to re-read files on the next visit."""
        self._mods_loaded = False
        self._mods_gen += 1
        self.invalidate_caches()

    def goto(self, key):
        """Switch step. Disk reads happen lazily, per step."""
        if self._loading:
            # Previous stays alive during a step-3 read (brief 35): leaving mods
            # revokes the in-flight answer so it cannot fill a step the user left.
            if self.stack.get_visible_child_name() == "mods" and key != "mods":
                self._mods_gen += 1
            else:
                self.say("Still loading - please wait.")
                return
        if key == "mods" and not self.current_list():
            self.say("Select an installed mod pack first.")
            return
        if key == "mods":
            from momw_integrator import momw_api

            if not momw_api.catalog():
                self.say("List data has not been fetched yet - finish loading on step 2.")
                return
        self.stack.set_visible_child_name(key)
        titles = dict(STEPS)
        idx = [k for k, _ in STEPS].index(key) + 1
        label = titles[key]
        if key == "mods":
            name = self.current_list()
            if name:
                label += " (%s)" % self.pack_title(name)
        self.hb.set_subtitle("Step %d of %d - %s" % (idx, len(STEPS), label))
        if key == "paths":
            self.refresh_rules_status()
            self.check_mlox_update()
        if key == "packs":
            self.ensure_packs()
        if key == "mods":
            if self._mods_loaded:
                self._sync_actions()
            else:
                # Do not guess the state before the config is read.
                self.screens["mods"].show_loading()
            self.ensure_mods()

    def _key(self, _w, event):
        ctrl = event.state & Gdk.ModifierType.CONTROL_MASK
        k = event.keyval
        if (
            ctrl
            and k in (Gdk.KEY_f, Gdk.KEY_F)
            and self.stack.get_visible_child_name() == "mods"
        ):
            self.screens["mods"].focus_search()
            return True
        if ctrl and k in (Gdk.KEY_z, Gdk.KEY_Z):
            self.screens["mods"].undo()
            return True
        if k == Gdk.KEY_F5 and not self._loading:
            self.refresh_all(keep_screen=True)
            return True
        return False

    def _quit(self, *_):
        self.window_state.flush()
        if self._job:
            self._job.cancel()
        Gtk.main_quit()

    # ---------- state ----------
    def current_list(self):
        return self.settings["active_list"] or ""

    def _require_sync(self, operation):
        status = self.session.sync_status()
        if status.in_sync:
            return True
        self.say(
            "%s blocked: %s is out of sync with openmw.cfg (%s) - "
            "run Refresh Baseline on step 2."
            % (operation, status.selected or "selection", status.cfg_pack)
        )
        screen = self.screens.get("packs")
        hook = getattr(screen, "refresh_rebuild_state", None)
        if callable(hook):
            hook()
        return False

    def _after_select(self, status):
        if status.in_sync:
            self.say("Active pack: " + status.selected)
        else:
            self.say(
                "Active pack: %s - out of sync with openmw.cfg (%s); "
                "Refresh Baseline required before applying changes."
                % (status.selected or "(none)", status.cfg_pack)
            )
        screen = self.screens.get("packs")
        hook = getattr(screen, "refresh_rebuild_state", None)
        if callable(hook):
            hook()
        states = getattr(screen, "refresh_pack_states", None)
        if callable(states):
            states()

    def custom_index_ready(self):
        """Custom plugin locations are known only after a scan has run."""
        return bool(self.custom_lists.cache.get("mods"))

    def pack_configured(self, pack):
        """Configured verdict from the SAME cfg reading the footer's sync
        verdict uses (session.last_cfg_data). None when no reading exists yet:
        absence of evidence is unknown, never a guessed "not configured"."""
        ml = next((m for m in self.packs if m.name == pack), None)
        if not ml or not ml.root:
            return False
        data = self.session.last_cfg_data
        if data is None:
            return None
        prefix = ml.root + os.sep
        return any(p.startswith(prefix) for p in data)

    def add_custom_pack(self, name, title=""):
        if not self.settings.add_custom_pack(name, title):
            self.say("Invalid list name: use lowercase letters, digits, dot, dash.")
            return False
        self.refresh_all(keep_screen=True)
        return True

    def forget_custom_pack(self, name):
        self.settings.forget_custom_pack(name)
        if self.session.active_list == name:
            self.session.clear()
            self.model = None
        self.refresh_all(keep_screen=True)
        self.say("Forgot list name: " + name)

    def refresh_all(self, keep_screen=False, then=None):
        """Invalidate everything and reload only the step being shown."""

        self._packs_loaded = False
        self.invalidate_mods()
        self.custom_lists.load()
        self.custom_lists.set_active_pack(self.current_list())
        target = then or self.stack.get_visible_child_name() or "paths"
        if target == "packs":
            self.ensure_packs()
        self.goto(target)

    def _sync_actions(self):
        name = self.current_list()
        self.screens["mods"].set_pack(
            name,
            self.pack_configured(name),
            bool(self.tools.get("configurator")),
            bool(self.tools.get("umo")),
        )
        self.refresh_rules_status()

    def refresh_rules_status(self):
        st = rule_paths.status(pack=self.current_list(), on_mlox=self._mlox_probed)
        self._mlox_pending = st["mlox"]["state"] == "pending"
        self.screens["mods"].set_rules_ready(
            st["ready"], st["missing"], st.get("mlox")
        )
        return st

    def _mlox_probed(self, _result):
        # Only a pending probe owes a re-refresh; a cache hit must not
        # schedule another one (idle loop).
        if getattr(self, "_mlox_pending", False):
            self._mlox_pending = False
            GLib.idle_add(self._refresh_rules_idle)

    def _refresh_rules_idle(self):
        # idle_add re-arms any callback that does not return False;
        # refresh_rules_status returns the status dict (owner 12-13 hang).
        self.refresh_rules_status()
        return False

    def _mark_startup_done(self):
        self._startup_done = True
        return False

    def check_mlox_update(self):
        """Once per process: ask upstream whether a newer mlox release exists.

        Triggered only when the Paths screen opens AFTER startup, never on the
        boot navigation: the event-route gates boot the App offline (sometimes
        with empty settings, landing on Paths) and assert zero network calls.
        The answer only renames/re-arms the Download MLOX button; an offline
        or drifted response claims nothing (update_available stays None).
        """
        if not getattr(self, "_startup_done", False):
            return
        if getattr(self, "_mlox_update_checked", False):
            return
        if not getattr(self, "_net_available", True):
            return
        self._mlox_update_checked = True

        def work():
            mlox_cli.fetch_latest()
            GLib.idle_add(self._mlox_update_ready)

        threading.Thread(target=work, daemon=True).start()

    def _mlox_update_ready(self):
        self.screens["paths"].refresh_rule_state()
        return False

    def _net_idle_guard(self):
        """Shared precondition for the network jobs: online and not busy.

        Says the reason and returns False when the job must not start.
        """
        if not getattr(self, "_net_available", True):
            self.say(OFF_TIP, "warn")
            return False
        if self.is_busy():
            self.say("Busy - wait for the current task to finish.")
            return False
        return True

    def pull_rules(self, group):
        """Download one rule group in a worker thread, driving the progress bar."""
        if not self._net_idle_guard():
            return
        key = "mlox_dir" if group == "mlox" else "order_dir"
        dest = self.screens["paths"].rows[key].value()
        if not dest:
            self.say("Set the %s folder first." % key.replace("_", " "))
            return
        self.settings[key] = dest
        self.settings.save()
        self._pulling = True
        self._gate_nav(False)
        self.busy(True)
        label = rules_updater.LABELS.get(group, group)
        self._job_note("Pulling " + label, 0.0)

        def report(done, total, name):
            GLib.idle_add(
                self._job_note,
                "Pulling %s (%d/%d)" % (name, done, total),
                done / max(1, total),
            )

        def work():
            ok, results = False, [(group, False, "pull did not complete")]
            try:
                ok, results = rules_updater.pull(group, dest, report)
            finally:
                GLib.idle_add(self._pull_done, group, ok, results)

        threading.Thread(target=work, daemon=True).start()

    def download_mlox(self):
        """Install the mlox CLI in a worker thread (variant A, owner 12-13).

        The binary lands in ~/.local/bin (no path dialog, owner decision
        12-13); detection and the Sort gate re-probe afterwards.
        """
        if not self._net_idle_guard():
            return
        self._pulling = True
        self._gate_nav(False)
        self.busy(True)
        self._job_note("Downloading MLOX 1.1.5", 0.0)

        def report(done, total):
            # A queued progress note must not outlive the download: once _pulling
            # is False the finish message owns the surfaces (owner 12-13 hang).
            if not getattr(self, "_pulling", False):
                return False
            GLib.idle_add(
                self._job_note,
                "Downloading MLOX (%d/%d MB)" % (done >> 20, total >> 20),
                done / total if total else 0.0,
            )

        def work():
            path, error = "", "download did not complete"
            try:
                path, error = mlox_cli.download(progress=report)
            finally:
                GLib.idle_add(self._download_mlox_done, path, error)

        threading.Thread(target=work, daemon=True).start()

    def _download_mlox_done(self, path, error):
        self._pulling = False
        self._gate_nav(True)
        self.busy(False)
        # The download note lives in the background header label too; clear it
        # so "Downloading MLOX (93/93 MB)" cannot linger after the finish.
        self._catalog_say("")
        if path:
            self._finish_progress("MLOX installed and verified: " + path)
        else:
            # The Download button stays active: clicking it again is the Retry.
            self._finish_progress("MLOX download failed: " + error, "error")
        self.screens["paths"].refresh_rule_state()
        self.refresh_rules_status()
        return False

    def is_busy(self):
        return (
            self._loading
            or self._pulling
            or self._scanning
            or self._sorting
            or getattr(self, "_tasking", False)
        )

    def run_sort_async(self, on_done):
        """Dry-run sort off the UI thread, with progress and gated navigation."""
        if self.is_busy():
            self.say("Busy - wait for the current task to finish.")
            return
        self._sorting = True
        self._gate_nav(False)
        self.busy(True)
        self._set_progress(0.0, "Sorting (dry-run)")

        def report(fraction, label):
            GLib.idle_add(self._set_progress, fraction, label)

        def work():
            try:
                result = pipeline.run(progress=report)
            except (OSError, ValueError) as exc:
                GLib.idle_add(self._sort_failed, str(exc))
                return
            GLib.idle_add(self._sort_ready, result, on_done)

        threading.Thread(target=work, daemon=True).start()

    def _sort_ready(self, result, on_done):
        self._sorting = False
        self._gate_nav(True)
        self.busy(False)
        note = "Dry-run ready: %d blocks." % result.stats["blocks"]
        stuck = result.stats.get("nearend_base") or []
        if stuck:
            note += (
                " %d [NearEnd] entry(ies) are base paths and cannot be moved "
                "by insert blocks." % len(stuck)
            )
        warnings = getattr(result, "warnings", []) or []
        if warnings:
            note += " " + " ".join(warnings)
        self._finish_progress(note, "warn" if warnings else "")
        on_done(result)
        return False

    def _sort_failed(self, message):
        self._sorting = False
        self._gate_nav(True)
        self.busy(False)
        self._finish_progress("Sort failed: " + message)
        return False

    def _pull_done(self, group, ok, results):
        self._pulling = False
        self._gate_nav(True)
        self.busy(False)
        self._catalog_say("")
        failed = {}
        for n, good, d in results:
            if not good:
                failed.setdefault(d, []).append(n)
        phrases = [
            "%s (%s)" % (reason, ", ".join(names))
            for reason, names in failed.items()
        ]
        if ok:
            self._finish_progress(
                "Pulled %s: %s"
                % (
                    rules_updater.LABELS.get(group, group),
                    ", ".join(n for n, _g, _d in results),
                )
            )
        elif any(good for _n, good, _d in results):
            self._finish_progress(
                "Pull partially failed: " + "; ".join(phrases), "warn"
            )
        else:
            self._finish_progress("Pull failed: " + "; ".join(phrases), "error")
        self.screens["paths"].refresh_rule_state()
        self.refresh_rules_status()
        return False

    def select_pack(self, name):
        if name != self.current_list():
            # A pack change revokes any in-flight step-3 read (brief 35).
            self._mods_gen += 1
        status = self.session.select(name)
        self.custom_lists.set_active_pack(name)
        if self.model and self.model.get("name") != name:
            self.model = None
            self._mods_loaded = False
            self.index_scope = "custom"
            self.invalidate_caches()
        if self._mods_loaded:
            self._build_model()
        self._after_select(status)

    def _base_paths_for(self, name, cfg_data, cfg_content):
        return model.base_paths_for(
            self.packs, self.mods_dir, name, cfg_data, cfg_content
        )

    def _build_model(self, only=None):
        name = self.current_list()
        if not name:
            return
        self.root_dir, self.replace_index, self.model = model.build_model(
            name, self.packs, self.mods_dir, self.settings.data,
            self.cfg_data, self._cfg_content, self._remove_data, self._remove_content,
            getattr(self, "replace_pairs", []), self.custom_lists,
            self.model, self.pending_edits(),
        )
        self._label_moved()
        self._sync_actions()
        if only == "base_paths" and getattr(self, "index_scope", "custom") == "full":
            self.screens["mods"].load()
        else:
            self.screens["mods"].load(only=only)
        self.screens["mods"].refresh_pending()

    def _label_moved(self):
        """MOVED labels from the generator's own NearEnd set and order logic."""
        m = self.model
        if not m:
            return
        moved_data, moved_plugins = {}, {}
        if m["base_paths"] or m["base_content"]:
            try:
                moved_data, moved_plugins = pipeline.moved_base_entries(
                    m["name"], m["base_paths"], m["base_content"],
                    m["base_plugins"],
                    [p for p in m["custom_paths"]
                     if p not in m["custom_off_paths"]],
                    [n for n in m["custom_plugins"]
                     if n not in m["custom_off_plugins"]],
                )
            except (OSError, ValueError):
                # Missing rules/state leave the labels unknown, never a verdict.
                pass
        m["moved_data"] = moved_data
        m["moved_plugins"] = moved_plugins

    def reload_mods(self, quiet=False):
        self.invalidate_mods()
        if self.stack.get_visible_child_name() == "mods":
            self.ensure_mods()
        elif not quiet:
            self.say("Lists will be re-read on the next visit to step 3.")

    # ---------- indexing ----------

    def custom_summary(self):
        return custom_scan.custom_summary(self.custom_lists)

    def _require_mods_dir(self):
        """False (with a message) when a job is running or step 1 is unset."""
        if self.is_busy():
            self.say("Busy - wait for the current task to finish.")
            return False
        if not self.mods_dir:
            self.say("Set the mods folder on step 1 first.")
            return False
        return True

    def scan_custom_mods(self):
        """Update the custom list through umo, then walk it and re-snapshot.

        Mirrors update_pack: flags modal first, Run in the terminal, and only then
        the folder scan. The custom list lives in mods_dir/custom, which umo fills
        as custom/umo.
        """
        if not self._require_mods_dir():
            return
        if not self._require("umo", "umo"):
            return
        pack = "custom"
        if not self._confirm_umo(pack, "Update"):
            self.say("Update cancelled.")
            return
        self._run_terminal(
            "Update custom mods",
            self.umo_command("install", pack),
            self._after_custom_update,
            note="Runs umo install for the custom list. Afterwards custom/umo is "
            "walked again and newly appeared mods are grouped as New.",
        )

    def remove_custom_mods(self, targets):
        """Remove whole custom/umo mods through umo; disk deletion is opt-in.

        targets is [(mod name, absolute mod folder)]. The confirmation lists
        every target; consent runs one umo remove per mod through the same
        terminal path as Update custom mods. Only after a clean umo exit does
        the explicit checkbox allow permanent deletion of the mod folder and
        its cached archive, under the guarded two-root plan.
        """
        if not self._require_mods_dir():
            return
        if not self._require("umo", "umo"):
            return
        from gui.screens.mods_dialogs import UmoRemoveDialog

        dlg = UmoRemoveDialog(self, targets)
        answer = dlg.run()
        delete_disk = dlg.delete_check.get_active()
        dlg.destroy()
        if answer != Gtk.ResponseType.OK:
            self.say("Remove cancelled.")
            return
        command = " && ".join(
            self.umo_command("remove", "custom", mod=name)
            for name, _path in targets
        )

        def refused():
            if delete_disk:
                self.say(
                    "umo did not finish successfully - nothing was moved "
                    "to the trash."
                )

        self._run_terminal(
            "Remove with umo",
            command,
            lambda: self._after_custom_remove(targets, delete_disk),
            note="Runs umo remove for each listed mod, then walks custom/umo "
            "again. openmw.cfg and momw-customizations.toml are left untouched; "
            "Rebuild Config is owed afterwards.",
            on_bad=refused,
        )

    def _after_custom_remove(self, targets, delete_disk=False):
        """umo remove exited 0: optional guarded trash move, then rescan."""
        if not delete_disk:
            self._finish_custom_remove(targets, report_survivors=True)
            return
        approved, refused = commands.deletion_plan(
            targets, self.mods_dir, self.settings["momw_cache_dir"]
        )

        def work():
            results = []
            try:
                for _name, paths in approved:
                    for path in paths:
                        try:
                            results.append(self._delete_one(path))
                        except Exception as exc:
                            # EACCES and friends reach the user, not the log.
                            results.append((path, "failed", str(exc)))
            except Exception as exc:
                # Whatever happens, return a result so busy is released.
                results.append(("", "failed", str(exc)))
            return results

        def done(results):
            lines = [
                "%s: %s" % (path, status + (" (%s)" % reason if reason else ""))
                for path, status, reason in results
            ]
            lines += ["%s: refused (%s)" % (name, why) for name, why in refused]
            self._finish_custom_remove(targets, report_survivors=False)
            self.say("Moved to trash - " + "; ".join(lines))

        self.run_task("Moving mod folders to trash", work, done)

    def _delete_one(self, path):
        """Move one guarded path to the trash, reusing the pack-card builder."""
        if not os.path.exists(path):
            return path, "not found", ""
        command, _title = commands.remove_command(
            path, os.path.basename(path), "trash"
        )
        argv = sandbox.host_command(["bash", "-c", command])
        proc = subprocess.run(argv, capture_output=True, text=True)
        if proc.returncode != 0:
            return path, "failed", (
                proc.stderr.strip() or "exit code %d" % proc.returncode
            )
        if os.path.exists(path):
            return path, "failed", "still present after gio trash"
        return path, "trashed", ""

    def _finish_custom_remove(self, targets, report_survivors):
        """Rescan like Update custom mods and owe the rebuild debt."""
        # Removed mods can orphan their rules; offer Adapt once the rescan
        # rebuilds the model, not before the disk walk confirms the removal.
        self._adapt_after_scan = True
        self._after_custom_update()
        pack = self.current_list()
        if pack:
            from momw_integrator import freshness

            # Removing custom mods changed the disk: owe every site (brief 35).
            freshness.tracker().invalidate(pack)
            baseline_store.invalidate(pack)
            screen = self.screens.get("packs")
            hook = getattr(screen, "refresh_rebuild_state", None)
            if callable(hook):
                hook()
        if report_survivors:
            survived = [path for _name, path in targets if os.path.isdir(path)]
            if survived:
                # exit 0 with the folder still on disk is not a clean removal.
                self.say(
                    "umo exited 0, but these folders are still on disk: "
                    + ", ".join(survived)
                )

    def _after_custom_update(self):
        """umo finished: drop the signature cache so every folder is walked again."""
        self.index_scope = "custom"
        self._packs_loaded = False
        self._goto_mods_after_scan = True
        self.invalidate_caches()
        cl = self.custom_lists
        if cl is not None:
            custom_scan.reset_cache(cl)
        self._run_custom_scan()

    def _run_custom_scan(self):
        """Incremental walk: only mod folders whose signature changed."""
        if not self._require_mods_dir():
            return
        self._scanning = True
        self.index_scope = "custom"
        self._gate_nav(False)
        self.busy(True)
        self._set_progress(0.0, "Checking custom mod folders")
        cache = self.custom_lists.cache

        def work():
            try:
                result = scan_incremental(
                    self.mods_dir, cache, lambda i, t: self._scan_q.put(("p", (i, t)))
                )
            except Exception as exc:
                # A dead worker would leave the app busy forever; the failure
                # must reach the dialog, not stay in the log.
                self._scan_q.put(("custom_error", str(exc)))
                return
            self._scan_q.put(("custom", result))

        threading.Thread(target=work, daemon=True).start()
        if self._scan_poll is None:
            self._scan_poll = GLib.timeout_add(120, self._scan_drain)

    def _scan_drain(self):
        done = False
        payload = None
        kind_done = ""
        try:
            while True:
                kind, data = self._scan_q.get_nowait()
                if kind == "p":
                    i, t = data
                    self._set_progress(
                        i / max(1, t), "Checking custom mods %d/%d" % (i, t)
                    )
                else:
                    kind_done, payload = kind, data
                    done = True
        except queue.Empty:
            pass
        if not done:
            return True
        assert payload is not None
        self._scan_poll = None
        self._scanning = False
        self._gate_nav(True)
        self.busy(False)
        self.invalidate_caches()
        explicit = getattr(self, "_goto_mods_after_scan", False)
        if explicit:
            self._goto_mods_after_scan = False
        if kind_done == "custom":
            merged, note = custom_scan.apply_scan(
                self.custom_lists, payload, self.model, self.current_list()
            )
            # Rebuild before follow: reachability must be judged against the
            # fresh path lists, not the pre-scan model whose custom_paths still
            # miss every scanned folder on a cold cache.
            self._build_model()
            if merged:
                # Base homes only arrive now; bring their plugins along at once.
                self.follow_path_blocks("remove_data", False, patch=False)
                self.screens["mods"].refresh_pending()
            self.screens["packs"].set_index_status(self.custom_summary())
            screen = self.screens["mods"]
            fresh_n = len(getattr(screen, "fresh_paths", ()) or ())
            fresh_p = len(getattr(screen, "fresh_plugins", ()) or ())
            if fresh_n or fresh_p:
                note += " New: %d path(s), %d plugin(s)." % (fresh_n, fresh_p)
            self._finish_progress(note)
            if getattr(self, "_adapt_after_scan", False):
                self._adapt_after_scan = False
                # A removal changes custom content, not the base fingerprint
                # the anti-nag guard watches, so lift the silence explicitly.
                self._migration_silence = False
                self.maybe_offer_migration()
            elif getattr(self, "_migration_deferred", False):
                # The cold-cache offer waited for this scan; re-validate now
                # that the custom side of the plugin index is known.
                self._migration_deferred = False
                self.maybe_offer_migration()
        else:
            self._finish_progress("Custom scan failed: " + payload)
        if explicit:
            self.goto("mods")
        outcome = self._custom_scan_outcome(kind_done, payload)
        if outcome is not None:
            if explicit:
                GLib.idle_add(self._show_custom_result, outcome)
            elif not self.settings["custom_offer_answered"]:
                GLib.idle_add(self._offer_custom_update, outcome)
        return False

    def _custom_scan_outcome(self, kind_done, payload):
        """Three-case empty-state classification (brief 14); None = nothing to report."""
        if kind_done == "custom_error":
            return ("error", (payload,))
        if self.custom_index_ready():
            return None
        missing, errors = custom_scan.roots_status(self.mods_dir)
        if errors:
            return ("error", tuple(errors))
        if missing:
            return ("missing", tuple(missing))
        return ("empty", ())

    def _offer_custom_update(self, outcome=None):
        """The walk found no custom mods: offer the umo update, not blank tabs."""
        kind, detail = outcome or ("empty", ())
        dlg = NoCustomModsDialog(self, kind, detail)
        answer = dlg.run()
        dlg.destroy()
        # Any answer spends the one automatic offer. Written here, not on
        # show: a crash before the answer must not burn the only chance.
        self.settings["custom_offer_answered"] = True
        self.settings.save()
        if answer == Gtk.ResponseType.OK:
            self.scan_custom_mods()
        return False

    def _show_custom_result(self, outcome):
        """Explicit Update finished empty: report the reason, never re-offer."""
        kind, detail = outcome
        dlg = NoCustomModsDialog(self, kind, detail, offer=False)
        dlg.run()
        dlg.destroy()
        return False

    # ---------- commands ----------
    def umo_command(self, action, pack="", mod=""):
        return commands.umo_command(self.tools, self.settings, action, pack, mod=mod)

    def configurator_command(self, pack, baseline_refresh=False):
        return commands.configurator_command(
            self.tools, self.settings, self.mods_dir, pack, baseline_refresh
        )

    def _confirm_umo(self, pack, action):
        from gui.screens.flags import UmoFlagsDialog

        dlg = UmoFlagsDialog(self, pack, action)
        answer = dlg.run()
        dlg.destroy()
        return answer == Gtk.ResponseType.OK

    def _confirm_config(self, pack, baseline=False):
        from gui.screens.flags import ConfiguratorFlagsDialog

        dlg = ConfiguratorFlagsDialog(self, pack, baseline=baseline)
        answer = dlg.run()
        dlg.destroy()
        return answer == Gtk.ResponseType.OK

    @staticmethod
    def _artifact_stamp(path):
        return commands.artifact_stamp(path)

    def _run_terminal(
        self,
        title,
        command,
        on_ok,
        note="",
        artifact=None,
        on_partial=None,
        capture_log=False,
        log_check=None,
        on_bad=None,
        verdict_alone=False,
    ):
        if self._job:
            self.say("A terminal job is already running.")
            return
        dlg = TerminalProgressDialog(self.win, title, note)
        before = self._artifact_stamp(artifact) if artifact else None

        def done(code, error):
            dlg.destroy()
            self.busy(False)
            job, self._job = self._job, None
            after = self._artifact_stamp(artifact) if artifact else None
            artifact_changed = bool(artifact and after is not None and after != before)
            # Lazy side effects: the partial-sync poll and the log classifier only
            # run on a non-zero exit. The classifier still runs when the artifact
            # changed, because a validator-only finding plus a produced artifact is
            # an ok, while a fatal tool failure must stay a failure. An interrupted
            # run (code None) has no exit status, so neither runs and no cfg evidence
            # can upgrade it - completeness is never inferred from cfg (brief 05).
            partial_ok = False
            verdict = ""
            if code is not None and code != 0:
                if on_partial is not None:
                    partial_ok = bool(on_partial())
                if not partial_ok and capture_log and log_check is not None and job is not None:
                    verdict = log_check(job.read_log())
            outcome, message = classify_outcome(
                title, code, error, artifact_changed, partial_ok, verdict,
                verdict_alone=verdict_alone,
            )
            if outcome == "incomplete" and artifact:
                message += " openmw.cfg was not rebuilt."
            self._last_outcome = outcome
            self.say(message)
            if outcome in ("ok", "warn"):
                on_ok()
                if outcome == "warn":
                    # Keep the warning visible over whatever on_ok reported.
                    self.say(message)
            else:
                if on_bad is not None:
                    on_bad()
                self.refresh_all(keep_screen=True)

        self._job = TerminalJob(
            title,
            self.settings["tools_pack"],
            command,
            done,
            self.tools.env_path(),
            capture_log=capture_log,
        )
        dlg.connect_cancel(self._job.cancel)
        dlg.show_all()
        self.busy(True)
        if not self._job.start():
            dlg.destroy()
            self.busy(False)
            self._job = None

    def _require(self, key, label):
        if commands.has_tool(self.tools, key):
            return True
        self.say("%s not found inside the tools pack - fix step 1." % label)
        self.goto("paths")
        return False

    # ---------- workflow ----------
    def install_pack(self, pack):
        if not self._require("umo", "umo"):
            return
        if not self._confirm_umo(pack, "Install"):
            self.say("Install cancelled.")
            return
        self.session.select(pack)
        if not self.settings["umo_ready"]:
            self._run_terminal(
                "umo setup",
                self.umo_command("setup"),
                lambda: self._after_setup(pack),
                note="First run: authorise umo in the browser, then set the "
                "mods and cache folders. Install starts afterwards.",
            )
        else:
            self._umo_install(pack)

    def _after_setup(self, pack):
        self.settings["umo_ready"] = True
        self.settings.save()
        self._umo_install(pack)

    def _pack_root(self, pack):
        return commands.pack_root(self.packs, self.settings["mods_dir"], pack)

    def _after_umo(self, pack, pair=None):
        """Record what the update changed, then redraw from the freshly stamped pair.

        Order matters: _after_pack_job calls mark_installed(), which writes the
        pair into the cache. Reading it beforehand returns the pre-update
        verdict, which is why the button used to flip only after leaving step 2
        and coming back. The disk delta is still taken first, before anything
        re-reads the tree.
        """
        from momw_integrator import freshness

        rule_paths.ensure_pack_rules(pack)
        freshness.tracker().poll(pack, self._pack_root(pack))
        # Update changed the disk: invalidate this pack's baseline and
        # rebuild debt for EVERY site, not just the active one (brief 35).
        freshness.tracker().invalidate(pack)
        baseline_store.invalidate(pack)
        self._after_pack_job(pack, pair)
        from momw_integrator import momw_api

        # The ModList objects still carry pre-job installed flags; re-check the
        # disk so the redrawn card becomes selectable and offers Remove.
        if momw_api.catalog():
            self._packs_from_catalog()
        screen = self.screens.get("packs")
        mark = getattr(screen, "mark_updated", None)
        if callable(mark):
            mark(pack)
        elif screen is not None and getattr(self, "packs", None):
            screen.populate(self.packs)
        hook = getattr(screen, "refresh_rebuild_state", None)
        if callable(hook):
            hook()

    def _umo_job(self, pack, title, note=""):
        """Stamp pair + baseline mark BEFORE umo runs, then the terminal job.

        The stamp pair is captured before the run: a successful Update records
        the version it started from, not whatever the site shows when the job
        finishes (brief 27). The baseline is taken before umo touches anything,
        so the delta afterwards is exactly what this update brought in.
        """
        from momw_integrator import freshness, momw_api

        pair = momw_api.current_pair(pack)
        freshness.tracker().mark(pack, self._pack_root(pack))
        self._run_terminal(
            title + " " + pack,
            self.umo_command("install", pack),
            lambda: self._after_umo(pack, pair),
            on_partial=lambda: freshness.tracker().poll(pack, self._pack_root(pack)),
            capture_log=True,
            log_check=run_log.umo_current,
            verdict_alone=True,
            note=note,
        )

    def update_pack(self, pack):
        if not pack or not self._require("umo", "umo"):
            return
        if not self._confirm_umo(pack, "Update"):
            self.say("Update cancelled.")
            return
        self.session.select(pack)
        self._umo_job(pack, "Update")

    def _umo_install(self, pack):
        self._umo_job(
            pack,
            "Install",
            note="Without Nexus Premium, click Slow Download in every "
            "browser tab that opens.",
        )

    def _preflight_ok(self, pack, allow_missing=False):
        """Block a configurator job whose TOML would duplicate a content entry.

        Rebuilds base - removeContent + inserts with the MergeDialog simulator and
        refuses to start when a name repeats, naming the plugin and both sources.

        A missing baseline FILE is unknown, not a clean pass (brief 23): Rebuild
        cannot verify duplicates without it and owes a Refresh Baseline first. The
        Refresh path passes allow_missing=True because it captures the base and
        applies no TOML. An existing-but-empty content list is a real answer.
        """
        snap = baseline_store.load(pack)
        if snap is None:
            if allow_missing:
                return True
            dlg = Gtk.MessageDialog(
                transient_for=self.win, modal=True,
                message_type=Gtk.MessageType.WARNING, buttons=Gtk.ButtonsType.OK,
                text="No baseline captured - cannot check duplicates")
            dlg.format_secondary_text(
                "%s has no baseline snapshot, so the duplicate-content check "
                "cannot run. Run Refresh Baseline first to capture the clean pack "
                "order, then Rebuild Config." % pack)
            dlg.run()
            dlg.destroy()
            self.say("Rebuild blocked: no baseline for %s; run Refresh Baseline first."
                     % pack)
            return False
        base_content = list(snap.get("content") or [])
        if not base_content:
            return True
        dups = preflight.duplicate_content(
            base_content, self.settings["customizations"], pack)
        if not dups:
            return True
        lines = ["The customization file would write a duplicate content entry, "
                 "which momw-configurator / delta_plugin reject:", ""]
        for name, sources in dups:
            lines.append("  %s  (%s)" % (name, "; ".join(sources) or "insert"))
        model = self.model or {}
        homes = model.get("plugin_homes") if model.get("name") == pack else None
        collisions = preflight.data_collisions(homes, self.mods_dir)
        if collisions:
            lines += ["", "Hint - same plugin in two mod folders (unfinished mod "
                      "swap; OpenMW resolves it by data= priority):"]
            for name, tops in sorted(collisions.items()):
                lines.append("  %s  (%s)" % (name, ", ".join(tops)))
        lines += ["", "Re-run Sort and Apply to regenerate the insert blocks, "
                  "then rebuild."]
        dlg = Gtk.MessageDialog(
            transient_for=self.win, modal=True,
            message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.OK,
            text="Duplicate content entry - job blocked")
        dlg.format_secondary_text("\n".join(lines))
        dlg.run()
        dlg.destroy()
        self.say("Rebuild blocked: duplicate content entry in the TOML.")
        return False

    def _pack_gate_ok(self, pack):
        """False when no pack is selected (naming step 2) or the veto blocks."""
        if not pack:
            self.say("Select a mod pack on step 2 first.")
            self.goto("packs")
            return False
        return self._openmw_veto_ok()

    def refresh_baseline(self, pack, confirm=True):
        """Capture the clean pack order with --no-customizations, exactly once.

        The clean run is the only way to observe base order, because removeData
        and removeContent erase entries along with their positions. openmw.cfg
        is left describing the pack without customizations; Rebuild Config on
        step 3 reapplies the TOML when the user decides to.

        Success needs both pieces of evidence: the log must show the load-order
        line plus at most a validator-only finding, and the openmw.cfg artifact
        must actually have been produced. A rewritten cfg alone does not prove
        the run was sound, because the tooling runs after the write.
        """
        if not self._pack_gate_ok(pack):
            return
        if not self._version_gate_ok(pack, "Refresh Baseline"):
            return
        if not self._require("configurator", "momw-configurator"):
            return
        if not self._preflight_ok(pack, allow_missing=True):
            return
        if confirm and not self._confirm_config(pack, baseline=True):
            self.say("Refresh cancelled.")
            return
        self.session.select(pack)

        from momw_integrator import freshness

        self._run_terminal(
            "Refresh Baseline " + pack,
            self.configurator_command(pack, baseline_refresh=True),
            lambda: self._after_baseline(pack),
            note="Runs with --no-customizations to capture the clean pack order. "
            "openmw.cfg is left without customizations; Rebuild Config on step 3 "
            "reapplies momw-customizations.toml.",
            artifact=commands.cfg_file(self.settings),
            capture_log=True,
            log_check=run_log.configurator_ok,
            on_bad=lambda: freshness.tracker().reopen(pack),
        )

    def _reload_packs(self):
        """Drop the caches and refresh the packs screen; returns its hook."""
        self._packs_loaded = False
        self.invalidate_mods()
        screen = self.screens.get("packs")
        hook = getattr(screen, "refresh_rebuild_state", None)
        if callable(hook):
            hook()
        return hook

    def _after_baseline(self, pack):
        snap = baseline_store.capture(pack, self.mods_dir)
        if snap is None:
            self.say("Baseline not captured: openmw.cfg describes another pack.")
            return
        stale = baseline_store.stale_paths(snap)
        note = "Baseline captured: %d paths, %d plugins." % (
            len(snap["data"]),
            len(snap["content"]),
        )
        if stale:
            note += " %d path(s) still missing on disk." % len(stale)
        self.say(note)
        # Only the baseline run promotes the card order (owner decision, brief 03).
        self.settings.mark_built(pack)
        self.index_scope = "custom"
        hook = self._reload_packs()
        # Owner decision, brief 06: owe the rebuild and move on only on a clean
        # ok; a warn stays on step 2 with its warning and leaves debt untouched.
        if self._last_outcome != "ok":
            return
        from momw_integrator import freshness

        # Brief 05: only a successful run opens Next. Flip the attempt flag here
        # (never at launch) so a failed/interrupted run keeps Refresh Baseline in
        # place of Next; owe then records the outstanding full rebuild.
        freshness.tracker().mark_attempted(pack)
        freshness.tracker().owe(pack)
        if callable(hook):
            hook()
        self.goto("mods")

    def _after_rebuild(self, pack):
        """openmw.cfg carries the customizations again: reload and settle debt."""
        from momw_integrator import freshness

        # End of the Rebuild Config run, so the pack tree and openmw.cfg agree
        # again. This is the only place the rebuild debt is settled: an
        # interrupted run leaves it standing across restarts, which is what
        # keeps the chip and the Refresh Baseline button in place.
        freshness.tracker().acknowledge(pack, self._pack_root(pack))
        self.session.select(pack)
        self._reload_packs()
        self.goto("mods")
        # Auto-landing on step 3 after the final chain job: focus the main window.
        # Never between runs (the next terminal must stay frontmost) or on Next.
        self.win.present()

    def run_configurator(self, pack):
        """Reapply the TOML only, without recapturing the baseline."""
        if not self._pack_gate_ok(pack):
            return
        if not self._version_gate_ok(pack, "Rebuild Config"):
            return
        if not self._require("configurator", "momw-configurator"):
            return
        if not self._preflight_ok(pack):
            return
        if not self._confirm_config(pack):
            self.say("Rebuild cancelled.")
            return
        self.session.select(pack)

        from momw_integrator import freshness

        self._run_terminal(
            "Rebuild Config " + pack,
            self.configurator_command(pack),
            lambda: self._after_rebuild(pack),
            note="You may be asked for openmw-iniimporter and "
            "openmw-navmeshtool paths. Navmesh generation can "
            "take several minutes.",
            artifact=commands.cfg_file(self.settings),
            capture_log=True,
            log_check=run_log.configurator_ok,
            on_bad=lambda: freshness.tracker().reopen(pack),
        )

    def _after_pack_job(self, pack, pair=None):
        """After Install/Update the layout changed: reload, then wait for the user.

        The configurator is deliberately not started here. The pack now carries a
        rebuild debt, which turns Next into Refresh Baseline on step 2; running it
        is the user's decision. Its own completion already moves on to step 3 via
        _after_rebuild, so no extra navigation is needed.
        """
        from momw_integrator import momw_api

        momw_api.mark_installed(pack, pair)
        screen = self.screens.get("packs")
        if screen is not None and hasattr(screen, "_version_done"):
            screen._version_done()
        self._after_select(self.session.select(pack))
        self.index_scope = "custom"
        self._packs_loaded = False
        self.invalidate_mods()

    def remove_pack(self, pack):
        ml = next((m for m in self.packs if m.name == pack), None)
        if not ml or not ml.root:
            self.say("Pack folder not found.")
            return
        dlg = RemoveDialog(self, pack, ml.root)
        answer = dlg.run()
        dlg.destroy()
        if answer == RemoveDialog.TRASH:
            mode = "trash"
        elif answer == RemoveDialog.DELETE:
            mode = "delete"
        else:
            return
        command, title = commands.remove_command(ml.root, pack, mode)
        if self.session.active_list == pack:
            self.session.clear()
            self.model = None

        def done():
            # The pack folder is gone: drop its baseline and debt on every site.
            from momw_integrator import freshness

            freshness.tracker().invalidate(pack)
            baseline_store.invalidate(pack)
            self.refresh_all(then="packs")

        self._run_terminal(
            title,
            command,
            done,
            note="Folder: %s. The terminal closes on success." % ml.root,
        )

    def isdir(self, path):
        return rule_coverage.isdir(path, self._caches)

    def base_rel_keys(self, base_paths):
        return rule_coverage.base_rel_keys(base_paths, self.root_dir, self._caches)

    def base_rule_index(self, base_paths):
        return rule_coverage.base_rule_index(base_paths, self.root_dir, self._caches)

    def invalidate_caches(self):
        rule_coverage.invalidate(self._caches)

    def plugin_locations(self):
        return rule_coverage.plugin_locations(self.model, self.root_dir, self._caches)

    def rule_report(self, force=False):
        return rule_coverage.rule_report(self.model, self.root_dir, self._caches, force)

    def run_after_migration(self, callback):
        """Run callback after the in-flight reload settles and any Adapt closes.

        No reload in flight: run it now, keeping Apply -> prompt synchronous.
        """
        if self._loading:
            self._after_migration = callback
        else:
            callback()

    def _settle_migration(self):
        # Adapt runs its own modal loop here; the follow-up opens only after it
        # returns and destroys the window, so two modals never nest (brief 11).
        self.maybe_offer_migration()
        after = getattr(self, "_after_migration", None)
        self._after_migration = None
        if callable(after):
            GLib.idle_add(after)
        GLib.idle_add(self._auto_custom_scan)
        return False

    def maybe_offer_migration(self):
        """Re-validate rules and custom data paths whenever the pack changes.

        The TOML is an input to momw-configurator, so Refresh baseline and Rebuild
        CFG leave every rule in place while folders may have moved, been renamed
        or lost files. A changed pack fingerprint forces a fresh diagnosis and
        clears the anti-nag guard.
        """
        if not self.model:
            return False
        if not self.session.sync_status().in_sync:
            return False
        # A cold cache knows only base plugins; unscanned custom lines are
        # unknown, not missing, so the offer waits for the scan to land.
        if not self.custom_lists.cache.get("scanned_at"):
            self._migration_deferred = True
            return False
        fingerprint = self._pack_fingerprint()
        if fingerprint != getattr(self, "_pack_seen", None):
            self._pack_seen = fingerprint
            self._migration_prompted = None
            self._migration_silence = False
            report = self.rule_report(force=True)
        else:
            report = self.rule_report()

        problems = [r for r in report if r["status"] != "ok"]
        if not problems:
            return False
        if getattr(self, "_migration_silence", False):
            return False
        signature = "|".join(
            sorted(
                "%s:%s:%s:%s" % (r["field"], r["rule"], r["status"], r["proposal"])
                for r in problems
            )
        )
        if getattr(self, "_migration_prompted", None) == signature:
            return False
        self._migration_prompted = signature

        from gui.screens.rule_migration import RuleAdaptDialog

        dlg = RuleAdaptDialog(self, problems)
        answer = dlg.run()
        # The dialog's own record copies carry the per-row target choices;
        # the cached report records stay untouched for the dismiss signature.
        records = dlg.records
        dlg.destroy()
        if answer != Gtk.ResponseType.OK:
            self.say("Customizations left unchanged.")
            return False

        decisions = []
        for record in records:
            if record["status"] in ("missing", "empty"):
                decisions.append((record["field"], record["rule"], None))
            elif record["proposal"] and record["proposal"] != record["rule"]:
                decisions.append((record["field"], record["rule"], record["proposal"]))
        self.apply_migration(decisions)
        return False

    def apply_migration(self, decisions):
        if not self._require_sync("Adapt"):
            return
        if not decisions:
            self.say("Nothing to adapt.")
            return
        toml = [
            d
            for d in decisions
            if d[0]
            not in (
                rule_migration.PATH_FIELD,
                rule_migration.INSERT_FIELD,
                rule_migration.BASE_FIELD,
            )
        ]
        paths = [d for d in decisions if d[0] == rule_migration.PATH_FIELD]
        inserts = [d for d in decisions if d[0] == rule_migration.INSERT_FIELD]
        base = [d for d in decisions if d[0] == rule_migration.BASE_FIELD]
        if toml:
            rule_migration.apply(
                self.settings["customizations"], toml, self.current_list()
            )
        if inserts:
            rule_migration.apply_inserts(
                self.settings["customizations"], inserts, self.current_list()
            )
        if paths:
            rule_migration.apply_paths(self.custom_lists, paths)
        if base:
            rule_migration.apply_base_remap(
                self.settings["customizations"],
                [(d[1], d[2]) for d in base],
                self.current_list(),
                self.model["base_paths"],
                self.root_dir,
            )
        self.say("Adapted %d entry(ies)." % len(decisions))
        # Stay quiet about whatever is left until the pack itself changes again.
        self._migration_silence = True
        self.invalidate_mods()
        self.ensure_mods()

    def run_task(self, label, work, on_done):
        """Heavy work off the UI thread, with the progress bar and gated nav."""
        if self.is_busy():
            self.say("Busy - wait for the current task to finish.")
            return
        self._tasking = True
        self._gate_nav(False)
        self.busy(True)
        self._set_progress(0.2, label)

        def runner():
            try:
                result = work()
            except (OSError, ValueError) as exc:
                GLib.idle_add(self._task_failed, str(exc))
                return
            GLib.idle_add(self._task_done, result, on_done, label)

        threading.Thread(target=runner, daemon=True).start()

    def _task_done(self, result, on_done, label):
        self._tasking = False
        self._gate_nav(True)
        self.busy(False)
        self._finish_progress(label + ": done.")
        on_done(result)
        return False

    def _task_failed(self, message):
        self._tasking = False
        self._gate_nav(True)
        self.busy(False)
        self._finish_progress("Failed: " + message)
        return False

    def custom_enabled(self, is_path, value):
        return pending_rules.custom_enabled(
            self.model, self.custom_lists, is_path, value
        )

    def pending_edits(self):
        name = self.current_list()
        if getattr(self, "_pending", None) is None or self._pending.pack != name:
            from momw_integrator import plugin_follow as _follow
            _follow.set_active_list(name)
            self.custom_lists.set_active_pack(name)
            self._pending = PendingEdits(name)
        return self._pending

    def _refresh_effective(self):
        # Guard stays here: pending_edits() scopes the follow registries.
        if not self.model:
            return
        pending_rules.refresh_effective(self.model, self.pending_edits())

    def _rel_key(self, path):
        return pending_rules.rel_key(path, self.root_dir)

    def _expand_for_enable(self, values, disk):
        return pending_rules.expand_for_enable(
            values, disk, self.model["base_paths"] if self.model else [], self.root_dir
        )

    def _collapse_for_disable(self, values, pending):
        return pending_rules.collapse_for_disable(
            values, pending, self.model["base_paths"] if self.model else [], self.root_dir
        )

    def set_pending(self, kind, values, enable):
        """Stage edits, then patch only the affected rows. No tree rebuild."""
        m = self.model
        if not m:
            return
        pending = self.pending_edits()
        if kind == "remove_data":
            disabled_now = m["disk_remove_data"]
        elif kind == "remove_content":
            disabled_now = m["disk_remove_content"]
        elif kind == "custom_paths":
            disabled_now = m["disk_off_paths"]
        else:
            disabled_now = m["disk_off_plugins"]

        expanded = []
        if kind == "remove_data":
            if enable:
                # Effective list, not the disk one: after the first expansion the
                # ancestor is already lifted in Pending, so later clicks must see
                # the explicit per-child entries.
                rules, siblings = self._expand_for_enable(values, m["remove_data"])
                if rules:
                    pending.set_many("remove_data", rules, True, disabled_now)
                    if siblings:
                        pending.set_many("remove_data", siblings, False, disabled_now)
                    expanded = rules + siblings
            else:
                cancelled, covered = self._collapse_for_disable(values, pending)
                if cancelled:
                    expanded = cancelled + covered
                    gone = set(covered)
                    values = [v for v in values if self._rel_key(v) not in gone]

        pending.set_many(kind, values, enable, disabled_now)
        self._refresh_effective()
        screen = self.screens["mods"]
        screen.patch_pending(kind, list(values) + expanded)

        if kind in ("remove_content", "custom_plugins") and enable:
            self.refuse_follow(values, kind)

        followed = self.follow_path_blocks(
            kind,
            enable,
            paths_changed=values if kind in ("custom_paths", "remove_data") else None,
        )
        screen.refresh_pending()
        note = "Staged changes: %d" % pending.count()
        if followed:
            note += " (%d plugin(s) followed the path)" % followed
        self.say(note)

    def refuse_follow(self, values, kind=None):
        from momw_integrator import plugin_follow as follow

        return follow.refuse_follow(values, kind)

    def follow_path_blocks(self, kind, enable, patch=True, paths_changed=None):
        if kind not in ("custom_paths", "remove_data"):
            return 0
        m = self.model
        if not m:
            return 0
        if not (m.get("plugin_homes") or {}):
            return 0
        from momw_integrator import plugin_follow as follow

        count, touched = follow.follow_path_blocks(
            m, self.pending_edits(), enable, paths_changed
        )
        if touched:
            self._refresh_effective()
            if patch:
                screen = self.screens["mods"]
                for pk, names in touched.items():
                    screen.patch_pending(pk, names)
        return count

    def drop_pending_entries(self, items):
        """Forget specific staged edits, then restore the affected rows.

        items: [(kind, action, value)]. Files on disk are never touched.
        """
        # Dropping an automatic block is a refusal, not a manual rule: keep it
        # refused across rebuilds until the folder itself is toggled again.
        refused = {}
        for kind, action, value in items:
            if kind in ("remove_content", "custom_plugins") and action == "add":
                refused.setdefault(kind, []).append(value)
        for kind, values in refused.items():
            self.refuse_follow(values, kind)
        pending = self.pending_edits()
        if not items:
            return
        removed = pending.drop_entries(items)
        if not removed:
            self.say("That staged change is already gone.")
            return
        self._refresh_effective()
        screen = self.screens["mods"]
        grouped = {}
        for kind, _action, value in items:
            grouped.setdefault(kind, []).append(value)
        for kind, values in grouped.items():
            screen.patch_pending(kind, values)
        screen.refresh_pending()
        self.say("Staged changes: %d" % pending.count())

    def commit_pending(self):
        if not self._require_sync("Apply"):
            return
        pending = self.pending_edits()
        if pending.is_empty():
            self.say("No staged changes.")
            return
        m = self.model
        if not m:
            return
        count = pending.count()
        data = pending.effective("remove_data", m["disk_remove_data"])
        content = pending.effective("remove_content", m["disk_remove_content"])
        off_paths = pending.effective("custom_paths", m["disk_off_paths"])
        off_plugins = pending.effective("custom_plugins", m["disk_off_plugins"])
        toml_path = self.settings["customizations"]
        cl = self.custom_lists

        def work():
            set_removes(toml_path, data, content, m["name"])
            cl.set_active_pack(m["name"])
            cl.off[True] = set(off_paths)
            cl.off[False] = set(off_plugins)
            cl.flush()
            pending.clear()
            return count

        def done(n):
            self.invalidate_caches()
            self.reload_mods(quiet=True)
            self.say("Applied %d change(s)." % n)

        self.run_task("Applying staged changes", work, done)

    def reject_pending(self):
        pending = self.pending_edits()
        if pending.is_empty():
            self.say("No staged changes.")
            return
        count = pending.count()

        def work():
            pending.clear()
            return count

        def done(n):
            self.reload_mods(quiet=True)
            self.say("Rejected %d staged change(s)." % n)

        self.run_task("Rejecting staged changes", work, done)

    def replacement_for(self, path):
        """Base paths only. A custom entry is never a replacement source."""
        return replacements.match_base(
            path, self.root_dir, getattr(self, "replace_index", [])
        )

    def replacement_for_plugin(self, name):
        return replacements.match_base(name, "", getattr(self, "replace_index", []))

    def _poll_freshness(self, *_args):
        """Look for a landed update when the window regains focus.

        umo runs in the user's own terminal, so there is no exit code to read.
        Coming back to the app is the signal, and only watched packs are
        examined, which keeps this free when no update is in flight.
        """
        from momw_integrator import freshness

        if not freshness.tracker()._watched:
            return False

        def work():
            hits = freshness.tracker().poll_watched()
            if hits:
                GLib.idle_add(self._freshness_changed)

        threading.Thread(target=work, daemon=True).start()
        return False

    def _freshness_changed(self):
        """Surface the pending rebuild without writing anything."""
        screen = self.screens.get("packs")
        if screen is not None and getattr(self, "packs", None):
            screen.populate(self.packs)
            screen.set_index_status(self.custom_summary())
        hook = getattr(screen, "refresh_rebuild_state", None)
        if callable(hook):
            hook()
        self.say("Mod pack changed on disk - run Refresh Baseline, then Rebuild Config.")
        return False

    def _pack_fingerprint(self):
        return pending_rules.pack_fingerprint(self.model, self.root_dir)


def main():
    App()
    Gtk.main()
