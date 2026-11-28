"""Feed the real RuleAdaptDialog with synthetic problem sets.

The dialog is instantiated exactly as the application does it, so the layout,
grouping and truncation under test are the production ones. Only the records are
synthetic, built from folder and plugin names taken from this install.

Run from the project root:
    python3 dialog_harness.py --preset typical
    python3 dialog_harness.py --preset overflow --max-chars 44
    python3 dialog_harness.py --needs-prefix 6 --case 3 --content-missing 4
    python3 dialog_harness.py --preset heavy --legacy-cut
    python3 dialog_harness.py --sweep
    python3 dialog_harness.py --preset typical --dump
"""

import argparse
import json
import random
import sys
from pathlib import Path

import gi

# Every namespace must be pinned before the import: leaving Gdk unpinned lets PyGI
# load 4.0, and Gtk 3.0 then fails with "Requiring namespace 'Gdk' version '3.0'".
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, Gtk, Pango
from _paths import mods_dir, require_mods


def _find_root(start):
    """Directory holding gui/screens/rule_migration.py.

    The harness may sit in the project root or under scripts/, so the package is
    searched upward rather than assumed at a fixed depth.
    """
    for candidate in [start] + list(start.parents):
        if (candidate / "gui" / "screens" / "rule_migration.py").is_file():
            return candidate
    return start


ROOT_DIR = _find_root(Path(__file__).resolve().parent)
sys.path.insert(0, str(ROOT_DIR))

MODS = mods_dir() or "/path/to/mwmods"

# Category / folder pairs as they appear in the Expanded Vanilla tree.
FOLDERS = [
    ("PatchesFixesandConsistency", "ExpansionDelay"),
    ("Travel", "SignpostFastTravel"),
    ("Groundcover", "RemirosGroundcover"),
    ("Groundcover", "LushSynthesis"),
    ("NewItems", "MageRobes"),
    ("CavesandDungeons", "DungeonDetails"),
    ("NPCs", "RepopulatedMorrowind"),
    ("TexturePacks", "MorrowindEnhancedTextures"),
    ("Architecture", "NecromArkitektoraofMorrowind"),
    ("Environment", "ILavaGoodMeshReplacer"),
    ("UserInterface", "GonzosSplashScreens"),
    ("Creatures", "RepopulatedCreatures"),
    ("Lighting", "GlowintheDahrk"),
    ("SkiesandWeather", "NewStarfields"),
    ("Quests", "CalderaPrioryandtheDepthsofBloodandBone"),
    ("FurnitureandClutter", "ImprovedBetterSkulls"),
    ("MeshReplacers", "ProperlySmoothedMeshes"),
    ("GuildsFactions", "AstrologiansGuild"),
    ("PlayerHomes", "FabulousHlaaloManor"),
    ("Combat", "FairCareOpenMW"),
    ("ModPatches", "NGardeAlternateSounds"),
    ("Trees", "SMBitterCoastTreeReplacer"),
]

# Deep rules: these are what pushes the preview line past the label width.
DEEP_RULES = [
    "ModPatches/MonosMinorModdities/UpscaledJournalandBookmarkBGReplacement/01 2x Resolution Textures",
    "CavesandDungeons/OfEggsandDwarvesGnisisEggmineandBethamezOverhaul/01 BCOM Patch",
    "TexturePacks/SophiesSkoomaSweetshoppe/07 Telvanni Cephalopod Armor TD Cuirass Upscale and Color Match",
    "CitiesTowns/OAABGrazelands/04 Remiros Groundcover GL Patch for Trackless Grazelands",
    "NPCs/SMTelvanniCeremonialRobe/Telvanni_Robe/Icons HD 512 for OpenMW",
    "Landmasses/SolstheimTomboftheSnowPrince/012 Remiros' Groundcover for TOTSP",
    "CutContent/CuttingRoomFloor/Cutting Room Floor - High Resolution Textures/Data Files",
    "ModPatches/MOMWPatches/66 RepopulatedMorrowindxTheWolverineHall patch",
    "Groundcover/FantasiaGrassModLushSynthesisTRUpdate/Lush Synthesis - TR/Data files",
    "ModPatches/VariousModsandPatches/OAAB_Foyada_Mamaea_Lava_Patch/00 I Lava Good",
]

# Plugin names from mlox_my_rules.txt plus the tail entries under discussion.
PLUGINS = [
    "AFFresh.esm",
    "Sound_Data.esm",
    "Cat-Catchers.ESM",
    "VampireHunters.esm",
    "BO_DagothUr_Core.esm",
    "ZModUtils.omwscripts",
    "MaxYariScriptServices.omwscripts",
    "SneakIsGoodNow.omwscripts",
    "smooth_sneak.omwaddon",
    "RP_bandits.ESP",
    "BanditsSpawnPositionFix.esp",
    "Greater Mournhold Bazaar.esp",
    "Sorry We're Closed.ESP",
    "Sorry We're Closed - Tamriel_Data add-on.ESP",
    "Gil_GuarTravelService.esp",
    "EastsideTravel.ESP",
    "MRF-spells.omwaddon",
    "Clean_Vennin's Punabi.ESP",
    "Clean_Mines and Caverns.esp",
    "MoragTongAttacks_TR.ESP",
    "HBFS.omwscripts",
    "HBFS-GMST.omwaddon",
    "wandering_umbra.ESP",
    "Ultimate Umbra.ESP",
    "Clear Your Name.esp",
    "PayAllBountiesMW Clear Your Name.omwaddon",
    "animated-levitation.omwscripts",
    "EnhancedInvisibility.omwscripts",
    "TR_Dra-Vashai-V3.esp",
    "Ebonheart Staffing Agency.ESP",
    "Praying Animated.omwscripts",
    "DynamicCamera.omwscripts",
    "Interactions Animated.omwscripts",
    "Impact Effects.omwscripts",
    "BruteForce.omwscripts",
    "CombatJuice.omwscripts",
    "Unholy Trinity Complete.esp",
    "Holidays Across Tamriel - Mainland.esp",
    "Local Lore - Silt Striders and Caravaners.ESP",
    "Twilots Forge Goldbrand Fix.omwaddon",
    "Morrowind Extended Cut.esp",
    "Fate of Morrowind.esp",
    "Talos Cult Conspiracy.esp",
    "momw-lua-settings-EV.omwscripts",
    "delta-merged.omwaddon",
    "Lumenaire.omwaddon",
    "signpost-fast-travel.omwaddon",
    "signpost-fast-travel.omwscripts",
    "Expansion Delay.ESP",
    "Patch for Purists.esm",
    "artifacts.esp",
    "Hircine's Artifacts.ESP",
    "Uncharted Artifacts.esp",
    "oaab_saplings.esm",
]

# field -> status keys, matching the tables in gui/screens/rule_migration.py
FIELDS = {
    "removeData": ("needs_prefix", "ambiguous", "missing"),
    "removeContent": ("case", "missing"),
    "data": ("moved", "missing", "empty"),
}

# CLI flag -> (field, status). removeContent/data share status names with
# removeData, so each gets its own flag to keep the counts independent.
COUNT_MAP = {
    "needs_prefix": ("removeData", "needs_prefix"),
    "ambiguous": ("removeData", "ambiguous"),
    "data_missing": ("removeData", "missing"),
    "case": ("removeContent", "case"),
    "content_missing": ("removeContent", "missing"),
    "moved": ("data", "moved"),
    "path_missing": ("data", "missing"),
    "empty": ("data", "empty"),
}

PRESETS = {
    "report": {"data_missing": 1},
    "light": {"needs_prefix": 2, "data_missing": 1, "case": 1},
    "typical": {
        "needs_prefix": 4,
        "ambiguous": 2,
        "data_missing": 3,
        "case": 2,
        "content_missing": 3,
        "moved": 1,
        "path_missing": 1,
    },
    "heavy": {
        "needs_prefix": 12,
        "ambiguous": 5,
        "data_missing": 9,
        "case": 6,
        "content_missing": 8,
        "moved": 3,
        "path_missing": 4,
        "empty": 2,
    },
    "overflow": {
        "needs_prefix": 34,
        "ambiguous": 14,
        "data_missing": 28,
        "case": 17,
        "content_missing": 22,
        "moved": 9,
        "path_missing": 12,
        "empty": 6,
    },
    "grouping": {
        "needs_prefix": 1,
        "ambiguous": 1,
        "data_missing": 1,
        "case": 1,
        "content_missing": 1,
        "moved": 1,
        "path_missing": 1,
        "empty": 1,
    },
    "content_only": {"case": 5, "content_missing": 7},
    "data_only": {"needs_prefix": 5, "ambiguous": 3, "data_missing": 6},
    "longpaths": {"data_missing": 6, "path_missing": 4},
    "empty": {},
}


def build_records(counts, seed=7, long_only=False):
    """Synthetic records in the shape analyze() returns."""
    rng = random.Random(seed)
    out = []

    def emit(field, status, rule, proposal, candidates=()):
        out.append(
            {
                "field": field,
                "rule": rule,
                "status": status,
                "proposal": proposal,
                "candidates": list(candidates),
                "counts": {},
                "matches": [],
            }
        )

    def deep_rule():
        if long_only:
            return rng.choice(DEEP_RULES)
        if rng.random() < 0.45:
            return rng.choice(DEEP_RULES)
        cat, name = rng.choice(FOLDERS)
        return cat + "/" + name

    for _ in range(counts.get("needs_prefix", 0)):
        cat, name = rng.choice(FOLDERS)
        emit("removeData", "needs_prefix", name, cat + "/" + name, [cat + "/" + name])

    for _ in range(counts.get("ambiguous", 0)):
        cat, name = rng.choice(FOLDERS)
        shallow = cat + "/" + name
        emit(
            "removeData",
            "ambiguous",
            name,
            shallow,
            [shallow, shallow + "/00 Core", shallow + "/01 HD Textures"],
        )

    for _ in range(counts.get("data_missing", 0)):
        emit("removeData", "missing", deep_rule(), "")

    for _ in range(counts.get("case", 0)):
        exact = rng.choice(PLUGINS)
        wrong = exact.lower()
        if wrong == exact:
            head, dot, ext = exact.rpartition(".")
            wrong = head + dot + ext.upper() if dot else exact.upper()
        emit("removeContent", "case", wrong, exact, [exact])

    for _ in range(counts.get("content_missing", 0)):
        emit("removeContent", "missing", rng.choice(PLUGINS), "")

    for _ in range(counts.get("moved", 0)):
        cat, name = rng.choice(FOLDERS)
        old = "%s/expanded-vanilla/%s/%s" % (MODS, cat, name)
        new = "%s/expanded-vanilla/%s/%sReborn" % (MODS, cat, name)
        emit("data", "moved", old, new, [new])

    for _ in range(counts.get("path_missing", 0)):
        emit("data", "missing", "%s/expanded-vanilla/%s" % (MODS, deep_rule()), "")

    for _ in range(counts.get("empty", 0)):
        name = rng.choice(FOLDERS)[1]
        emit("data", "empty", "%s/custom/umo/%s/vfs" % (MODS, name), "")

    return out


def legacy_short(value, limit=42):
    """The old character-slicing truncation, kept for side-by-side comparison."""
    text = str(value)
    if len(text) <= limit:
        return text
    parts = [p for p in text.replace("\\", "/").split("/") if p]
    tail = "/".join(parts[-2:]) if len(parts) >= 2 else text
    if len(tail) > limit:
        tail = tail[-(limit - 3) :]
    return "..." + tail


def tune_labels(widget, max_chars, wrap_mode):
    """Override label width and wrap mode without editing the dialog source."""
    modes = {
        "word_char": Pango.WrapMode.WORD_CHAR,
        "char": Pango.WrapMode.CHAR,
        "word": Pango.WrapMode.WORD,
    }
    mode = modes.get(wrap_mode)
    if isinstance(widget, Gtk.Label):
        if max_chars:
            widget.set_max_width_chars(max_chars)
        if mode is not None and widget.get_line_wrap():
            widget.set_line_wrap_mode(mode)
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            tune_labels(child, max_chars, wrap_mode)


def settle():
    """Let GTK allocate once so the measured size is the real one."""
    for _ in range(6):
        while Gtk.events_pending():
            Gtk.main_iteration()


def screen_height():
    try:
        display = Gdk.Display.get_default()
        if display is None:
            return 0
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        if monitor is None:
            return 0
        return monitor.get_geometry().height
    except Exception:
        return 0


class Host:
    """RuleAdaptDialog only reads app.win for transient_for."""

    def __init__(self):
        self.win = Gtk.Window(title="RuleAdaptDialog harness")
        self.win.set_default_size(320, 110)
        self.win.connect("destroy", Gtk.main_quit)
        self.win.show_all()


def open_dialog(module, records, args, host):
    if args.preview_limit is not None:
        module.PREVIEW_LIMIT = args.preview_limit
    if args.legacy_cut:
        module._short = legacy_short

    dialog = module.RuleAdaptDialog(host, records)
    if args.width:
        dialog.set_default_size(args.width, -1)
    tune_labels(dialog, args.max_chars, args.wrap_mode)
    settle()

    width, height = dialog.get_size()
    limit = screen_height()
    verdict = "n/a"
    if limit:
        usable = limit - 60
        verdict = (
            "fits" if height <= usable else "OVERFLOWS by %d px" % (height - usable)
        )
    print(
        "records=%-4d size=%dx%-4d screen=%s  %s"
        % (len(records), width, height, limit or "?", verdict)
    )

    response = dialog.run()
    print("  response:", response)
    dialog.destroy()
    settle()


def main():
    parser = argparse.ArgumentParser(
        description="Open the real RuleAdaptDialog with synthetic records."
    )
    parser.add_argument(
        "--preset",
        choices=sorted(PRESETS),
        default="report",
        help="ready-made record set (default: report)",
    )
    parser.add_argument(
        "--list-presets", action="store_true", help="print presets and exit"
    )
    parser.add_argument("--seed", type=int, default=7, help="RNG seed (default: 7)")
    parser.add_argument(
        "--long-paths",
        action="store_true",
        help="use only deep rules, to stress truncation",
    )
    parser.add_argument(
        "--only",
        choices=sorted(FIELDS),
        help="keep a single heading, to inspect grouping",
    )
    parser.add_argument(
        "--dump",
        action="store_true",
        help="print the records as JSON instead of opening GTK",
    )
    parser.add_argument(
        "--sweep",
        action="store_true",
        help="open every preset in turn, reporting each size",
    )
    parser.add_argument(
        "--preview-limit",
        type=int,
        metavar="N",
        help="override PREVIEW_LIMIT (names shown per status)",
    )
    parser.add_argument(
        "--max-chars",
        type=int,
        metavar="N",
        help="override max_width_chars on every label",
    )
    parser.add_argument(
        "--wrap-mode",
        choices=("word_char", "char", "word"),
        default="word_char",
        help="label wrap mode",
    )
    parser.add_argument(
        "--width",
        type=int,
        metavar="PX",
        help="dialog width; the content box has a 508 px floor",
    )
    parser.add_argument(
        "--legacy-cut",
        action="store_true",
        help="restore the old character-slicing truncation",
    )
    parser.add_argument("--css", metavar="PATH", help="load an extra stylesheet")

    for flag in COUNT_MAP:
        parser.add_argument(
            "--" + flag.replace("_", "-"),
            type=int,
            metavar="N",
            help="count for %s / %s" % COUNT_MAP[flag],
        )

    args = parser.parse_args()

    if args.list_presets:
        for name in sorted(PRESETS):
            counts = PRESETS[name]
            total = sum(counts.values())
            print("%-13s %3d  %s" % (name, total, counts or "{}"))
        return 0

    counts = dict(PRESETS[args.preset])
    explicit = False
    for flag, value in vars(args).items():
        if flag in COUNT_MAP and value is not None:
            counts[flag] = max(0, value)
            explicit = True
    if explicit and args.preset == "report":
        counts = {k: v for k, v in counts.items() if k != "data_missing"} or {}
        for flag, value in vars(args).items():
            if flag in COUNT_MAP and value is not None:
                counts[flag] = max(0, value)

    records = build_records(counts, args.seed, args.long_paths)
    if args.only:
        records = [r for r in records if r["field"] == args.only]

    if args.dump:
        print(json.dumps(records, indent=2, ensure_ascii=False))
        return 0

    try:
        from gui.screens import rule_migration as module
    except ImportError as exc:
        print("Cannot import the dialog: %s" % exc, file=sys.stderr)
        print("Run this script from the project root: %s" % ROOT_DIR, file=sys.stderr)
        return 1

    settings = Gtk.Settings.get_default()
    if settings is not None:
        settings.set_property("gtk-application-prefer-dark-theme", True)
    if args.css:
        path = Path(args.css)
        if path.is_file():
            provider = Gtk.CssProvider()
            provider.load_from_path(str(path))
            screen = Gdk.Screen.get_default()
            assert screen is not None
            Gtk.StyleContext.add_provider_for_screen(
                screen,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )
        else:
            print("Stylesheet not found: %s" % path, file=sys.stderr)

    host = Host()
    if args.sweep:
        for name in ("report", "light", "typical", "grouping", "heavy", "overflow"):
            subset = build_records(PRESETS[name], args.seed, args.long_paths)
            if args.only:
                subset = [r for r in subset if r["field"] == args.only]
            print("[%s]" % name)
            open_dialog(module, subset, args, host)
    else:
        open_dialog(module, records, args, host)
    host.win.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())
