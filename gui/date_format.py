"""Nemo-style date formatting for the Last updated column (brief 82).

A verbatim port of nemo-file.c format_date_time, NEMO_DATE_FORMAT_REGULAR:
local-midnight day buckets - today %H:%M, yesterday "Yesterday", <7 days %A,
same year %-e %B, else %-e %b %Y; the 12h variant %-l:%M %p when the desktop
clock is 12h (org.cinnamon.desktop.interface clock-use-24h, the key Nemo
reads). Month/weekday names follow the locale GTK initialized.
"""

import time
from datetime import datetime

from gi.repository import Gio

_CLOCK_SCHEMA = "org.cinnamon.desktop.interface"
_clock = None
_clock_resolved = False


def _use_24h():
    """The desktop clock format; 24h when the Cinnamon schema is absent."""
    global _clock, _clock_resolved
    if not _clock_resolved:
        _clock_resolved = True
        source = Gio.SettingsSchemaSource.get_default()
        if source is not None and source.lookup(_CLOCK_SCHEMA, True) is not None:
            _clock = Gio.Settings.new(_CLOCK_SCHEMA)
    return True if _clock is None else _clock.get_boolean("clock-use-24h")


def format_date(ts, now=None, use_24=None):
    """One Nemo REGULAR date string for an epoch timestamp, in local time.

    now and use_24 are injection points for the formatter gate; production
    callers pass only the timestamp.
    """
    if use_24 is None:
        use_24 = _use_24h()
    dt = datetime.fromtimestamp(ts)
    now_dt = datetime.fromtimestamp(time.time() if now is None else now)
    days_ago = (
        now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        - dt.replace(hour=0, minute=0, second=0, microsecond=0)
    ).days
    if days_ago < 1:
        fmt = "%H:%M" if use_24 else "%-l:%M %p"
    elif days_ago < 2:
        fmt = "Yesterday"
    elif days_ago < 7:
        fmt = "%A"
    elif dt.year == now_dt.year:
        fmt = "%-e %B"
    else:
        fmt = "%-e %b %Y"
    return dt.strftime(fmt)