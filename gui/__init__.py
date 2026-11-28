"""GTK3 front-end package. Pin API versions before any gi.repository import."""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
