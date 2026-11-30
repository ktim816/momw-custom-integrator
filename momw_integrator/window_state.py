"""Persist and restore top-level window geometry.

Geometry is captured from configure events while the window is still alive and
flushed on delete-event. Reading it inside GtkWidget::destroy is unreliable:
the GdkWindow is already gone, get_position() returns (0, 0) and get_size()
returns stale allocation - that is what made the window forget its placement.

apply() runs BEFORE show_all(): it sets the default size first, then the
initial placement (saved position, or workarea centering when none exists).
A single idle re-apply corrects the size once the content has settled its
minimum size; user resizes afterwards are only captured, never re-placed.
"""

import gi

gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib  # noqa: E402

DEFAULT_W, DEFAULT_H = 780, 600
MIN_W, MIN_H = 720, 460
EDGE_MARGIN = 60
DEBOUNCE_MS = 500
KEY = "window"


def workarea(window=None):
    """Work area excludes panels and docks, unlike raw monitor geometry."""
    display = Gdk.Display.get_default()
    if display is None:
        return None
    monitor = None
    if window is not None and window.get_realized():
        gdk_window = window.get_window()
        if gdk_window is not None:
            monitor = display.get_monitor_at_window(gdk_window)
    if monitor is None:
        monitor = display.get_primary_monitor()
    if monitor is None:
        seat = display.get_default_seat()
        pointer = seat.get_pointer() if seat is not None else None
        if pointer is not None:
            _screen, px, py = pointer.get_position()
            monitor = display.get_monitor_at_point(px, py)
    return monitor.get_workarea() if monitor is not None else None


def _as_int(value, fallback):
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


class WindowState:
    def __init__(self, settings):
        self.settings = settings
        self.rect = self._read()
        self._window = None
        self._timer = None
        self._ready = False
        self._reapplied = False

    # ---------- persistence ----------
    def _read(self):
        raw = self.settings.data.get(KEY)
        if isinstance(raw, dict):
            rect = {
                "w": _as_int(raw.get("w"), DEFAULT_W),
                "h": _as_int(raw.get("h"), DEFAULT_H),
                "maximized": bool(raw.get("maximized")),
            }
            if "x" in raw and "y" in raw:
                rect["x"] = _as_int(raw.get("x"), 0)
                rect["y"] = _as_int(raw.get("y"), 0)
        else:
            geo = self.settings.data.get("geometry") or [DEFAULT_W, DEFAULT_H]
            pos = self.settings.data.get("position") or []
            rect = {
                "w": _as_int(geo[0] if len(geo) > 0 else DEFAULT_W, DEFAULT_W),
                "h": _as_int(geo[1] if len(geo) > 1 else DEFAULT_H, DEFAULT_H),
                "maximized": False,
            }
            if len(pos) == 2:
                rect["x"] = _as_int(pos[0], 0)
                rect["y"] = _as_int(pos[1], 0)
        rect["w"] = max(MIN_W, rect["w"])
        rect["h"] = max(MIN_H, rect["h"])
        # A zeroed origin written by the old destroy-time bug is not a placement.
        if rect.get("x") == 0 and rect.get("y") == 0:
            rect.pop("x", None)
            rect.pop("y", None)
        return rect

    def flush(self):
        """Write the cached rect. Never touches the widget."""
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None
        self.settings[KEY] = dict(self.rect)
        self.settings.data.pop("geometry", None)
        self.settings.data.pop("position", None)
        try:
            self.settings.save()
        except OSError:
            pass

    # ---------- wiring ----------
    def attach(self, window):
        self._window = window
        window.connect("configure-event", self._on_configure)
        window.connect("window-state-event", self._on_state)
        window.connect("delete-event", self._on_delete)
        window.connect("destroy", self._on_destroy)

    def apply(self, window):
        """Call before show_all(): size first, then the initial placement."""
        area = workarea(window)
        w, h = self.rect["w"], self.rect["h"]
        if area is not None:
            w = min(w, max(MIN_W, area.width - EDGE_MARGIN))
            h = min(h, max(MIN_H, area.height - EDGE_MARGIN))
        window.set_default_size(w, h)
        if self.rect.get("maximized"):
            window.maximize()
        else:
            self._place(window, w, h, area)
        GLib.idle_add(self._reapply_once)
        return False

    def _place(self, window, w, h, area):
        if "x" in self.rect and self._visible(self.rect["x"], self.rect["y"], w, h):
            window.move(self.rect["x"], self.rect["y"])
        elif area is not None:
            window.move(
                area.x + max(0, (area.width - w) // 2),
                area.y + max(0, (area.height - h) // 2),
            )

    def _reapply_once(self):
        """Content may have forced a larger minimum size on first layout."""
        window = self._window
        if window is None or self._reapplied:
            self._ready = True
            return False
        self._reapplied = True
        if not self.rect.get("maximized"):
            area = workarea(window)
            # Content may have clamped the size above the default; place by
            # the settled size so a first-run window is truly centered.
            w, h = window.get_size()
            window.resize(w, h)
            self._place(window, w, h, area)
        self._ready = True
        return False

    def _visible(self, x, y, w, h):
        display = Gdk.Display.get_default()
        if display is None:
            return False
        cx, cy = x + w // 2, y + h // 2
        for i in range(display.get_n_monitors()):
            monitor = display.get_monitor(i)
            if monitor is None:
                continue
            geo = monitor.get_workarea()
            if geo.x <= cx <= geo.x + geo.width and geo.y <= cy <= geo.y + geo.height:
                return True
        return False

    # ---------- capture ----------
    def _blocked(self, window):
        if not window.get_realized():
            return True
        gdk_window = window.get_window()
        if gdk_window is None:
            return True
        state = gdk_window.get_state()
        return bool(
            state
            & (
                Gdk.WindowState.MAXIMIZED
                | Gdk.WindowState.FULLSCREEN
                | Gdk.WindowState.WITHDRAWN
            )
        )

    def capture(self):
        window = self._window
        if window is None or self._blocked(window):
            return
        try:
            w, h = window.get_size()
            x, y = window.get_position()
        except (TypeError, ValueError):
            return
        if w < MIN_W or h < MIN_H:
            return
        self.rect.update({"w": int(w), "h": int(h), "x": int(x), "y": int(y)})

    def _schedule(self):
        if self._timer is not None:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(DEBOUNCE_MS, self._tick)

    def _tick(self):
        self._timer = None
        self.flush()
        return False

    def _on_configure(self, _window, _event):
        if self._ready:
            self.capture()
            self._schedule()
        return False

    def _on_state(self, _window, event):
        maximized = bool(event.new_window_state & Gdk.WindowState.MAXIMIZED)
        self.rect["maximized"] = maximized
        if self._ready:
            if not maximized:
                self.capture()
            self._schedule()
        return False

    def _on_delete(self, _window, _event):
        # Window is still alive here: the last safe moment to read geometry.
        self.capture()
        self.flush()
        return False

    def _on_destroy(self, _window):
        self.flush()
        self._window = None
