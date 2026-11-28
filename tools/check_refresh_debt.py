"""Read-only regression gate for Refresh Config modal, debt and highlight.

Must FAIL before the fix (no pinned --no-customizations, no owe(), no step
move, no badge/highlight) and PASS after. The debt file is redirected to a
temporary dir, terminal jobs are recorded and never launched, Settings and
the API cache are synthetic. Requires an X display (GTK).

Run from the project root:
    python3 tools/check_refresh_debt.py
"""

import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for candidate in [ROOT] + list(ROOT.parents):
    if (candidate / "gui" / "app.py").is_file():
        ROOT = candidate
        break
sys.path.insert(0, str(ROOT))

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from momw_integrator import baseline as baseline_store  # noqa: E402
from momw_integrator import commands, freshness, momw_api  # noqa: E402
from momw_integrator.settings import Settings  # noqa: E402

FAILURES = []


def check(label, ok):
    print("  %s %s" % ("PASS" if ok else "FAIL", label))
    if not ok:
        FAILURES.append(label)


def pump_until(pred, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        if pred():
            return True
        time.sleep(0.02)
    return False


def switches_in(widget):
    out = []
    if isinstance(widget, Gtk.Switch):
        out.append(widget)
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            out.extend(switches_in(child))
    return out


def main():
    import gui.app as app_mod
    from gui.screens.flags import ConfiguratorFlagsDialog

    def fake_load(self):
        self.data["mods_dir"] = "/mods"

    Settings.load = fake_load
    Settings.save = lambda self: None
    momw_api._read_cache = lambda: {}
    momw_api._write_cache = lambda raw: None

    def offline(*a, **k):
        raise urllib.error.URLError("synthetic offline")

    momw_api._get = offline
    momw_api._get_json = offline
    urllib.request.urlopen = offline
    baseline_store.capture = lambda pack, mods_dir: {"data": [], "content": []}
    baseline_store.stale_paths = lambda snap: []

    with tempfile.TemporaryDirectory(prefix="momw-debt-") as tmp:
        tmp = Path(tmp)
        freshness._debt_file = lambda: tmp / "rebuild-debt.json"
        freshness._TRACKER = freshness.Freshness()
        tracker = freshness.tracker()
        cfg_dir = tmp / "cfg"
        cfg_dir.mkdir()
        (cfg_dir / "openmw.cfg").write_text("", "utf-8")
        toml_dir = tmp / "toml"
        toml_dir.mkdir()
        (toml_dir / "momw-customizations.toml").write_text("", "utf-8")

        app = app_mod.App()
        app.settings["openmw_cfg"] = str(cfg_dir / "openmw.cfg")
        app.settings["customizations"] = str(toml_dir / "momw-customizations.toml")
        app.settings["mods_dir"] = "/mods"
        app._require = lambda *a, **k: True
        app._preflight_ok = lambda *a, **k: True
        app._confirm_config = lambda *a, **k: True
        runs = []

        def record(title, command, on_ok, **kwargs):
            runs.append({"title": title, "command": command, "on_ok": on_ok})

        app._run_terminal = record
        pack = "test-pack"
        packs_screen = app.screens["packs"]
        mods_screen = app.screens["mods"]

        print("=== argv of both operations")
        clean = commands.configurator_command(
            app.tools, app.settings, "/mods", pack, baseline_refresh=True
        )
        full = commands.configurator_command(
            app.tools, app.settings, "/mods", pack, baseline_refresh=False
        )
        check("Refresh argv carries --no-customizations", "--no-customizations" in clean)
        check("Rebuild argv omits --no-customizations", "--no-customizations" not in full)

        print("=== Refresh modal pins --no-customizations")
        try:
            dlg = ConfiguratorFlagsDialog(app, pack, baseline=True)
        except TypeError:
            dlg = None
        if dlg is None:
            check("baseline modal accepts baseline=True", False)
            check("pinned switch is on and insensitive", False)
            check("baseline preview carries the flag", False)
        else:
            check("baseline modal accepts baseline=True", True)
            pinned = [s for s in switches_in(dlg) if not s.get_sensitive()]
            check(
                "pinned switch is on and insensitive",
                len(pinned) == 1 and pinned[0].get_active(),
            )
            check(
                "flag is not a user-toggleable row",
                "no-customizations" not in dlg.switches,
            )
            check(
                "baseline preview carries the flag",
                "--no-customizations" in dlg.preview.get_text(),
            )
            dlg.destroy()
        dlg = ConfiguratorFlagsDialog(app, pack)
        check(
            "rebuild preview omits the flag",
            "--no-customizations" not in dlg.preview.get_text(),
        )
        check(
            "rebuild modal has no pinned switch",
            not [s for s in switches_in(dlg) if not s.get_sensitive()],
        )
        texts = []

        def collect(w):
            if isinstance(w, Gtk.Label):
                texts.append(w.get_text())
            if isinstance(w, Gtk.Container):
                for c in w.get_children():
                    collect(c)

        collect(dlg.get_content_area())
        check("rebuild modal recommends sorting", any("recommended" in t for t in texts))
        dlg.destroy()

        print("=== Refresh ok: owe, move to step 3, badge, highlight")
        app.refresh_baseline(pack, confirm=False)
        check("one job launched", len(runs) == 1)
        app._last_outcome = "ok"
        if runs:
            runs[0]["on_ok"]()
        pump_until(lambda: not app._loading)
        check("debt owed for the pack", pack in tracker.pending())
        check("moved to step 3", app.stack.get_visible_child_name() == "mods")
        badge = packs_screen._rebuild_badge(pack)
        check("active card carries Rebuild needed", badge.get_visible())
        check(
            "Rebuild Config highlighted",
            mods_screen.rebuild_btn.get_style_context().has_class("rebuild-owed"),
        )
        check("debt survives a reload", pack in freshness.Freshness().pending())

        print("=== warn: stay, no debt")
        tracker.acknowledge(pack, "")
        app.goto("packs")
        pump_until(lambda: not app._loading)
        runs.clear()
        app.refresh_baseline(pack, confirm=False)
        app._last_outcome = "warn"
        if runs:
            runs[0]["on_ok"]()
        pump_until(lambda: not app._loading)
        check("warn does not move the step", app.stack.get_visible_child_name() == "packs")
        check("warn does not owe debt", pack not in tracker.pending())

        print("=== Rebuild ok: settle debt, badge and highlight gone")
        runs.clear()
        app.run_configurator(pack)
        check("rebuild launches one job", len(runs) == 1)
        owe = getattr(tracker, "owe", None)
        if callable(owe):
            owe(pack)
        else:
            check("freshness exposes owe()", False)
        if runs:
            runs[0]["on_ok"]()
        pump_until(lambda: not app._loading)
        check("debt settled", pack not in tracker.pending())
        check("badge gone", not packs_screen._rebuild_badge(pack).get_visible())
        check(
            "highlight gone",
            not mods_screen.rebuild_btn.get_style_context().has_class("rebuild-owed"),
        )

        print("=== cancelled modal: no job, no debt, no move")
        app._confirm_config = lambda *a, **k: False
        runs.clear()
        step = app.stack.get_visible_child_name()
        app.refresh_baseline(pack, confirm=True)
        check("cancel launches nothing", not runs)
        check("cancel leaves debt alone", pack not in tracker.pending())
        check("cancel keeps the step", app.stack.get_visible_child_name() == step)

    if FAILURES:
        print("%d failure(s)" % len(FAILURES))
        return 1
    print("all refresh-debt checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
