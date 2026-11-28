"""Profile GUI startup to locate where the wall time actually goes.

Imports are timed separately from main(). main() then runs under cProfile while
a watchdog thread dumps the cumulative profile and exits, so the harness works
whether the app drives Gtk.main() or Gtk.Application.run().

Only the calling thread is profiled: if startup work happens in a worker, the
main thread shows up as waiting, which still points at the right place.

    python3 scripts/profile_startup.py
    python3 scripts/profile_startup.py --seconds 15 --top 30
    python3 scripts/profile_startup.py --root /app/lib/momw-custom-integrator
"""

import argparse
import cProfile
import io
import os
import pstats
import sys
import threading
import time
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parent.parent


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--seconds",
        type=float,
        default=10.0,
        help="how long to let the app run before dumping the profile",
    )
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument(
        "--root",
        default=str(DEFAULT_ROOT),
        help="project root to import from (use /app/... inside Flatpak)",
    )
    args = ap.parse_args()
    sys.path.insert(0, args.root)

    t0 = time.perf_counter()
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk  # noqa: F401

    t_gi = time.perf_counter() - t0

    t = time.perf_counter()
    import gui.app as app

    t_app = time.perf_counter() - t
    print("root            : %s" % args.root)
    print("gi + gtk import : %.2fs" % t_gi)
    print("gui.app import  : %.2fs" % t_app)
    sys.stdout.flush()

    profile = cProfile.Profile()
    started = time.perf_counter()

    def first_idle():
        print("main loop idle  : %.2fs" % (time.perf_counter() - started))
        sys.stdout.flush()
        return False

    GLib.idle_add(first_idle)

    def watchdog():
        time.sleep(args.seconds)
        profile.disable()
        buf = io.StringIO()
        pstats.Stats(profile, stream=buf).sort_stats("cumulative").print_stats(args.top)
        print("\n=== cumulative profile after %.1fs ===" % args.seconds)
        print(buf.getvalue())
        sys.stdout.flush()
        os._exit(0)

    threading.Thread(target=watchdog, daemon=True).start()
    profile.enable()
    app.main()
    profile.disable()
    print("main() returned : %.2fs" % (time.perf_counter() - started))
    return 0


if __name__ == "__main__":
    sys.exit(main())
