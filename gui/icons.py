"""Button and menu icons that follow the desktop's icon visibility settings.

Cinnamon's Themes panel drives gtk-button-images and gtk-menu-images in
GtkSettings. A Gtk.Button carrying both a label and an image shows that image
only while the setting is on, provided always-show-image stays False. Menu items
are assembled by hand for the same reason: Gtk.ImageMenuItem resets its image to
icon-size MENU, which discards any explicit pixel size.
"""

from pathlib import Path

from gi.repository import GLib, GObject, Gtk

# Standard symbolic names, present in Mint-Y, Mint-X and Adwaita alike.
ICON_BY_LABEL = {
    "Apply changes": "document-save-symbolic",
    # step 1 - paths
    "Browse": "folder-symbolic",
    "Auto-detect": "edit-find-symbolic",
    "Reload saved": "document-revert-symbolic",
    "Pull MLOX rules": "folder-download-symbolic",
    "Pull MOMW seeds": "folder-download-symbolic",
    "Download MLOX": "folder-download-symbolic",
    "Update MLOX": "folder-download-symbolic",
    "Download Tools Pack": "folder-download-symbolic",
    "Update Tools Pack": "folder-download-symbolic",
    "Reinstall MLOX": "view-refresh-symbolic",
    "Reinstall Tools Pack": "view-refresh-symbolic",
    "Rule order": "view-list-symbolic",
    # step 2 - packs
    "Add pack": "list-add-symbolic",
    "Update custom mods": "view-refresh-symbolic",
    "List Source: Beta": "network-server-symbolic",
    "List Source: Release": "network-server-symbolic",
    "Check for updates": "view-refresh-symbolic",
    "Update": "momw-update-symbolic",
    "Up to date": "emblem-ok-symbolic",
    "Open Config Folder": "folder-symbolic",
    "About": "help-about-symbolic",
    "Download & Install": "folder-download-symbolic",
    "Fetch & Install": "folder-download-symbolic",
    "Install": "folder-download-symbolic",
    "Remove": "user-trash-symbolic",
    # step 3 - mods
    "Rebuild Config": "preferences-system-symbolic",
    "Sort": "view-sort-ascending-symbolic",
    "Accept changes": "emblem-ok-symbolic",
    "Reject changes": "process-stop-symbolic",
    # embedded terminal dialog
    "Accept": "emblem-ok-symbolic",
    # Mint-X draws process-stop-symbolic as a cross; the stop square is the
    # media glyph (owner 12-19).
    "Stop": "media-playback-stop-symbolic",
    # umo flags dialog
    "Reset to defaults": "document-revert-symbolic",
    "Run": "media-playback-start-symbolic",
    # rule order dialog
    "Up": "go-up-symbolic",
    "Down": "go-down-symbolic",
    "Default order": "document-revert-symbolic",
    "Save order": "document-save-symbolic",
    # dialogs and generic actions
    "Add": "list-add-symbolic",
    "Apply": "emblem-ok-symbolic",
    "OK": "emblem-ok-symbolic",
    "Save": "document-save-symbolic",
    "Open": "document-open-symbolic",
    "Retry": "view-refresh-symbolic",
    "Close": "window-close-symbolic",
    "Cancel": "window-close-symbolic",
    "Move to Trash": "user-trash-symbolic",
    # navigation
    "Previous": "go-previous-symbolic",
    "Next": "go-next-symbolic",
}

# Tried in order when the primary name is missing from the active icon theme.
# An entry that exhausts its chain ends up with no icon rather than a blank slot.
ICON_FALLBACKS = {
    "Apply changes": ("document-save-as-symbolic", "emblem-ok-symbolic"),
    "Browse": ("folder-open-symbolic", "document-open-symbolic"),
    "Auto-detect": ("system-search-symbolic",),
    "Reload saved": ("view-refresh-symbolic",),
    "Pull MLOX rules": ("document-save-symbolic",),
    "Pull MOMW seeds": ("document-save-symbolic",),
    "Rule order": ("view-sort-ascending-symbolic",),
    "Check for updates": (
        "emblem-synchronizing-symbolic",
        "software-update-available-symbolic",
    ),
    "Open Config Folder": ("folder-open-symbolic",),
    "About": ("dialog-information-symbolic",),
    "Update": ("view-refresh-symbolic",),
    "Download & Install": ("document-save-symbolic", "emblem-downloads-symbolic"),
    "Fetch & Install": ("document-save-symbolic", "emblem-downloads-symbolic"),
    "Install": ("document-save-symbolic", "emblem-downloads-symbolic"),
    "Rebuild Config": ("document-properties-symbolic",),
    "Run": ("system-run-symbolic", "media-playback-start-symbolic"),
    "Reset to defaults": ("edit-clear-symbolic", "view-refresh-symbolic"),
    "Up": ("pan-up-symbolic",),
    "Down": ("pan-down-symbolic",),
    "Default order": ("view-sort-ascending-symbolic", "edit-clear-symbolic"),
    "Save order": ("document-save-as-symbolic", "emblem-ok-symbolic"),
}

# Forward navigation reads better with the arrow trailing the word.
TRAILING = {"Next"}

# Stock IconSize.BUTTON renders at 16px and reads oversized beside the label.
# Icon sizes are an enum with no intermediate step, so an exact pixel size is set
# instead: 14px is about 12% smaller and stays crisp for symbolic icons.
ICON_PIXELS = 14

# window-close-symbolic draws its cross well inside the canvas, so at 14px the
# mark reads as a speck. These keep the stock size where the glyph needs it.
LABEL_PIXELS = {"Cancel": 16, "Close": 16}

# The button's internal box takes its image spacing from the theme, and Mint-X
# sets it to zero, so a small gap is carried by the image widget itself.
ICON_GAP = 2

# Menus keep a wider gap than buttons; 2px would glue the glyph to the word.
MENU_GAP = 6


def gtk_settings():
    """The single Gtk.Settings read point (brief 49)."""
    return Gtk.Settings.get_default()


def enabled():
    """Current button-icon setting, for code that needs to branch explicitly."""
    settings = gtk_settings()
    if settings is None:
        return False
    return bool(settings.get_property("gtk-button-images"))


def _normalise(label):
    """Tolerate mnemonic underscores and a trailing ellipsis in labels."""
    return (label or "").replace("_", "").replace("\u2026", "").strip()


def _resolve(label, theme):
    """First name in the chain that the active theme actually carries."""
    primary = ICON_BY_LABEL.get(label)
    if not primary:
        return None
    extra = ICON_FALLBACKS.get(label, ())
    if isinstance(extra, str):
        extra = (extra,)
    for name in (primary,) + tuple(extra):
        if name == OVERRIDE_ICON:
            if _private_theme().has_icon(name):
                return name
        elif theme.has_icon(name):
            return name
    return None


def _pixels(label):
    return LABEL_PIXELS.get(label, ICON_PIXELS)


def menu_icon(label):
    """Resolved icon name for a menu-like row (brief 50), or None."""
    theme = Gtk.IconTheme.get_default()
    if theme is None:
        return None
    return _resolve(_normalise(label), theme)


# Mint-X ships software-update-available-symbolic as a solid burst: its SVG
# carries no arrow cut-out (Adwaita's does), so the Update glyph ships with the
# app in icon_assets/ and is recolored by GTK's own symbolic loader. A private
# (non-singleton) IconTheme supplies the bundled name; the default theme keeps
# serving every other icon.
OVERRIDE_ICON = "momw-update-symbolic"
_override_theme = None


def _private_theme():
    global _override_theme
    if _override_theme is None:
        theme = Gtk.IconTheme.new()
        theme.prepend_search_path(str(Path(__file__).parent / "icon_assets"))
        theme.set_custom_theme("MomwSymbols")
        _override_theme = theme
    return _override_theme


def _override_image(pixels):
    info = _private_theme().lookup_icon(OVERRIDE_ICON, pixels, 0)
    image = Gtk.Image()

    def refresh(*_args):
        result = info.load_symbolic_for_context(image.get_style_context())
        pixbuf = result[0] if isinstance(result, tuple) else result
        image.set_from_pixbuf(pixbuf)

    image.connect("style-updated", refresh)
    image.connect("state-flags-changed", refresh)
    refresh()
    return image


# The application icon: window chrome and the About logo. Installed packages
# ship it in hicolor; a source checkout has no XDG icon path, so the repo's
# packaging/icons tree (same hicolor layout) joins the default theme's search
# path as a fallback.
APP_ICON = "momw-custom-integrator"


def ensure_app_icon():
    """Make APP_ICON resolvable in every install mode and set it as the
    default window icon."""
    theme = Gtk.IconTheme.get_default()
    if theme is not None and not theme.has_icon(APP_ICON):
        theme.prepend_search_path(
            str(Path(__file__).resolve().parent.parent / "packaging" / "icons")
        )
    # GTK3 applies a default icon NAME only to windows existing at call time;
    # windows created later read the default icon LIST, so load the pixbufs.
    pixbufs = []
    for size in (16, 32, 48, 64, 128, 256):
        try:
            pb = theme.load_icon(APP_ICON, size, Gtk.IconLookupFlags.FORCE_SIZE)
        except GLib.Error:
            continue
        if pb is not None:
            pixbufs.append(pb)
    if pixbufs:
        Gtk.Window.set_default_icon_list(pixbufs)
    else:
        Gtk.Window.set_default_icon_name(APP_ICON)


def _icon_image(name, icon_size, pixels=None):
    """The single Gtk.Image.new_from_icon_name creation point (brief 49)."""
    if name == OVERRIDE_ICON:
        return _override_image(pixels or 16)
    image = Gtk.Image.new_from_icon_name(name, icon_size)
    if pixels is not None:
        image.set_pixel_size(pixels)
    return image


def button_image(button, name, icon_size=Gtk.IconSize.BUTTON, pixels=None,
                 position=None):
    """Attach a named icon to a button-like widget, with side and size
    (brief 49). position=None leaves the widget's default image side; pixels
    None keeps the stock icon-size render."""
    image = _icon_image(name, icon_size, pixels)
    button.set_image(image)
    if position is not None:
        button.set_image_position(position)
    return image


def decorate(btn, icon_name=None):
    """Attach a downscaled icon, leaving visibility to gtk-button-images.

    always-show-image is deliberately untouched: forcing it True would show the
    icon even to users who turned the desktop option off. A button without a
    label is icon-only: GTK shows its image regardless of the setting, and no
    gap margin is added, so the padding stays symmetric (brief 58).
    """
    label = _normalise(btn.get_label())
    theme = Gtk.IconTheme.get_default()
    if theme is None:
        return btn
    if icon_name is None:
        icon_name = _resolve(label, theme)
    elif not theme.has_icon(icon_name):
        return btn
    if not icon_name:
        return btn
    image = _icon_image(icon_name, Gtk.IconSize.BUTTON, _pixels(label))
    trailing = label in TRAILING
    if label:
        # The gap separates the glyph from the word; an icon-only button has
        # no word, and a margin would pad one side only.
        if trailing:
            image.set_margin_start(ICON_GAP)
        else:
            image.set_margin_end(ICON_GAP)
    btn.set_image(image)
    if trailing:
        btn.set_image_position(Gtk.PositionType.RIGHT)
    return btn


def decorate_menu_item(item, icon_name=None):
    """Build icon plus label by hand inside a plain Gtk.MenuItem.

    Gtk.ImageMenuItem forces its image back to icon-size MENU on style updates,
    so an explicit pixel size never survives there. Owning the child box keeps
    the size, and binding the image's visible property to gtk-menu-images gives
    the same live behaviour the buttons get. no-show-all keeps show_all() from
    overriding that binding. The enum is BindingFlags, matching GBindingFlags.
    """
    theme = Gtk.IconTheme.get_default()
    if theme is None or not isinstance(item, Gtk.MenuItem):
        return item
    text = _normalise(item.get_label())
    if icon_name is None:
        icon_name = _resolve(text, theme)
    if not icon_name or not theme.has_icon(icon_name):
        return item
    image = _icon_image(icon_name, Gtk.IconSize.MENU, _pixels(text))
    image.set_no_show_all(True)
    settings = gtk_settings()
    if settings is not None:
        settings.bind_property(
            "gtk-menu-images", image, "visible", GObject.BindingFlags.SYNC_CREATE
        )
    else:
        image.show()
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=MENU_GAP)
    box.pack_start(image, False, False, 0)
    box.pack_start(Gtk.Label(label=text, xalign=0.0), True, True, 0)
    child = item.get_child()
    if child is not None:
        item.remove(child)
    item.add(box)
    box.show_all()
    return item


def decorate_dialog(dlg):
    """Icons for add_button children, each sized to its own content.

    A Gtk.ButtonBox makes its children homogeneous, so one long label stretches
    every other button to match; opting out lets Cancel hug its own text.
    """
    area = dlg.get_action_area()
    if area is None:
        return dlg
    for child in area.get_children():
        if isinstance(child, Gtk.Button):
            decorate(child)
            try:
                area.set_child_non_homogeneous(child, True)
            except (AttributeError, TypeError):
                pass
    return dlg
