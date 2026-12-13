"""Small native GTK3 helpers shared by every screen."""

import os
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from gui.icons import (
    ICON_PIXELS,
    MENU_GAP,
    _icon_image,
    button_image,
    decorate,
    decorate_menu_item,
    gtk_settings,
    menu_icon,
)
from momw_integrator.text import expand_home, normalize_path_part

STEP_LABELS = ("Paths", "Mod Packs", "Mods")

# App-set spacing (brief 40): one shared constant per repeated value, values
# preserved from the owner-tuned dialog contracts. Theme padding is not overridden.
SECTION_GAP = 20  # action row kept clear of the wrapped body text
DIALOG_PAD = 8  # dialog content border and the empty gap above the button row
DIALOG_SPACING = 4  # dialog content spacing

# Size tokens (brief 49): current values named, NOT unified (owner pixels).
MODS_LOADING_WIDTH = 520  # step-3 loading page
MODS_STATE_WIDTH = 560  # step-3 notice and failed pages
ADAPT_BODY_WIDTH = 568  # RuleAdaptDialog content box
ADAPT_TABLE_WIDTH = 536  # RuleAdaptDialog table scroll
MODS_TAB_WIDTH = 150  # custom mods tab labels
PENDING_TAB_WIDTH = 104  # Pending tab label
# Run in terminal: one pinned footprint for every task, measured from Refresh
# Baseline (brief 58). The wrap cap keeps the labels' natural width inside it.
TERMINAL_WIDTH = 470
TERMINAL_HEIGHT = 266
TERMINAL_LABEL_CHARS = 54
SEPARATOR_GAP = 4  # flags dialog footer separator padding
SEPARATOR_GAP_NONE = 0  # step-body separator padding (packs, paths)
POPOVER_SEPARATOR_MARGIN = 3  # Mint-X reference breathing room (owner 12-11)


def fixed_dialog(dialog):
    """The brief-11 fixed footprint: 420x260, non-resizable, centred on the
    parent. resizable=False sizes to the content's NATURAL request, ignoring
    the default, so the size is pinned as well. Returns the content area with
    the standard spacing/border applied."""
    dialog.set_default_size(420, 260)
    dialog.set_resizable(False)
    dialog.set_size_request(420, 260)
    dialog.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
    area = dialog.get_content_area()
    area.set_spacing(DIALOG_SPACING)
    area.set_border_width(DIALOG_PAD)
    return area


def pack_dialog_body(area, body):
    """Capped wrapped body, expanding filler, then the fixed gap above the
    button row (a small fixed gap, not border padding)."""
    body.set_max_width_chars(46)
    area.pack_start(body, False, False, 0)
    area.pack_start(Gtk.Box(), True, True, 0)
    gap = Gtk.Box()
    gap.set_size_request(-1, DIALOG_PAD)
    area.pack_start(gap, False, False, 0)


_CARD_STYLE_DONE = False


def step_tip(index):
    """Tooltip naming the destination step, e.g. 'Proceed to Step 2 - Mod Packs'."""
    if 0 <= index < len(STEP_LABELS):
        return "Proceed to Step %d - %s" % (index + 1, STEP_LABELS[index])
    return "Proceed to the next step"


def _pick_icon(*names):
    theme = Gtk.IconTheme.get_default()
    for name in names:
        if theme.has_icon(name):
            return name
    return None


def ensure_card_style(widget):
    """Minimal CSS: selected-card border and loader box, themed by the desktop."""
    global _CARD_STYLE_DONE
    if _CARD_STYLE_DONE:
        return
    css = (
        ".pack-card { border: 2px solid transparent; border-radius: 8px; }"
        ".pack-card-selected { border-color: @theme_selected_bg_color; }"
        ".loader-box { background-color: alpha(@theme_bg_color, 0.96); "
        "border: 1px solid @borders; border-radius: 10px; }"
    )
    provider = Gtk.CssProvider()
    provider.load_from_data(css.encode("utf-8"))
    screen = Gdk.Screen.get_default()
    assert screen is not None
    Gtk.StyleContext.add_provider_for_screen(
        screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _CARD_STYLE_DONE = True


def vbox(spacing=10):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)


def hbox(spacing=8):
    return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=spacing)


def bold(text):
    lb = Gtk.Label(label=text, xalign=0.0)
    lb.set_markup("<b>" + GLib.markup_escape_text(text) + "</b>")
    return lb


def dim(text, wrap=False, lines=0):
    from gi.repository import Pango

    lb = Gtk.Label(label=text, xalign=0.0)
    lb.get_style_context().add_class("dim-label")
    if wrap:
        lb.set_line_wrap(True)
        lb.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        lb.set_max_width_chars(64)
        if lines:
            lb.set_lines(lines)
            lb.set_ellipsize(Pango.EllipsizeMode.END)
    return lb


def frame(label, child, padding=14):
    fr = Gtk.Frame(label=label)
    box = vbox(spacing=12)
    box.set_border_width(padding)
    box.pack_start(child, True, True, 0)
    fr.add(box)
    return fr


def card(child, padding=10):
    """Native framed container, used for a single mod pack card."""
    fr = Gtk.Frame()
    fr.set_shadow_type(Gtk.ShadowType.IN)
    box = vbox(spacing=6)
    box.set_border_width(padding)
    box.pack_start(child, True, True, 0)
    fr.add(box)
    return fr


def button(text, cb=None, tip=None, style=None, icon=None):
    # Empty text builds an icon-only button with NO label child: GTK keeps such
    # an image visible regardless of gtk-button-images, and no empty label or
    # box spacing pads the icon asymmetrically (brief 58, the burger reference).
    b = Gtk.Button(label=text) if text else Gtk.Button()
    if style:
        b.get_style_context().add_class(style)
    if cb:
        b.connect("clicked", cb)
    if tip:
        # Native tooltips also fire on insensitive widgets, which is how a
        # disabled Sort button explains what is still missing.
        b.set_tooltip_text(tip)
    decorate(b, icon)
    return b


def _button_label_widget(btn):
    stack = [btn]
    while stack:
        widget = stack.pop()
        if isinstance(widget, Gtk.Label):
            return widget
        if isinstance(widget, Gtk.Container):
            stack.extend(widget.get_children())
    return None


def button_label(btn):
    """The visible label text (the internal GtkLabel, not the stale property)."""
    label = _button_label_widget(btn)
    return label.get_text() if label is not None else btn.get_label()


def set_button_label(btn, text):
    """Rename a button WITHOUT Gtk.Button.set_label's child rebuild.

    set_label destroys and recreates the label (and re-boxes the image); under
    a scrolled window that rebuild intermittently loses its expose and the
    button renders blank (owner 12-13). Editing the existing GtkLabel in place
    keeps the widgets, the icon and the invalidation intact.
    """
    label = _button_label_widget(btn)
    if label is None:
        btn.set_label(text)
    elif label.get_text() != text:
        label.set_text(text)


def menu_button(tip=None, icon=None, fallback=None):
    """The single Gtk.MenuButton creation point (brief 58): an icon-only
    header button, built like the burger reference - no label child while the
    theme carries the icon, so the image stays visible with gtk-button-images
    off and its padding stays symmetric. fallback labels the button when the
    icon theme lacks the name."""
    b = Gtk.MenuButton()
    if tip:
        b.set_tooltip_text(tip)
    theme = Gtk.IconTheme.get_default()
    if icon and theme is not None and theme.has_icon(icon):
        button_image(b, icon, pixels=ICON_PIXELS)
    elif fallback:
        b.set_label(fallback)
    return b


def menu_item(label, cb=None, args=(), tip=None, sensitive=True, icon=None):
    """The single Gtk.MenuItem creation point (brief 49). icon=None resolves
    by label through decorate_menu_item, so labels without a mapping stay
    iconless; args ride the activate signal as user data."""
    item = Gtk.MenuItem(label=label)
    item.set_sensitive(sensitive)
    if tip:
        item.set_tooltip_text(tip)
    if cb is not None:
        item.connect("activate", cb, *args)
    decorate_menu_item(item, icon)
    return item


def popover_row(label, cb=None, args=(), tip=None, sensitive=True, icon=None):
    """The single Gtk.ModelButton creation point (brief 50): a row for a
    hand-composed popover. ModelButton's own icon property never shows beside
    text (update_visibility: iconic || !has_text), so the row carries its own
    icon+label box; gtk-menu-images visibility is a settings notify handler,
    disconnected on destroy."""
    row = Gtk.ModelButton()
    row.set_property("centered", False)
    row.set_sensitive(sensitive)
    if tip:
        row.set_tooltip_text(tip)
    if cb is not None:
        row.connect("clicked", cb, *args)
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=MENU_GAP)
    name = icon or menu_icon(label)
    theme = Gtk.IconTheme.get_default()
    if name and theme is not None and theme.has_icon(name):
        image = _icon_image(name, Gtk.IconSize.MENU, ICON_PIXELS)
        image.set_no_show_all(True)
        settings = gtk_settings()
        if settings is None:
            image.show()
        else:
            def sync(*_):
                image.set_visible(bool(settings.get_property("gtk-menu-images")))

            handler = settings.connect("notify::gtk-menu-images", sync)
            row.connect("destroy", lambda *_: settings.disconnect(handler))
            sync()
        box.pack_start(image, False, False, 0)
    box.pack_start(Gtk.Label(label=label, xalign=0.0), True, True, 0)
    # GtkBin.add refuses a second child: drop ModelButton's internal box first.
    inner = row.get_child()
    if inner is not None:
        row.remove(inner)
    row.add(box)
    box.show_all()
    return row


POPOVER_PAD = 6  # burger-menu reference border, the popover standard (owner 12-14)


def popover_box():
    """The standard popover content container (burger-menu reference, owner
    12-14): a zero-spacing vbox with the reference border. Pack popover_row()
    and popover_separator() into it so every popover shares the burger's
    padding and row rhythm."""
    box = vbox(spacing=0)
    box.set_border_width(POPOVER_PAD)
    return box


def popover_list_provider():
    """Row height for a popover checkbox list, matched to the burger-menu
    reference (owner 12-14): probe a ModelButton's theme min-height and apply it
    to rows carrying the `folder-row` class. Horizontal padding stays 0 so the
    checkboxes align with the search entry's left edge; the separator row
    carries no class and keeps its own padded margin."""
    probe = Gtk.Popover()
    ref = Gtk.ModelButton(label="reference")
    probe.add(ref)
    min_height = ref.get_style_context().get_property(
        "min-height", Gtk.StateFlags.NORMAL
    )
    provider = Gtk.CssProvider()
    # Zero the theme's left margin on the check indicator node so the square
    # starts at the row's left edge, flush with the search entry (owner 12-14).
    provider.load_from_data(
        (".folder-row { min-height: %dpx; }"
         ".folder-row check { margin-left: 0; }" % min_height).encode()
    )
    return provider


def _separator_probes():
    """Fresh unshown widgets carrying the theme's RAW popover and menu
    separator colours: a standalone Gtk.StyleContext resolves no theme, the
    live separator's own context would include our correction, and a cached
    probe menu keeps stale colours across theme switches (probed)."""
    pop = Gtk.Popover()
    psep = Gtk.Separator()
    pop.add(psep)
    menu = Gtk.Menu()
    msep = Gtk.SeparatorMenuItem()
    menu.append(msep)
    # The menu must outlive the call: dropping it unparents the probe item
    # and its style path loses the menu ancestor (probed).
    return pop, psep, msep, menu


def _separator_rule():
    """Uniform Mint-X reference margin on every theme (owner 12-11), plus a
    colour fix where the theme paints `popover separator` with the popover
    background itself (Mint-L/Mint-Y, light and dark): an invisible line.
    Borrow the theme's own menu separator colour there. Themes drawing a
    visible line - background or borders, as Mint-X does - keep their colour."""
    pop, psep, msep, _menu = _separator_probes()
    state = Gtk.StateFlags.NORMAL
    bg = pop.get_style_context().get_background_color(state)
    ctx = psep.get_style_context()
    invisible = ctx.get_background_color(state).to_string() == bg.to_string()
    if invisible:
        for side in ("top", "bottom"):
            # border-*-color defaults to opaque currentColor even at zero width.
            if ctx.get_property("border-%s-width" % side, state) == 0:
                continue
            border = ctx.get_property("border-%s-color" % side, state)
            if border.alpha > 0 and border.to_string() != bg.to_string():
                invisible = False
    rule = "separator { margin: %dpx 0;" % POPOVER_SEPARATOR_MARGIN
    if invisible:
        color = msep.get_style_context().get_background_color(state)
        rule += " background-color: %s;" % color.to_string()
    return rule + " }"


def popover_separator():
    """The single Gtk.Separator creation point for popover content (owner
    12-11): a per-widget provider applies _separator_rule(), re-decided on
    gtk-theme-name changes so theme switches re-evaluate. Healthy themes
    keep the theme's own line colour; the vertical margin follows the Mint-X
    reference on every theme."""
    sep = Gtk.Separator()
    provider = Gtk.CssProvider()
    sep.get_style_context().add_provider(
        provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    applied = {"rule": ""}

    def sync(*_):
        rule = _separator_rule()
        if rule != applied["rule"]:
            applied["rule"] = rule
            provider.load_from_data(rule.encode("utf-8"))

    settings = gtk_settings()
    if settings is not None:
        # Idle: the screen's theme provider reloads after the notify, and a
        # hidden popover's separator gets no style-updated of its own.
        handler = settings.connect(
            "notify::gtk-theme-name",
            lambda *_: GLib.idle_add(lambda: (sync(), False)[1]),
        )
        sep.connect("destroy", lambda *_: settings.disconnect(handler))
    sync()
    return sep


def nav_pair(*buttons, spacing=6):
    row = hbox(spacing=0)
    group = hbox(spacing=spacing)
    for b in buttons:
        group.pack_start(b, False, False, 0)
    row.pack_end(group, False, False, 0)
    return row


def spacer():
    b = Gtk.Box()
    b.set_hexpand(True)
    return b


def scrolled(child, min_height=0):
    sw = Gtk.ScrolledWindow()
    sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    sw.set_shadow_type(Gtk.ShadowType.NONE)
    # Overlay keeps the scrollbar out of the layout (no reserved gutter).
    sw.set_overlay_scrolling(True)
    sw.add(child)
    sw.set_hexpand(True)
    sw.set_vexpand(True)
    if min_height:
        sw.set_min_content_height(min_height)

    # The overlay slider can keep a stale position while the content scrolls
    # inside a Stack page; it only repaints on the next focus change. Forcing a
    # draw on every adjustment change keeps the thumb in sync.
    bar = sw.get_vscrollbar()

    def repaint(*_args):
        sw.queue_draw()
        if bar is not None:
            bar.queue_draw()

    for signal in ("value-changed", "changed"):
        sw.get_vadjustment().connect(signal, repaint)
    return sw


def short_path(path, root=None):
    p = str(path)
    for base in (root, str(Path.home() / "Modding" / "mwmods"), str(Path.home())):
        if base and p.startswith(str(base) + os.sep):
            return p[len(str(base)) + 1 :]
    return p


def smart_match(query, *fields):
    q = query.strip().lower()
    if not q:
        return True
    hay = " ".join(str(f) for f in fields).lower()
    nhay = normalize_path_part(hay)
    for tok in q.split():
        neg = tok.startswith("!")
        t = tok[1:] if neg else tok
        if not t:
            continue
        hit = t in hay or normalize_path_part(t) in nhay
        if neg and hit:
            return False
        if not neg and not hit:
            return False
    return True


class PathRow(Gtk.Box):
    """Caption, Entry + Browse, and a status line under the field."""

    def __init__(self, title, placeholder, folder=False, on_change=None, tip=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.folder = folder
        self.on_change = on_change
        self.tip = tip
        self._state = ""
        self._note = ""

        head = hbox(spacing=6)
        cap = bold(title)
        if tip:
            cap.set_tooltip_text(tip)
        head.pack_start(cap, False, False, 0)
        head.pack_start(spacer(), True, True, 0)
        self.pack_start(head, False, False, 0)

        row = hbox(spacing=6)
        self.entry = Gtk.Entry()
        self.entry.set_placeholder_text(placeholder)
        self.entry.set_hexpand(True)
        if tip:
            self.entry.set_tooltip_text(tip)
        self.entry.connect("changed", self._changed)
        row.pack_start(self.entry, True, True, 0)
        self.browse_btn = button(
            "Browse",
            self._browse,
            tip="Pick a folder in the file chooser"
            if folder
            else "Pick a file in the file chooser",
        )
        row.pack_start(self.browse_btn, False, False, 0)
        self.pack_start(row, False, False, 0)

        self.status = dim("")
        self.pack_start(self.status, False, False, 0)

    def set_note(self, text):
        self._note = text or ""
        self._refresh_icon()

    def _compose(self):
        text = self._state
        if self._note:
            text = (text + " - " + self._note) if text else self._note
        return text

    def _refresh_icon(self):
        value = self.entry.get_text().strip()
        pos = Gtk.EntryIconPosition.SECONDARY
        if not value:
            self._state = ""
            self.entry.set_icon_from_icon_name(pos, None)
            self.entry.set_icon_tooltip_text(pos, None)
            self.status.set_text(self._compose())
            return
        p = Path(expand_home(value))
        ok = p.is_dir() if self.folder else p.is_file()
        self._state = "Found" if ok else "Path does not exist"
        icon = (
            _pick_icon(
                "emblem-ok-symbolic", "emblem-default-symbolic", "emblem-default"
            )
            if ok
            else _pick_icon("dialog-warning-symbolic", "dialog-warning")
        )
        self.entry.set_icon_from_icon_name(pos, icon)
        self.entry.set_icon_tooltip_text(pos, self._compose())
        self.status.set_text(self._compose())

    def _changed(self, *_):
        self._refresh_icon()
        if self.on_change:
            self.on_change()

    def _browse(self, *_):
        action = (
            Gtk.FileChooserAction.SELECT_FOLDER
            if self.folder
            else Gtk.FileChooserAction.OPEN
        )
        top = self.get_toplevel()
        dlg = Gtk.FileChooserDialog(
            title="Select path",
            transient_for=top if isinstance(top, Gtk.Window) else None,
            action=action,
        )
        dlg.add_buttons(
            "Cancel", Gtk.ResponseType.CANCEL, "Select", Gtk.ResponseType.OK
        )
        cur = self.entry.get_text().strip()
        if cur:
            p = Path(expand_home(cur))
            dlg.set_current_folder(str(p if p.is_dir() else p.parent))
        else:
            dlg.set_current_folder(str(Path.home()))
        if not self.folder:
            f = Gtk.FileFilter()
            f.set_name("openmw.cfg / *.toml")
            f.add_pattern("*.cfg")
            f.add_pattern("*.toml")
            dlg.add_filter(f)
            allf = Gtk.FileFilter()
            allf.set_name("All files")
            allf.add_pattern("*")
            dlg.add_filter(allf)
        if dlg.run() == Gtk.ResponseType.OK:
            self.entry.set_text(dlg.get_filename() or "")
        dlg.destroy()

    def value(self):
        v = self.entry.get_text().strip()
        # Persisted paths are absolute: a typed ~ is expanded like $HOME.
        return expand_home(os.path.expanduser(v)) if v else ""

    def set_value(self, v):
        self.entry.set_text(v or "")


class TerminalProgressDialog(Gtk.Dialog):
    """Non-modal notice shown while an external terminal owns the workflow."""

    def __init__(self, parent, title, note=""):
        super().__init__(title="Running in terminal", transient_for=parent, modal=False)
        # One pinned footprint for every task (brief 58). resizable=False sizes
        # to the content's NATURAL request, so the wrap cap below keeps the
        # natural width inside the pin instead of widening the window.
        self.set_default_size(TERMINAL_WIDTH, TERMINAL_HEIGHT)
        self.set_resizable(False)
        self.set_size_request(TERMINAL_WIDTH, TERMINAL_HEIGHT)
        self.set_deletable(False)
        # The notice must not steal focus from the terminal it announces: under
        # focus-stealing prevention a focused dialog makes the asynchronously
        # mapped terminal open behind it (brief 21).
        self.set_focus_on_map(False)
        area = self.get_content_area()
        area.set_spacing(10)
        area.set_border_width(16)
        # no_show_all: show_all() must not resurrect the empty action-area box
        action_box = area.get_children()[0]
        action_box.set_no_show_all(True)
        action_box.hide()
        row = hbox(spacing=10)
        spinner = Gtk.Spinner()
        spinner.start()
        row.pack_start(spinner, False, False, 0)
        row.pack_start(bold(title), True, True, 0)
        area.pack_start(row, False, False, 0)
        body = dim(
            "The command runs in your own terminal window and closes automatically "
            "on success. On failure the window stays open so you can read the log.",
            wrap=True,
        )
        body.set_max_width_chars(TERMINAL_LABEL_CHARS)
        area.pack_start(body, False, False, 0)
        if note:
            note_label = dim(note, wrap=True)
            note_label.set_max_width_chars(TERMINAL_LABEL_CHARS)
            area.pack_start(note_label, False, False, 0)
        self.cancel_btn = button(
            "Cancel", tip="Stop waiting and terminate the running command"
        )
        bar = hbox()
        bar.pack_end(self.cancel_btn, False, False, 0)
        area.pack_end(bar, False, False, 0)

    def connect_cancel(self, callback):
        self.cancel_btn.connect("clicked", lambda *_: callback())
