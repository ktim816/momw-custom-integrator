"""Separate GTK's own startup cost from application code.

Line profiling put 83% of Flatpak startup inside win.show_all(): that is where
GTK realizes widgets, parses theme CSS and loads fonts via Pango/fontconfig.
This probe builds a plain window with no application imports, so running it in
and out of the sandbox attributes the cost to the runtime or to the app.

    python3 scripts/probe_gtk_cost.py
    python3 scripts/probe_gtk_cost.py --buttons 40
"""

import argparse
import time


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--buttons", type=int, default=20)
    args = ap.parse_args()

    t = time.perf_counter()
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, Pango

    t_import = time.perf_counter() - t

    t = time.perf_counter()
    win = Gtk.Window()
    win.set_default_size(600, 400)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    win.add(box)
    for i in range(args.buttons):
        box.pack_start(Gtk.Button(label="Button %d" % i), False, False, 0)
    t_build = time.perf_counter() - t

    t = time.perf_counter()
    win.show_all()
    t_show = time.perf_counter() - t

    t = time.perf_counter()
    while Gtk.events_pending():
        Gtk.main_iteration()
    t_pump = time.perf_counter() - t

    t = time.perf_counter()
    ctx = win.create_pango_context()
    families = ctx.get_font_map().list_families()
    t_fonts = time.perf_counter() - t

    settings = Gtk.Settings.get_default()
    print("gi import    : %.2fs" % t_import)
    print("build widgets: %.2fs (%d buttons)" % (t_build, args.buttons))
    print("show_all     : %.2fs" % t_show)
    print("event pump   : %.2fs" % t_pump)
    print("font families: %.2fs (%d families)" % (t_fonts, len(families)))
    print("theme        : %s" % settings.get_property("gtk-theme-name"))
    print("font name    : %s" % settings.get_property("gtk-font-name"))
    win.destroy()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
