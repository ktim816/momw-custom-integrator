"""Read-only regression gate for the Refresh Config / Rebuild Config split.

Must FAIL before the fix (Refresh & Rebuild chained a second full run, and one
shared on_ok both settled the debt and promoted the card) and PASS after.
Terminal jobs are recorded, never launched; user state is neither read nor
written (Settings.load/save are no-ops). Requires an X display (GTK).

Run from the project root:
    python3 tools/check_config_argv.py
"""

import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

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
from momw_integrator import commands, freshness  # noqa: E402
from momw_integrator.session import evaluate_sync  # noqa: E402
from momw_integrator.settings import Settings  # noqa: E402

FAILURES = []


def check(label, ok):
    print("  %s %s" % ("PASS" if ok else "FAIL", label))
    if not ok:
        FAILURES.append(label)


class TrackerStub:
    def __init__(self):
        self.attempted = []
        self.acknowledged = []
        self.owed = {}
        self._watched = {}

    def poll_watched(self):
        return []

    def mark_attempted(self, name):
        self.attempted.append(name)

    def owe(self, name):
        self.owed.setdefault(name, {"added": [], "removed": [], "attempted": True})

    def pending(self):
        return dict(self.owed)

    def acknowledge(self, name, root):
        self.acknowledged.append(name)
        self.owed.pop(name, None)

    def is_pending(self, name):
        return False

    def delta(self, name):
        return {"added": [], "removed": []}

    def mark(self, name, root):
        pass


def pump_briefly(seconds=0.2):
    end = time.time() + seconds
    while time.time() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.02)


def main():
    import gui.app as app_mod

    def fake_load(self):
        self.data["mods_dir"] = "/mods"

    Settings.load = fake_load
    Settings.save = lambda self: None
    tracker = TrackerStub()
    freshness.tracker = lambda: tracker
    baseline_store.capture = lambda pack, mods_dir: {"data": [], "content": []}
    baseline_store.stale_paths = lambda snap: []

    with tempfile.TemporaryDirectory(prefix="momw-cfgargv-") as tmp:
        tmp = Path(tmp)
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

        print("=== argv composition")
        clean = commands.configurator_command(
            app.tools, app.settings, "/mods", pack, baseline_refresh=True
        )
        full = commands.configurator_command(
            app.tools, app.settings, "/mods", pack, baseline_refresh=False
        )
        check("baseline argv carries --no-customizations", "--no-customizations" in clean)
        check("full argv omits --no-customizations", "--no-customizations" not in full)
        check("full argv passes the chosen TOML", "--customization-files" in full)

        print("=== Refresh Config: one run, promotes card, keeps debt")
        app.refresh_baseline(pack, confirm=False)
        check("Refresh Config launches exactly one job", len(runs) == 1)
        check(
            "the single job runs with --no-customizations",
            len(runs) == 1 and "--no-customizations" in runs[0]["command"],
        )
        app._last_outcome = "ok"
        if runs:
            runs[0]["on_ok"]()
            pump_briefly()
        check("no second run is chained", len(runs) == 1)
        check("baseline success promotes the card", pack in app.settings["last_built"])
        check("baseline success owes the debt (brief 06)", pack in tracker.owed)
        check("baseline success does not settle the debt", not tracker.acknowledged)
        check("launch marks the debt attempted", pack in tracker.attempted)

        print("=== Rebuild Config: full run, settles debt, no promotion")
        runs.clear()
        stamp = app.settings["last_built"].get(pack)
        app.run_configurator(pack)
        check("Rebuild Config launches exactly one job", len(runs) == 1)
        check(
            "Rebuild Config runs without --no-customizations",
            len(runs) == 1 and "--no-customizations" not in runs[0]["command"],
        )
        if runs:
            runs[0]["on_ok"]()
            pump_briefly()
        check("rebuild success settles the debt", pack in tracker.acknowledged)
        check(
            "rebuild success does not promote the card",
            app.settings["last_built"].get(pack) == stamp,
        )

        print("=== sync verdict stays identity-based")
        status = evaluate_sync(pack, ["/mods/%s/Data Files" % pack])
        check("cfg of the same pack reads in sync", status.in_sync)

        print("=== labels renamed everywhere in gui/")
        old = []
        for path in sorted((ROOT / "gui").rglob("*.py")):
            text = path.read_text("utf-8")
            if "Refresh & Rebuild" in text or "Rebuild CFG" in text:
                old.append(str(path.relative_to(ROOT)))
        check("no old button labels left in gui/", not old)
        mods_src = (ROOT / "gui" / "screens" / "mods.py").read_text("utf-8")
        packs_src = (ROOT / "gui" / "screens" / "packs.py").read_text("utf-8")
        check("step 3 carries both new labels", '"Refresh Config"' in mods_src and '"Rebuild Config"' in mods_src)
        check("step 2 swap button carries the new label", '"Refresh Config"' in packs_src)

        print("=== post-Apply prompt reuses the Rebuild button path (brief 08C)")
        import gui.screens.mods as mods_mod

        mods_screen = app.screens["mods"]
        app._require_sync = lambda *a, **k: True
        app.reload_mods = lambda *a, **k: None
        app.settings["active_list"] = pack
        toml_file = toml_dir / "momw-customizations.toml"
        button_argv = commands.configurator_command(
            app.tools, app.settings, "/mods", pack, baseline_refresh=False
        )
        has_prompt = callable(
            getattr(mods_screen, "_prompt_rebuild", None)
        ) and hasattr(mods_mod, "RebuildPromptDialog")
        check("post-Apply rebuild prompt exists", has_prompt)
        if has_prompt:
            class FakeMerge:
                def __init__(self, app, result):
                    pass

                def run(self):
                    return Gtk.ResponseType.OK

                def destroy(self):
                    pass

            class FakePrompt:
                answer = Gtk.ResponseType.OK

                def __init__(self, app, pack):
                    pass

                def run(self):
                    return FakePrompt.answer

                def destroy(self):
                    pass

            orig_merge = mods_mod.MergeDialog
            orig_prompt = mods_mod.RebuildPromptDialog
            mods_mod.MergeDialog = FakeMerge
            mods_mod.RebuildPromptDialog = FakePrompt
            try:
                runs.clear()
                tracker.owed.clear()
                toml_file.write_text("old", "utf-8")
                FakePrompt.answer = Gtk.ResponseType.OK
                mods_screen._show_merge(SimpleNamespace(toml="new"))
                check("consent launches one rebuild job", len(runs) == 1)
                check(
                    "window argv equals the button argv byte-for-byte",
                    bool(runs) and runs[0]["command"] == button_argv,
                )
                check(
                    "window argv omits --no-customizations",
                    bool(runs) and "--no-customizations" not in runs[0]["command"],
                )

                runs.clear()
                tracker.owed.clear()
                toml_file.write_text("old", "utf-8")
                FakePrompt.answer = Gtk.ResponseType.CANCEL
                mods_screen._show_merge(SimpleNamespace(toml="new"))
                check("decline launches no job", not runs)
                check("decline owes the rebuild debt", pack in tracker.owed)

                # Brief 10 (owner consent): an idempotent Sort still prompts.
                runs.clear()
                tracker.owed.clear()
                toml_file.write_text("same", "utf-8")
                FakePrompt.answer = Gtk.ResponseType.OK
                mods_screen._show_merge(SimpleNamespace(toml="same"))
                check(
                    "idempotent apply consent still launches rebuild",
                    len(runs) == 1,
                )
                runs.clear()
                tracker.owed.clear()
                toml_file.write_text("same", "utf-8")
                FakePrompt.answer = Gtk.ResponseType.CANCEL
                mods_screen._show_merge(SimpleNamespace(toml="same"))
                check(
                    "idempotent apply decline still owes",
                    not runs and pack in tracker.owed,
                )
            finally:
                mods_mod.MergeDialog = orig_merge
                mods_mod.RebuildPromptDialog = orig_prompt

    if FAILURES:
        print("%d failure(s)" % len(FAILURES))
        return 1
    print("all config-argv checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
