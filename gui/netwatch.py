"""Connectivity watch for the status line: network up/down and VPN changes.

GNetworkMonitor reports availability (cable, Wi-Fi, and the connectivity
recheck a VPN toggle triggers). NetworkManager's ActiveConnections property
adds the VPN identity the monitor cannot name. Notifications only: the lost
event also aborts in-flight requests (App.on_network_change), and each job
then reports its own short failure.
Degrades to the monitor alone when NetworkManager is unreachable (non-NM
host or a sandbox without system-bus access).
"""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gio, GLib

_NM = "org.freedesktop.NetworkManager"
_NM_PATH = "/org/freedesktop/NetworkManager"
_ACTIVE = "org.freedesktop.NetworkManager.Connection.Active"
# NM flaps ActiveConnections during a switch; one settle reads the final state.
_SETTLE_MS = 400
_CALL_TIMEOUT_MS = 500

# Tooltip of every request button while the network is down. GTK3 shows
# tooltips on insensitive widgets (measured), so the reason stays reachable.
OFF_TIP = "No network connection - reconnect to run this request."


class NetWatch:
    def __init__(self, app):
        self.app = app
        self._closed = False
        self._settle_src = None
        self._monitor = Gio.NetworkMonitor.get_default()
        self._avail = self._monitor.get_network_available()
        self._monitor.connect("network-changed", self._changed)
        app.win.connect("destroy", self._on_destroy)
        self._bus = None
        self._vpn = None
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
            # arg0 matches the changed interface: only NM's own properties.
            self._bus.signal_subscribe(
                None,
                "org.freedesktop.DBus.Properties",
                "PropertiesChanged",
                _NM_PATH,
                _NM,
                Gio.DBusSignalFlags.NONE,
                self._props_changed,
            )
            self._vpn = self._vpn_ids()
        except GLib.Error:
            self._bus = None

    @property
    def available(self):
        return self._avail

    def _changed(self, _monitor, _available):
        self._schedule()

    def _props_changed(self, _bus, _sender, _path, _iface, _signal, params):
        try:
            _iface_name, changed, _invalidated = params.unpack()
        except (TypeError, ValueError):
            return
        if "ActiveConnections" in changed:
            self._schedule()

    def _schedule(self):
        if self._closed:
            return
        if self._settle_src is not None:
            GLib.source_remove(self._settle_src)
        self._settle_src = GLib.timeout_add(_SETTLE_MS, self._settle)

    def _settle(self):
        self._settle_src = None
        if self._closed:
            return False
        avail = self._monitor.get_network_available()
        if avail != self._avail:
            self._avail = avail
            self.app.on_network_change(avail)
            if avail:
                self.app.say("Network connection restored.")
            else:
                self.app.say("Network connection lost.", "warn")
        vpn = self._vpn_ids()
        if vpn is not None and self._vpn is not None:
            for name in sorted(vpn - self._vpn):
                self.app.say("VPN connected: %s." % name)
            for name in sorted(self._vpn - vpn):
                self.app.say("VPN disconnected: %s." % name, "warn")
        if vpn is not None:
            self._vpn = vpn
        return False

    def _vpn_ids(self):
        """Ids of the active VPN connections; None when NM cannot be read."""
        if self._bus is None:
            return None
        paths = self._get(_NM_PATH, _NM, "ActiveConnections")
        if paths is None:
            return None
        ids = set()
        for path in paths:
            if self._get(path, _ACTIVE, "Vpn"):
                ids.add(self._get(path, _ACTIVE, "Id") or path)
        return ids

    def _get(self, path, interface, prop):
        try:
            reply = self._bus.call_sync(
                _NM,
                path,
                "org.freedesktop.DBus.Properties",
                "Get",
                GLib.Variant("(ss)", (interface, prop)),
                None,
                Gio.DBusCallFlags.NONE,
                _CALL_TIMEOUT_MS,
                None,
            )
            return reply.unpack()[0]
        except GLib.Error:
            return None

    def _on_destroy(self, *_):
        self._closed = True
        if self._settle_src is not None:
            GLib.source_remove(self._settle_src)
            self._settle_src = None