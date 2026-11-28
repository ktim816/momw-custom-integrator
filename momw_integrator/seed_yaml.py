"""Minimal parser for MOMW seed YAML files (no PyYAML dependency)."""

import re

from .text import normalize_path_part, unquote


def parse_yml_entries(path):
    """Read for_mod / file_name / extra_dirs / on_lists / needs_cleaning / for_cfg."""
    entries = []
    cur = None
    section = None
    if not path.exists():
        print(f"⚠️ YAML не найден: {path}")
        return entries

    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("- for_mod:"):
                if cur is not None:
                    entries.append(cur)
                cur = {
                    "for_mod": unquote(line.split(":", 1)[1]),
                    "file_name": None,
                    "extra_dirs": [],
                    "on_lists": [],
                    "needs_cleaning": False,
                    "for_cfg": None,
                }
                section = None
                continue
            if cur is None:
                continue
            if line.startswith("- "):
                value = unquote(line[2:])
                if section == "extra_dirs":
                    cur["extra_dirs"].append(value)
                elif section == "on_lists":
                    cur["on_lists"].append(value)
                continue
            m = re.match(r"^([A-Za-z_][\w-]*):(.*)$", line)
            if m:
                key = m.group(1)
                value = m.group(2).strip()
                section = key
                if key == "file_name" and value:
                    cur["file_name"] = unquote(value)
                elif key in ("needs_cleaning", "for_cfg"):
                    cur[key] = value.lower() == "true"
    if cur is not None:
        entries.append(cur)
    return entries


def parse_plugin_order_yml(file_path):
    """Plugin order plus Clean_ aliases for needs_cleaning. Nothing is filtered."""
    all_entries = parse_yml_entries(file_path)
    order_list = []
    cleaned = 0
    for e in all_entries:
        fn = e["file_name"]
        if not fn:
            continue
        order_list.append(fn)
        if e["needs_cleaning"]:
            order_list.append("Clean_" + fn)
            cleaned += 1
    print(
        f"📖 plugin-order.yml: {len(all_entries)} записей -> "
        f"{len(order_list)} имён ({cleaned} Clean_-алиасов)"
    )
    return order_list


def parse_data_rules_yaml(file_path):
    """Data path order as (mod_norm, [extra_norms]).

    on_lists and for_cfg are NOT filtered: yaml_order is only used for sort
    indices, anchors come exclusively from base-data-paths.txt.
    """
    all_entries = parse_yml_entries(file_path)
    yaml_order = []
    for_cfg_false = 0
    for e in all_entries:
        if e["for_cfg"] is False:
            for_cfg_false += 1
        yaml_order.append(
            (
                normalize_path_part(e["for_mod"]),
                [normalize_path_part(x) for x in e["extra_dirs"]],
            )
        )
    print(
        f"📖 data-path-order.yml: {len(all_entries)} записей -> "
        f"{len(yaml_order)} usable (for_cfg:false={for_cfg_false}, учтены)"
    )
    return yaml_order


def plugin_index(order_list):
    return {name.lower(): i for i, name in enumerate(order_list)}
