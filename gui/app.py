"""Main window: three-step wizard with a statusbar progress bar.

Every command is preceded by its flag dialog, which carries the Run button.
"""

import os
import queue
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from gui.app_status import AppStatus
from gui.app_catalog import AppCatalog
from gui.app_openmw import AppOpenmw
from gui.app_mods import AppMods
from gui.app_custom import AppCustom
from gui.app_rules import AppRules
from gui.app_jobs import AppJobs
from gui.app_pack import AppPack
from gui.app_migration import AppMigration
from gui.app_pending import AppPending
from gui.screens.mods import ModsScreen
from gui.screens.packs import CHECK_TIP, PacksScreen
from gui.screens.paths import PathsScreen
from gui.netwatch import OFF_TIP, NetWatch
from gui.widgets import ensure_card_style, menu_button, vbox
from gui.widgets_popover import popover_box, popover_row, popover_separator
from momw_integrator import pending_rules, rule_coverage, theme
from momw_integrator.config import TOML_PATH
from momw_integrator.session import PackSession
from momw_integrator.settings import Settings
from momw_integrator.state import CustomState
from momw_integrator.tools import ToolSet
from momw_integrator.window_state import WindowState

STEPS = (("paths", "Paths"), ("packs", "Mod Packs"), ("mods", "Mods"))

class App(AppStatus, AppCatalog, AppOpenmw, AppMods, AppCustom, AppRules, AppJobs, AppPack, AppMigration, AppPending):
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
        box = popover_box()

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

    def _mark_startup_done(self):
        self._startup_done = True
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
