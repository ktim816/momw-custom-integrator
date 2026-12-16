"""Step 1 - seven locations in a single column, built from one field table."""

from pathlib import Path

from gi.repository import GLib, Gtk

from gui.fields import FIELDS, TIPS
from gui.netwatch import OFF_TIP
from gui.widgets import (
    PathRow,
    SEPARATOR_GAP_NONE,
    button,
    dim,
    frame,
    hbox,
    nav_pair,
    scrolled,
    set_button_label,
    spacer,
    step_tip,
    vbox,
)
from momw_integrator import config, discovery, mlox_cli, rule_paths
from momw_integrator.text import plural
from momw_integrator.tools import ToolSet

PULL_MLOX_TIP = (
    "Download and overwrite mlox_base.txt and mlox_user.txt in this "
    "folder. Manual rules in mlox_my_rules.txt and mlox_*.d.txt are "
    "never touched."
)
PULL_SEEDS_TIP = (
    "Download and overwrite plugin-order.yml and data-path-order.yml in this folder."
)
DOWNLOAD_MLOX_TIP = (
    "Download MLOX 1.1.5 (~97 MB) from the upstream GitHub release, verify its "
    "sha256 and install it into ~/.local/bin. The binary is not bundled with "
    "the app; Sort needs it to order plugins."
)


class PathsScreen(Gtk.Box):
    r_cfg: PathRow
    r_toml: PathRow
    r_tools: PathRow
    r_mods: PathRow
    r_cache: PathRow
    r_mlox: PathRow
    r_order: PathRow

    def __init__(self, app):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.app = app
        self.set_halign(Gtk.Align.FILL)
        self.set_valign(Gtk.Align.FILL)
        self.set_border_width(12)
        self._nav_enabled = True
        self._net_enabled = True

        fields = vbox(spacing=10)
        self.rows = {}
        for f in FIELDS:
            row = PathRow(
                f.caption,
                f.example,
                folder=f.folder,
                on_change=self._validate,
                tip=TIPS[f.tip],
            )
            # Kept as named attributes so validation and auto-detect read as before.
            setattr(self, f.attr, row)
            self.rows[f.key] = row
            fields.pack_start(row, False, False, 0)
            if f.bar == "mlox":
                fields.pack_start(self._mlox_bar(app), False, False, 0)
            elif f.bar == "seeds":
                fields.pack_start(self._seed_bar(app), False, False, 0)

        body = vbox(spacing=10)
        body.pack_start(scrolled(fields), True, True, 0)
        self.hint = dim("", wrap=True)
        body.pack_start(self.hint, False, False, 0)
        body.pack_start(Gtk.Separator(), False, False, SEPARATOR_GAP_NONE)

        nav = hbox()
        self.detect_btn = button(
            "Auto-detect",
            self.autodetect,
            tip="Search the usual locations for the config, tools pack and mods folder",
        )
        nav.pack_start(self.detect_btn, False, False, 0)
        self.reload_btn = button(
            "Reload saved",
            lambda *_: self.load(),
            tip="Discard edits and restore the last saved paths",
        )
        nav.pack_start(self.reload_btn, False, False, 0)
        nav.pack_start(spacer(), True, True, 0)
        self.next_btn = button(
            "Next", self._next, tip=step_tip(1), style="suggested-action"
        )
        nav.pack_start(nav_pair(self.next_btn), False, False, 0)
        body.pack_start(nav, False, False, 0)
        self.pack_start(frame("Paths", body), True, True, 0)

        self.load()
        if not (self.r_cfg.value() and self.r_toml.value() and self.r_tools.value()):
            self.autodetect()

    def _mlox_bar(self, app):
        box = vbox(spacing=4)
        bar = hbox(spacing=6)
        self.download_mlox_btn = button(
            "Download MLOX",
            lambda *_: app.download_mlox(),
            tip=DOWNLOAD_MLOX_TIP,
            style="suggested-action",
        )
        bar.pack_start(self.download_mlox_btn, False, False, 0)
        self.pull_mlox_btn = button(
            "Pull MLOX rules", lambda *_: app.pull_rules("mlox"), tip=PULL_MLOX_TIP
        )
        bar.pack_start(self.pull_mlox_btn, False, False, 0)
        self.order_btn = button(
            "Rule order",
            self._edit_order,
            tip="Set the order of plugin rules and data path rules in separate tabs",
        )
        bar.pack_start(self.order_btn, False, False, 0)
        bar.pack_start(spacer(), True, True, 0)
        box.pack_start(bar, False, False, 0)
        return box

    def _seed_bar(self, app):
        bar = hbox(spacing=6)
        self.pull_seeds_btn = button(
            "Pull MOMW seeds", lambda *_: app.pull_rules("seeds"), tip=PULL_SEEDS_TIP
        )
        bar.pack_start(self.pull_seeds_btn, False, False, 0)
        bar.pack_start(spacer(), True, True, 0)
        return bar

    def set_nav_enabled(self, enabled):
        # Every step-1 action is enumerated here; the busy allowlist is empty.
        self._nav_enabled = enabled
        self.detect_btn.set_sensitive(enabled)
        self.reload_btn.set_sensitive(enabled)
        self.pull_mlox_btn.set_sensitive(enabled and self._net_enabled)
        self.pull_seeds_btn.set_sensitive(enabled and self._net_enabled)
        self.order_btn.set_sensitive(enabled)
        for row in self.rows.values():
            row.entry.set_sensitive(enabled)
            row.browse_btn.set_sensitive(enabled)
        self._validate()

    def set_network_enabled(self, enabled):
        """The pull/download actions need the internet; the reason rides in
        the tooltip while the network is down."""
        self._net_enabled = enabled
        for btn, tip in (
            (self.pull_mlox_btn, PULL_MLOX_TIP),
            (self.pull_seeds_btn, PULL_SEEDS_TIP),
            (self.download_mlox_btn, DOWNLOAD_MLOX_TIP),
        ):
            btn.set_sensitive(enabled and self._nav_enabled)
            btn.set_tooltip_text(tip if enabled else OFF_TIP)
        self._validate()

    def _ensure_dir(self, value):
        try:
            Path(value).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.app.say("Cannot create %s: %s" % (value, exc))

    def load(self):
        s = self.app.settings
        for f in FIELDS:
            value = s[f.key]
            if not value and f.default:
                value = str(getattr(config, f.default))
                self._ensure_dir(value)
            if f.key == "momw_cache_dir" and value:
                # A saved cache folder is re-created idempotently before
                # validation; its contents are never touched (brief 01 rule).
                self._ensure_dir(value)
            self.rows[f.key].set_value(value or "")
        self._validate()

    def autodetect(self, *_):
        cfg = discovery.find_file(discovery.CFG_CANDIDATES)
        if cfg:
            self.r_cfg.set_value(cfg)
            sibling = Path(cfg).parent / "momw-customizations.toml"
            if sibling.is_file():
                self.r_toml.set_value(str(sibling))
        if not self.r_toml.value() and config.TOML_PATH.is_file():
            self.r_toml.set_value(str(config.TOML_PATH))
        tp = discovery.find_tools_pack()
        if tp:
            self.r_tools.set_value(tp)
        if not self.r_mods.value():
            md = discovery.find_mods_dir()
            if md:
                self.r_mods.set_value(md)
        if not self.r_cache.value():
            # Only an EXISTING cache folder is adopted: default stays empty,
            # and a fresh directory would mean re-downloading umo's archives.
            cache = discovery.find_cache_dir()
            if cache:
                self._ensure_dir(cache)
                self.r_cache.set_value(cache)
        if not self.r_mlox.value():
            value = str(config.MLOX_DIR)
            self._ensure_dir(value)
            self.r_mlox.set_value(value)
        if not self.r_order.value():
            value = str(config.ORDER_DIR)
            self._ensure_dir(value)
            self.r_order.set_value(value)
        self._validate()
        self.app.say("Auto-detect finished - review the paths.")

    def refresh_rule_state(self):
        self._validate()

    def _mlox_probed(self, _result):
        # Only a pending probe owes a re-validate; a cache hit must not
        # schedule another one (idle loop).
        if getattr(self, "_mlox_pending", False):
            self._mlox_pending = False
            GLib.idle_add(self.refresh_rule_state)

    def _save_dirs(self):
        s = self.app.settings
        s["mlox_dir"] = self.r_mlox.value()
        s["order_dir"] = self.r_order.value()
        s.save()

    def _edit_order(self, *_):
        self._save_dirs()
        from gui.screens.rule_order import RuleOrderDialog

        dlg = RuleOrderDialog(self.app)
        # run() owns delete-event: the window cross ends the loop with
        # DELETE_EVENT even while the editor page is open. Close the page and
        # re-enter the loop instead of dropping the whole order dialog.
        while True:
            answer = dlg.run()
            if answer == Gtk.ResponseType.DELETE_EVENT and dlg._editor is not None:
                dlg._editor._try_close()
                continue
            break
        shared_order, plugin_groups, data_groups = dlg.orders()
        dlg.destroy()
        if answer == Gtk.ResponseType.OK:
            from momw_integrator import order_store, rule_paths

            order_store.write_pack_order(
                rule_paths.plugin_order_file(), order_store.SHARED_KEY, shared_order
            )
            for pack, names in plugin_groups.items():
                order_store.write_pack_order(
                    rule_paths.plugin_order_file(), pack, names
                )
            for pack, names in data_groups.items():
                order_store.write_pack_order(rule_paths.data_rules_file(), pack, names)
            self.app.say(
                "Rule order saved: %d plugin, %d data"
                % (
                    len(shared_order) + sum(len(n) for n in plugin_groups.values()),
                    sum(len(n) for n in data_groups.values()),
                )
            )
        self._validate()
        self.app.refresh_rules_status()

    def _validate(self):
        files_ok = bool(
            self.r_cfg.value()
            and Path(self.r_cfg.value()).is_file()
            and self.r_toml.value()
            and Path(self.r_toml.value()).is_file()
        )
        tp = self.r_tools.value()
        tools = ToolSet(tp)
        has_cfg = bool(tools.get("configurator"))
        mlox = self.r_mlox.value()
        order = self.r_order.value()
        st = rule_paths.status(mlox or None, order or None,
                               pack=self.app.current_list(),
                               on_mlox=self._mlox_probed)
        self._mlox_pending = st["mlox"]["state"] == "pending"
        if mlox:
            # app.packs is empty until step 2 scans the catalog; the census
            # comes from disk so first-run pack seeds are counted too.
            root = Path(mlox)
            packs = (
                sorted(p.name for p in root.iterdir() if p.is_dir())
                if root.is_dir()
                else []
            )
            plugin_total, data_total = rule_paths.totals(mlox, packs)
            self.r_mlox.set_note(
                "%s, %s" % (
                    plural(plugin_total, "plugin rule"),
                    plural(data_total, "data rule"),
                )
            )
        if order:
            missing = [
                n for n in rule_paths.SEED_NAMES if not (Path(order) / n).is_file()
            ]
            self.r_order.set_note(
                "both seeds present" if not missing else "missing " + ", ".join(missing)
            )
        mx = st["mlox"]
        # The detection state rides in the Download MLOX tooltip; there is no
        # status line under the bar (owner 12-13).
        state_note = ""
        if mx["state"] == "ok":
            state_note = "MLOX %s found" % mx["version"]
        elif mx["state"] == "not_executable":
            state_note = "MLOX found but not executable - run chmod +x on it"
        elif mx["state"] == "old":
            state_note = "MLOX %s is too old (need 1.1.5+)" % mx["version"]
        elif mx["state"] == "error":
            state_note = "MLOX probe failed: " + mx["detail"]
        elif mx["state"] == "pending":
            state_note = "checking MLOX version…"
        tip = DOWNLOAD_MLOX_TIP
        if state_note:
            tip += "\n" + state_note
        self.download_mlox_btn.set_tooltip_text(tip)
        update = mlox_cli.update_available(mx.get("version", ""))
        set_button_label(
            self.download_mlox_btn, "Update MLOX" if update else "Download MLOX"
        )
        self.download_mlox_btn.set_sensitive(
            self._nav_enabled and self._net_enabled
        )
        # Installed and current: no download/update needed, hide the button
        # (owner 12-13) rather than leave a blocked button in the bar.
        self.download_mlox_btn.set_visible(
            mx["state"] != "ok" or bool(update)
        )
        problems = []
        if not files_ok:
            problems.append("Both config files must exist.")
        if not has_cfg:
            problems.append("momw-configurator must be inside the tools pack.")
        if tools.not_executable:
            problems.append(
                "Some tools lack the executable bit - run chmod +x on them."
            )
        md = self.r_mods.value()
        if not md or not Path(md).is_dir():
            problems.append(
                "Set the mods folder so Install knows where to put packs."
            )
        # Empty pack rules count as present (owner 12-15): the census behind
        # the Found note owns the verdict, and absent shared files are named
        # individually instead of a blanket "mlox_*.txt" claim.
        names = st["shared_missing"] + st["missing"]
        if names:
            problems.append("Rules missing: " + ", ".join(names) + ".")
        # Severity output is neutral theme text (owner 12-15).
        self.hint.set_text(" ".join(problems))
        self.next_btn.set_sensitive(self._nav_enabled and files_ok and has_cfg)

    def _next(self, *_):
        s = self.app.settings
        for f in FIELDS:
            s[f.key] = self.rows[f.key].value()
        s.save()
        self.app.refresh_all(then="packs")
