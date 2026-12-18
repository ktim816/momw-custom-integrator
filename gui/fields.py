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
# bar     - action bar packed right after this field: "mlox", "seeds",
#           "tools" or None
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
        "tools",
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

TIPS = {
    "cfg": "Live OpenMW configuration. Its data= and content= lines define the base "
    "load order that everything else is merged into.",
    "toml": "Customization file read by momw-configurator. Holds removeData, "
    "removeContent, replace and the generated insert blocks.",
    "tools": "Folder with momw-configurator, umo, openmw-validator and friends. "
    "Executables are taken only from here, never from PATH.",
    "mods": "Parent folder where umo installs mod packs. Each pack is a subfolder "
    "named after the list, e.g. expanded-vanilla.",
    "cache": "Folder where umo keeps downloaded archives. Optional: leave empty "
    "to use umo's own cache. Auto-detect only fills in a cache folder that "
    "already exists - the app never moves one.",
    "mlox": "Rule folder. mlox_*.txt hold plugin rules, applied by the MLOX CLI; "
    "mlox_*.d.txt hold data path rules, applied by the app. [NearEnd] in either "
    "kind nudges entries toward the end of the order, not a hard pin. "
    "mlox_base.txt and mlox_user.txt come from upstream; mlox_my_rules.txt "
    "holds your own rules.",
    "order": "MOMW sorting seeds: plugin-order.yml and data-path-order.yml. They "
    "provide the reference order used to place custom plugins and paths.",
}
