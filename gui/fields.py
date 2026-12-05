"""Step 1 field definitions: one table drives creation, loading and saving.

Pure data. The screen builds every PathRow from this table in a single loop, so
adding a location means adding one record here instead of touching four places.
"""

from collections import namedtuple

# attr    - attribute name kept on the screen, so existing code still works
# key     - settings key the value is read from and written to
# caption - label shown above the entry
# example - placeholder, written as a template rather than a real home path
# tip     - key into TIPS
# folder  - True when the entry names a directory, so Browse picks a folder
# default - config attribute used when the setting is empty, or None
# bar     - action bar packed right after this field: "mlox", "seeds" or None
Field = namedtuple("Field", "attr key caption example tip folder default bar")

FIELDS = (
    Field(
        "r_cfg",
        "openmw_cfg",
        "OpenMW Config",
        "~/.config/openmw/openmw.cfg",
        "cfg",
        False,
        None,
        None,
    ),
    Field(
        "r_toml",
        "customizations",
        "Customizations TOML",
        "~/.config/openmw/momw-customizations.toml",
        "toml",
        False,
        None,
        None,
    ),
    Field(
        "r_tools",
        "tools_pack",
        "MOMW Tools Pack",
        "~/Modding/momw-tools-pack-linux",
        "tools",
        True,
        None,
        None,
    ),
    Field(
        "r_mods",
        "mods_dir",
        "Mods Root Folder",
        "~/Modding/mwmods",
        "mods",
        True,
        None,
        None,
    ),
    Field(
        "r_cache",
        "momw_cache_dir",
        "MOMW Cache",
        "~/Modding/mwcache",
        "cache",
        True,
        None,
        None,
    ),
    Field(
        "r_mlox",
        "mlox_dir",
        "MLOX Rules Folder",
        "~/Modding/mlox",
        "mlox",
        True,
        "MLOX_DIR",
        "mlox",
    ),
    Field(
        "r_order",
        "order_dir",
        "MOMW Order Seeds",
        "~/Modding/order",
        "order",
        True,
        "ORDER_DIR",
        "seeds",
    ),
)

# Layout: equal-width pairs first; the remaining fields stay full width in
# FIELDS order. Keys name settings entries, so the table stays the one source.
FIELD_PAIRS = (
    ("openmw_cfg", "customizations"),
    ("mods_dir", "momw_cache_dir"),
)

TIPS = {
    "cfg": "Live OpenMW configuration. Its data= and content= lines define the base "
    "load order that everything else is merged into.",
    "toml": "Customization file read by momw-configurator. Holds removeData, "
    "removeContent, replace and the generated insert blocks.",
    "tools": "Folder with momw-configurator, umo, openmw-validator and friends. "
    "Executables are taken only from here, never from PATH.",
    "mods": "Parent folder where umo installs mod packs. Each pack is a subfolder "
    "named after the list, e.g. expanded-vanilla.",
    "cache": "Folder where umo keeps downloaded archives. Optional: empty leaves "
    "umo's own configured cache in place. Auto-detect only fills in a cache "
    "folder that already exists - the app never moves an existing cache.",
    "mlox": "Rule folder. mlox_*.txt are plugin rules, mlox_*.d.txt are data path "
    "rules. [NearEnd] works in every mlox_*.d.txt and means the absolute end "
    "of the data path order, just like [NearEnd] in mlox_my_rules.txt does "
    "for plugins. mlox_base.txt and mlox_user.txt come from upstream; "
    "mlox_my_rules.txt holds your manual rules.",
    "order": "MOMW sorting seeds: plugin-order.yml and data-path-order.yml. They "
    "provide the reference order used to place custom plugins and paths.",
}
