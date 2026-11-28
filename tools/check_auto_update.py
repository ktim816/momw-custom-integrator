"""Read-only regression gate for the startup auto-update check.

Must FAIL before the fix (no auto-check is scheduled, version.txt is never
read) and PASS after. Runs the real App against a synthetic momw_api cache
with every network entry point stubbed out. User state is neither read nor
written: Settings.load/save are no-ops and the cache writer only records.

Requires an X display (GTK). Run from the project root:
    python3 tools/check_auto_update.py
"""

import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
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

from momw_integrator import momw_api, tool_flags  # noqa: E402
from momw_integrator.settings import Settings  # noqa: E402

FAILURES = []


def check(label, ok):
    print("  %s %s" % ("PASS" if ok else "FAIL", label))
    if not ok:
        FAILURES.append(label)


def pump_until(pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        if pred():
            return True
        time.sleep(0.02)
    return False


def pump_briefly(seconds=0.3):
    end = time.time() + seconds
    while time.time() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.02)


def main():
    if not os.environ.get("DISPLAY"):
        print("needs an X display (set DISPLAY)")
        return 2

    import gui.app as app_mod

    net_calls = []
    cache_writes = []
    catalog_calls = []
    cache = {}

    def offline(*args, _kind="urlopen", **kwargs):
        net_calls.append(args[0] if args else _kind)
        raise urllib.error.URLError("synthetic offline")

    def fake_get(url, *a, **k):
        return offline(url, _kind="get")

    def fake_get_json(url, *a, **k):
        return offline(url, _kind="get_json")

    def fake_read_cache():
        return json.loads(json.dumps(cache))

    def fake_write_cache(raw):
        cache_writes.append(raw)

    real_refresh = momw_api.refresh_catalog

    def counting_refresh(*a, **k):
        catalog_calls.append(1)
        return real_refresh(*a, **k)

    momw_api._get = fake_get
    momw_api._get_json = fake_get_json
    momw_api._read_cache = fake_read_cache
    momw_api._write_cache = fake_write_cache
    momw_api.refresh_catalog = counting_refresh
    urllib.request.urlopen = offline
    Settings.load = lambda self: None
    Settings.save = lambda self: None

    now = time.time()
    cache[momw_api.catalog_key()] = {
        "at": now,
        "entries": {
            "test-pack": {
                "slug": "test-pack",
                "name": "Test Pack",
                "description": "synthetic",
                "mod_count": 3,
                "latest": "",
                "fingerprint": "abc",
                "stale": False,
            }
        },
    }
    cache[momw_api._tags_url()] = {
        "at": now,
        "body": [{"name": "9.9.9", "commit": {"created_at": "2026-01-01"}}],
    }
    cache["installed_version"] = "9.9.9"
    for spec in tool_flags.SOURCES.values():
        url = tool_flags.API % (
            spec["project"],
            urllib.parse.quote(spec["path"], safe=""),
            "master",
        )
        cache[url] = {"body": ""}

    with tempfile.TemporaryDirectory(prefix="momw-autochk-") as tmp:
        tmp = Path(tmp)
        (tmp / "openmw.cfg").write_text("", "utf-8")
        (tmp / "momw-customizations.toml").write_text("", "utf-8")
        pack = tmp / "tools-pack"
        pack.mkdir()
        (pack / "version.txt").write_text(
            "MOMW Tools Pack version:\t\t1.58\n"
            "umo version:\t\t\t\t\t0.11.4\n"
            "MOMW Configurator version:\t\t1.28\n",
            "utf-8",
        )
        mods = tmp / "mods"
        mods.mkdir()

        app = app_mod.App()
        said = []
        real_say = app.say

        def say(text):
            said.append(text)
            return real_say(text)

        app.say = say
        app.settings["openmw_cfg"] = str(tmp / "openmw.cfg")
        app.settings["customizations"] = str(tmp / "momw-customizations.toml")
        app.settings["tools_pack"] = str(pack)
        app.settings["mods_dir"] = str(mods)
        app.goto("packs")

        print("=== auto-check on a warm cache")
        hook = getattr(app, "_auto_update_check", None)
        check("auto-check hook exists", callable(hook))
        check("startup itself touched no network", not net_calls)
        ok = callable(hook) and pump_until(
            lambda: getattr(app, "_auto_checked", False)
            and not getattr(app, "_catalog_busy", False)
        )
        check("auto-check completed after the first idle", ok)
        check("warm-cache auto-check stayed offline", not net_calls)
        check("auto-check wrote no cache", not cache_writes)
        check("version.txt pack version surfaced in the indicator",
              any("1.58" in s for s in said))
        check("exactly one catalog job ran", len(catalog_calls) == 1)

        print("=== re-entry guards")
        if callable(hook):
            hook()
            hook()
            pump_briefly()
            check("repeat auto-run does not multiply", len(catalog_calls) == 1)
            app._catalog_busy = True
            app.refresh_catalog_now()
            pump_briefly()
            check("manual click during busy adds no parallel job",
                  len(catalog_calls) == 1)
            app._catalog_busy = False
        else:
            check("repeat auto-run does not multiply", False)
            check("manual click during busy adds no parallel job", False)

        print("=== silent failure without a network")
        if callable(hook):
            cache.clear()
            net_calls.clear()
            app._auto_checked = False
            hook()
            ok = pump_until(lambda: not getattr(app, "_catalog_busy", False))
            check("offline auto-check completed", ok)
            check("cache absence permits a network attempt", bool(net_calls))
            screen = app.screens["packs"]
            check("content kept, no failure page",
                  not screen.is_loading() and bool(screen.rows_by_name))
            bg = getattr(app, "bg_label", None)
            check("dim header note left on failure",
                  bg is not None and "offline" in bg.get_text().lower())
            check("no loud failure in the status line",
                  not any("Update failed" in s for s in said))
            check("failure wrote no cache", not cache_writes)
        else:
            for label in (
                "offline auto-check completed",
                "cache absence permits a network attempt",
                "content kept, no failure page",
                "dim header note left on failure",
                "no loud failure in the status line",
                "failure wrote no cache",
            ):
                check(label, False)

    if FAILURES:
        print("%d failure(s)" % len(FAILURES))
        return 1
    print("all auto-update checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
