"""Step 1 - seven locations in a single column, built from one field table."""

from pathlib import Path

from gi.repository import GLib, Gtk

from gui.fields import FIELDS, TIPS
from gui.icons import ICON_BY_LABEL, decorate
from gui.netwatch import OFF_TIP
from gui.widgets import (
    PathRow,
    SEPARATOR_GAP_NONE,
    button,
    button_label,
    dim,
    frame,
    hbox,
    nav_pair,
    scrolled,
    set_button_checking,
    set_button_label,
    spacer,
    step_tip,
    vbox,
)
from momw_integrator import config, discovery, mlox_cli, rule_paths, rules_updater, tools_pack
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
DOWNLOAD_TOOLS_TIP = (
    "Download the MOMW Tools Pack (~281 MB) from the upstream GitLab package "
    "registry. Updating replaces the pack contents; your .json and .toml "
    "settings are kept in backup/ inside the new pack and ride along on "
    "every later update."
)


def _pull_state_note(update, checking):
    """The pull badge's state rides in the tooltip; no new status line."""
    if checking:
        return "checking upstream rules..."
    if update is True:
        return "newer upstream rules available"
    if update is False:
        return "up to date with upstream"
    return ""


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
            elif f.bar == "tools":
                fields.pack_start(self._tools_bar(app), False, False, 0)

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

    def _tools_bar(self, app):
        bar = hbox(spacing=6)
        self.download_tools_btn = button(
            "Download Tools Pack",
            lambda *_: app.download_tools_pack(),
            tip=DOWNLOAD_TOOLS_TIP,
            style="suggested-action",
        )
        bar.pack_start(self.download_tools_btn, False, False, 0)
        bar.pack_start(spacer(), True, True, 0)
        return bar

    def set_nav_enabled(self, enabled):
        # Every step-1 action is enumerated here; the busy allowlist is empty.
        self._nav_enabled = enabled
        self.detect_btn.set_sensitive(enabled)
        self.reload_btn.set_sensitive(enabled)
        self.pull_mlox_btn.set_sensitive(enabled and self._net_enabled)
        self.pull_seeds_btn.set_sensitive(enabled and self._net_enabled)
        self.download_tools_btn.set_sensitive(enabled and self._net_enabled)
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
            (self.download_tools_btn, DOWNLOAD_TOOLS_TIP),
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
        if not self.r_toml.value():
            toml = discovery.find_file(discovery.TOML_CANDIDATES)
            if toml:
                self.r_toml.set_value(toml)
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

    def _download_button(self, btn, label, checking, tip, accent):
        """One visual state machine for both download buttons (owner 12-18):
        always visible - Checking version... with a spinner while the upstream
        check is in flight, Update when a newer version exists, Reinstall when
        current (a repair path), Download otherwise. The accent marks a
        first/newer acquisition only; no state hides the button, so the bar
        never shifts."""
        if button_label(btn) != label:
            # decorate's set_image rebuilds the label from the button's label
            # property, discarding an in-place rename; the rename must land
            # after it (set_label itself stays out, owner 12-13 blank button).
            icon = ICON_BY_LABEL.get(label)
            if icon:
                decorate(btn, icon)
            set_button_label(btn, label)
        set_button_checking(btn, checking)
        btn.set_sensitive(self._nav_enabled and self._net_enabled and not checking)
        ctx = btn.get_style_context()
        if accent:
            ctx.add_class("suggested-action")
        else:
            ctx.remove_class("suggested-action")
        btn.set_tooltip_text(tip)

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
        tp_version = tools_pack.installed_version(tp)
        if tp and Path(tp).is_dir():
            self.r_tools.set_note(
                "version %s" % tp_version if tp_version else "version unknown"
            )
        else:
            self.r_tools.set_note("")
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
            census = "%s, %s" % (
                plural(plugin_total, "plugin rule"),
                plural(data_total, "data rule"),
            )
            if st["mlox"]["version"]:
                census = "MLOX %s, %s" % (st["mlox"]["version"], census)
            self.r_mlox.set_note(census)
        if order:
            missing = [
                n for n in rule_paths.SEED_NAMES if not (Path(order) / n).is_file()
            ]
            self.r_order.set_note(
                "both seeds present" if not missing else "missing " + ", ".join(missing)
            )
        mx = st["mlox"]
        # The detection state rides in the button tooltip; there is no
        # status line under the bar (owner 12-13).
        update = mlox_cli.update_available(mx.get("version", ""))
        checking = mx["state"] == "pending" or (
            mx["state"] == "ok"
            and getattr(self.app, "_mlox_checking", False)
            and update is None
        )
        state_note = ""
        if mx["state"] == "ok":
            state_note = "MLOX %s found" % mx["version"]
            if update is False:
                state_note += " - latest upstream release"
        elif mx["state"] == "not_executable":
            state_note = "MLOX found but not executable - run chmod +x on it"
        elif mx["state"] == "old":
            state_note = "MLOX %s is too old (need 1.1.5+)" % mx["version"]
        elif mx["state"] == "error":
            state_note = "MLOX probe failed: " + mx["detail"]
        elif mx["state"] == "pending":
            state_note = "checking MLOX version..."
        tip = DOWNLOAD_MLOX_TIP if self._net_enabled else OFF_TIP
        if state_note:
            tip += "\n" + state_note
        if checking:
            label = "Checking version..."
        elif update:
            label = "Update MLOX"
        elif mx["state"] == "ok":
            label = "Reinstall MLOX"
        else:
            label = "Download MLOX"
        self._download_button(
            self.download_mlox_btn, label, checking, tip,
            accent=label in ("Download MLOX", "Update MLOX"),
        )
        # Tools Pack button: the same state machine as Download MLOX.
        tp_update = tools_pack.update_available(tp_version)
        tp_checking = (
            bool(tp_version)
            and getattr(self.app, "_tools_checking", False)
            and tp_update is None
        )
        tp_note = ""
        if has_cfg:
            tp_note = (
                "Tools Pack %s found" % tp_version
                if tp_version
                else "Tools Pack found, version unknown"
            )
            if tp_version and tp_update is False:
                tp_note += " - latest upstream release"
        tip = DOWNLOAD_TOOLS_TIP if self._net_enabled else OFF_TIP
        if tp_note:
            tip += "\n" + tp_note
        if tp_checking:
            tp_label = "Checking version..."
        elif tp_version and tp_update:
            tp_label = "Update Tools Pack"
        elif has_cfg and tp_version:
            tp_label = "Reinstall Tools Pack"
        else:
            tp_label = "Download Tools Pack"
        self._download_button(
            self.download_tools_btn, tp_label, tp_checking, tip,
            accent=tp_label in ("Download Tools Pack", "Update Tools Pack"),
        )
        # Pull buttons (brief 73): the same state machine as the downloads.
        # Checking rules... while the upstream probe is in flight, Update when
        # a newer upstream stamp exists (suggested-action), Re-pull when
        # confirmed current, plain Pull when unknown. Note rides in the tooltip.
        for group, btn, base_tip, pull_label, update_label, repull_label in (
            ("mlox", self.pull_mlox_btn, PULL_MLOX_TIP,
             "Pull MLOX rules", "Update MLOX rules", "Re-pull MLOX rules"),
            ("seeds", self.pull_seeds_btn, PULL_SEEDS_TIP,
             "Pull MOMW seeds", "Update MOMW seeds", "Re-pull MOMW seeds"),
        ):
            update = rules_updater.update_available(group)
            checking = (
                getattr(self.app, "_pull_checking", False) and update is None
            )
            if checking:
                label = "Checking rules..."
            elif update is True:
                label = update_label
            elif update is False:
                # Confirmed current: Re-pull reads as "already pulled, click
                # repeats", never as a call to fetch something new (owner 12-19).
                label = repull_label
            else:
                label = pull_label
            tip = base_tip if self._net_enabled else OFF_TIP
            note = _pull_state_note(update, checking)
            if note:
                tip += "\n" + note
            self._download_button(btn, label, checking, tip, accent=update is True)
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
