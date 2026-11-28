"""Wall-clock line sampler for GUI startup.

cProfile charges time spent inside C libraries to the calling Python frame, so a
blocking GTK/GIO call is invisible in its output. This sampler records the main
thread's innermost frame at a fixed interval, naming the exact statement that
executes while the process waits.

Sampling stops at the first idle callback: afterwards the app sits in Gtk.main()
and idle samples would drown out the startup cost.

    python3 scripts/profile_lines.py
    python3 scripts/profile_lines.py --root /app/lib/momw-custom-integrator
"""

import argparse
import linecache
import os
import sys
import threading
import time
from collections import Counter
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parent.parent


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--seconds",
        type=float,
        default=20.0,
        help="hard cap; sampling normally stops at first idle",
    )
    ap.add_argument("--interval", type=float, default=0.01)
    ap.add_argument("--top", type=int, default=12)
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    args = ap.parse_args()
    sys.path.insert(0, args.root)

    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk  # noqa: F401

    import gui.app as app

    main_id = threading.main_thread().ident
    counts = Counter()
    stacks = {}
    stop = threading.Event()
    idle_at = []
    started = time.perf_counter()

    def sampler():
        while not stop.is_set():
            frame = sys._current_frames().get(main_id)
            if frame is not None:
                # frame IS the innermost frame; f_back walks toward the caller.
                key = (frame.f_code.co_filename, frame.f_lineno, frame.f_code.co_name)
                counts[key] += 1
                if key not in stacks:
                    chain, walk = [], frame
                    while walk is not None:
                        chain.append(
                            "%s:%d %s"
                            % (
                                walk.f_code.co_filename,
                                walk.f_lineno,
                                walk.f_code.co_name,
                            )
                        )
                        walk = walk.f_back
                    stacks[key] = chain
            time.sleep(args.interval)

    def report():
        total = sum(counts.values())
        print("first idle : %s" % ("%.2fs" % idle_at[0] if idle_at else "not reached"))
        print(
            "samples    : %d at %.0f ms (%.2fs of wall time)"
            % (total, args.interval * 1000, total * args.interval)
        )
        print("\n=== wall time by executing line (startup only) ===")
        for (fn, ln, name), n in counts.most_common(args.top):
            share = 100.0 * n / total if total else 0.0
            print("%6.2fs %5.1f%%  %s:%d %s" % (n * args.interval, share, fn, ln, name))
            print("                 %s" % linecache.getline(fn, ln).strip()[:110])
        hottest = counts.most_common(1)
        if hottest:
            print("\n=== stack at hottest line ===")
            for entry in stacks[hottest[0][0]][:14]:
                print("  " + entry)
        sys.stdout.flush()
        os._exit(0)

    def on_idle():
        idle_at.append(time.perf_counter() - started)
        stop.set()
        report()
        return False

    def watchdog():
        time.sleep(args.seconds)
        stop.set()
        report()

    worker = threading.Thread(target=sampler, daemon=True)
    worker.start()
    GLib.idle_add(on_idle)
    threading.Thread(target=watchdog, daemon=True).start()
    app.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
