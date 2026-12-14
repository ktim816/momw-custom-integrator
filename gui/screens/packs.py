"""Step 2 - pack cards. Install / Update open the umo flag dialog with Run."""


from gi.repository import Gtk

from gui.widgets import SEPARATOR_GAP_NONE, bold, button, dim, frame, hbox, nav_pair, spacer, step_tip, vbox


class RemoveDialog(Gtk.Dialog):
    TRASH = 1
    DELETE = 2

    def __init__(self, app, pack, root):
        super().__init__(title="Remove " + pack, transient_for=app.win, modal=True)
        self.set_default_size(500, 260)
        cancel = self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        cancel.set_tooltip_text("Leave the pack folder untouched")
        trash = self.add_button("Move to Trash", self.TRASH)
        trash.get_style_context().add_class("suggested-action")
        trash.set_tooltip_text("Reversible: the folder goes to the desktop trash")
        delete = self.add_button("Delete Permanently", self.DELETE)
        delete.get_style_context().add_class("destructive-action")
        delete.set_tooltip_text("Irreversible: type the pack name to unlock")
        delete.set_sensitive(False)

        area = self.get_content_area()
        area.set_spacing(10)
        area.set_border_width(16)
        area.pack_start(bold("Remove mod pack folder"), False, False, 0)
        area.pack_start(dim(root, wrap=True), False, False, 0)
        area.pack_start(
            dim("Trash is reversible; permanent delete is not."), False, False, 0
        )
        area.pack_start(
            bold("Type the pack name to enable permanent delete"), False, False, 0
        )
        self.entry = Gtk.Entry()
        self.entry.set_placeholder_text(pack)
        self.entry.connect(
            "changed",
            lambda *_: delete.set_sensitive(self.entry.get_text().strip() == pack),
        )
        area.pack_start(self.entry, False, False, 0)
        from gui.icons import decorate_dialog

        decorate_dialog(self)
        self.show_all()
from gui.screens.packs_cards import PacksCards
from gui.screens.packs_load import PacksLoad
from gui.screens.packs_nav import PacksNav
from gui.screens.packs_tips import (
    CHECK_TIP,
    CHECKING_VERSION_TIP,
    REBUILD_TIP,
    RETRY_TIP,
    SYNC_SUFFIX,
    VERSION_DEBT_TIP,
    VERSION_UNKNOWN_TIP,
    openmw_block_tip,
    openmw_pending_tip,
    source_name,
    unknown_reason,
)


class PacksScreen(PacksCards, PacksLoad, PacksNav, Gtk.Box):
    def __init__(self, app):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.app = app
        self.set_halign(Gtk.Align.FILL)
        self.set_valign(Gtk.Align.FILL)
        self.set_border_width(16)
        self.rows_by_name = {}
        self.installed = {}
        self.selected = ""
        self._updating = False
        self._nav_enabled = True
        # Per-list version badge beside each Update button.
        self._badges = []
        # Per-card configured-state label, refreshed from the live cfg reading.
        self._state_labels = {}

        body = vbox(spacing=10)
        body.pack_start(bold("Choose Mod Pack"), False, False, 0)
        body.pack_start(
            dim(
                "Click a card to select an installed pack. Install and Update open the umo "
                "flags window, where Run starts the command in your own terminal."
            ),
            False,
            False,
            0,
        )
        # Engine requirement bar (brief 24): the engine, not a list version.
        self.openmw_bar = Gtk.InfoBar()
        self.openmw_bar.set_no_show_all(True)
        self.openmw_bar_label = Gtk.Label(xalign=0.0)
        self.openmw_bar_label.set_line_wrap(True)
        self.openmw_bar.get_content_area().pack_start(
            self.openmw_bar_label, False, False, 0
        )
        self.openmw_check = self.openmw_bar.add_button("Check again", 1)
        self.openmw_check.set_tooltip_text(
            "Run openmw --version again after updating the engine"
        )
        # Flat: the message-type box is the ONE background painter; a gradient
        # button would add a second painted region inside the bar.
        self.openmw_check.get_style_context().add_class("flat")
        self._openmw_bar_no_anim()
        self.openmw_bar.connect("response", self._openmw_bar_response)
        body.pack_start(self.openmw_bar, False, False, 0)

        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.listbox.set_activate_on_single_click(True)
        self.listbox.connect("row-selected", self._row_selected)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_vexpand(True)
        sw.add(self.listbox)
        body.pack_start(sw, True, True, 0)

        self.index_info = dim("")
        body.pack_start(self.index_info, False, False, 0)
        body.pack_start(Gtk.Separator(), False, False, SEPARATOR_GAP_NONE)

        nav = hbox()
        self.nav_row = nav
        self.scan_btn = button(
            "Update custom mods",
            lambda *_: app.scan_custom_mods(),
            tip="Review umo flags for the custom list, then Run. Afterwards "
            "custom/umo is walked again and newly appeared mods are grouped as New.",
        )
        nav.pack_start(self.scan_btn, False, False, 0)
        self.source_btn = button(
            self._source_label(),
            self._source_clicked,
            tip="Switch the source the catalog, umo and momw-configurator "
            "use: Release (master) or Beta (beta). Each click flips the "
            "source, applies immediately and reloads the cards.",
        )
        nav.pack_start(self.source_btn, False, False, 0)
        # Created here, but the app header owns it; see pack_check_fallback.
        self.check_btn = button(
            "Check for updates",
            lambda *_: app.refresh_catalog_now(),
            tip=CHECK_TIP,
        )
        nav.pack_start(spacer(), True, True, 0)
        self.prev_btn = button(
            "Previous", lambda *_: app.goto("paths"), tip=step_tip(0)
        )
        self.next_btn = button(
            "Next",
            lambda *_: app.goto("mods"),
            tip=step_tip(2),
            style="suggested-action",
        )
        nav.pack_start(nav_pair(self.prev_btn, self.next_btn), False, False, 0)
        body.pack_start(nav, False, False, 0)
        self.pack_start(frame("Mod Packs", body), True, True, 0)

    def _source_label(self):
        return "List Source: %s" % source_name(self.app)

    def _source_clicked(self, *_):
        """One click flips the source (owner 12-11: a plain cycling button,
        not a toggle — a pressed toggle read as stuck), persists it and
        reloads the cards."""
        self.app.settings["use_beta_site"] = not self.app.settings["use_beta_site"]
        self.app.settings.save()
        self.app.apply_site_switch()

    def refresh_source_btn(self):
        self.source_btn.set_label(self._source_label())

    def pack_check_fallback(self):
        """Only used when the window has no HeaderBar to host the button."""
        if self.check_btn.get_parent() is None:
            self.nav_row.pack_start(self.check_btn, False, False, 0)
            self.nav_row.reorder_child(self.check_btn, 2)
            self.check_btn.show()


    # ---------- per-list version indicator ----------


    # ---------- catalog fetch state ----------


