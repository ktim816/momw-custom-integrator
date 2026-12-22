"""Build the temporary mlox working directory for a Sort run (brief 01).

mlox reads a ``./mlox`` repository relative to its cwd and a ``-f`` input
list. The real rule files are never modified: the repository is built from
COPIES. Shared base/user are copied as-is ([NearEnd] keeps its standard bias
meaning); the pack's individual rule files are concatenated into
mlox_my_rules.txt in REVERSE dialog order, because mlox keeps the FIRST
matching rule (my_rules > user > base) while the dialog's model is "later
files override earlier". Their [NearEnd] blocks are KEPT: plugin [NearEnd]
is the standard MLOX bias everywhere (owner 12-16), the generator no longer
pulls entries to an absolute tail. A lowest-priority [Order] block encoding the
seed order is appended to the base copy so mlox preserves the
plugin-order.yml positions wherever the real rules are silent.

mlox only understands .esp/.esm. Every other extension (.omwaddon -> .esp;
.omwgame -> .esm; .omwscripts excluded) is mapped in the input list AND the
rule copies, then mapped back on output. A mapped file whose stem duplicates
a native .esp/.esm stays out of the mlox input and is placed immediately
after its native counterpart in the final order (owner 12-16). Any other
name collision is an explicit error, never a silent drop.

.omwscripts names are dropped from the rule copies (strip_script_names) because
mlox crashes on them in [Order]; the internal script_sort pass places those
files by the same rules after the mlox sort and the deferred pass (brief 83).

Configurator-generated artifacts (is_pinned_tail, brief 77) are pinned to the
absolute plugin tail: excluded from the mlox input, re-appended after the
sort and the deferred pass, never an insert anchor. Since brief 84 the four
built-in patterns are DEFAULT-ON marks the owner can override: manual marks
(exact names or * ? globs) and lowered exact-name offs ride the same predicate,
precedence off > manual > built-in, so the sort, the insert anchors and the
GUI GENERATED tag all read one membership source.
"""

import fnmatch
import os
import re
import subprocess
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import rule_paths, run_log, sandbox, script_sort

# Extensions mlox understands stay untouched; .omwgame is a master, every
# other unknown extension is treated as a plugin.
_MASTER_EXT = ".omwgame"
# Script extensions are not loadable plugins: excluded from the sort input,
# never mapped to .esp (owner 12-13).
_NON_PLUGIN_EXT = {".omwscripts"}
# Built-in DEFAULT-ON generated marks (brief 77, editable since brief 84).
# The -EV suffix on the lua-settings file is pack-specific, hence the wildcard;
# matching is case-insensitive. This tuple is the ONLY built-in pattern list.
_PINNED_TAIL = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"momw-lua-settings.*\.omwscripts",
    r"delta-merged\.omwaddon",
    r"deleted_groundcover\.omwaddon",
    r"Lumenaire\.omwaddon",
))


def builtin_generated(name):
    """True when a built-in configurator-artifact pattern matches the name."""
    return any(p.fullmatch(name) for p in _PINNED_TAIL)


def _manual_hit(name, marks):
    low = name.lower()
    return any(fnmatch.fnmatchcase(low, m.lower()) for m in marks)


def is_pinned_tail(name, marks=(), off=()):
    """Effective GENERATED membership: off > manual mark > built-in pattern.

    marks are exact names or * ? globs (case-insensitive); off holds lowered
    exact names switched off. With no overrides this is the brief-77 built-in
    predicate, so the sort, the insert anchors and the GUI tag share one source.
    """
    if name.lower() in {o.lower() for o in off}:
        return False
    return _manual_hit(name, marks) or builtin_generated(name)


def generated_source(name, marks=(), off=()):
    """'manual' or 'builtin' for an effective generated name, else None."""
    if not is_pinned_tail(name, marks, off):
        return None
    return "manual" if _manual_hit(name, marks) else "builtin"


def map_plugin_name(name):
    """Map one plugin name to an extension mlox understands.

    Returns None for a non-plugin file (.omwscripts): it is excluded from the
    sort input rather than mapped, so it cannot collide with a same-stem
    .omwaddon (owner 12-13).
    """
    stem, ext = os.path.splitext(name)
    ext_l = ext.lower()
    if ext_l in _NON_PLUGIN_EXT:
        return None
    if ext_l in (".esp", ".esm"):
        return name
    return stem + (".esm" if ext_l == _MASTER_EXT else ".esp")


def build_name_map(plugins):
    """Return (forward, reverse, after) name maps; raise on a true collision.

    forward: original -> mapped. reverse: lowered mapped -> original. after:
    deferred original -> native anchor. Non-plugin files (map_plugin_name None)
    are skipped. A mapped file whose mlox name equals a native .esp/.esm's name
    is deferred (owner 12-16): the mlox input cannot hold the name twice, so
    plugin_sort places it right after its anchor instead. Two natives or two
    mapped files sharing one mlox name (case-insensitive) would lose a plugin
    silently, so that is a hard error.
    """
    forward = {}
    reverse = {}
    after = {}
    for p in plugins:
        m = map_plugin_name(p)
        if m is None:
            continue
        key = m.lower()
        if key in reverse and reverse[key] != p:
            other = reverse[key]
            p_native = os.path.splitext(p)[1].lower() in (".esp", ".esm")
            o_native = os.path.splitext(other)[1].lower() in (".esp", ".esm")
            if o_native and not p_native:
                after[p] = other
                continue
            if p_native and not o_native:
                del forward[other]
                after[other] = p
            else:
                raise ValueError(
                    "mlox name collision: %r and %r both map to %r"
                    % (other, p, m)
                )
        forward[p] = m
        reverse[key] = p
    return forward, reverse, after


def ext_substitutions(forward):
    """The source->target extension pairs actually used by the input names."""
    subs = {}
    for orig, mapped in forward.items():
        oe = os.path.splitext(orig)[1].lower()
        me = os.path.splitext(mapped)[1].lower()
        if oe != me:
            subs[oe] = me
    return subs


def map_rule_text(text, subs):
    """Rewrite extension suffixes in a rule copy (exact names and wildcards).

    ``Foo.omwaddon`` and ``*.omwaddon`` both become ``.esp``; a wildcard may
    then also match real .esp names (accepted brief 01 risk).
    """
    for src, dst in subs.items():
        text = re.sub(re.escape(src) + r"\b", dst, text, flags=re.IGNORECASE)
    return text


def strip_script_names(text):
    """Drop .omwscripts names from a rule copy, in any section (brief 83).

    mlox 1.1.5 crashes on a .omwscripts name in [Order] (empty stdout), and the
    input list never carries one, so the copies must not name them either. A
    rule line is a single name or wildcard; one whose suffix is .omwscripts is
    removed whole (a line left empty is dropped). Section headers and every
    other name stay. The internal script_sort pass places these files instead.
    """
    return "\n".join(
        line for line in text.splitlines()
        if not line.strip().lower().endswith(".omwscripts")
    )


def drop_degenerate_order_blocks(text):
    """Remove [Order] blocks left with fewer than two entries (owner 12-22).

    strip_script_names empties an all-script block or leaves a single entry in
    a script+plugin block. mlox 1.1.5 exits 1 with no load order when the FINAL
    [Order] block of a copy holds exactly one entry, and warns on empty ones;
    a block with <2 entries expresses no ordering, so dropping it loses nothing
    and removes both the crash trigger and the noise. Bias blocks ([NearEnd],
    [NearStart]) with a single entry stay valid and are kept verbatim.
    """
    out, cur = [], []
    is_order, entries = False, 0

    def flush():
        if not (is_order and entries < 2):
            out.extend(cur)

    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and "]" in s:
            flush()
            cur = [line]
            is_order = s[1:].split("]")[0].strip().lower() == "order"
            entries = 0
            continue
        if not cur:
            out.append(line)
            continue
        cur.append(line)
        if s and not s.startswith(";") and not s.startswith("@"):
            entries += 1
    flush()
    return "\n".join(out)


def slot_for(base_yml, y):
    """The skeleton slot a custom with yml index y inserts after.

    Counts base entries whose yml index is strictly below y; a custom sharing
    a base entry's index therefore lands BEFORE that base entry.
    """
    slot = 0
    for pos, by in enumerate(base_yml):
        if by is not None and by < y:
            slot = pos + 1
    return slot


def build_seed_input(base_plugins, custom_plugins, yml_index, marks=(), off=()):
    """Base skeleton with custom plugins placed at their plugin-order.yml slots.

    This is the seed-position logic moved out of sort_plugins: mlox applies the
    real rules on top, so no [Order]/[NearEnd] handling happens here. Customs
    without a yml index go to the end in name order. Effective generated
    artifacts (brief 77, overrides brief 84) ride the absolute end, after that
    queue, in their relative input order -- the failed-sort preview keeps them
    last too.
    """
    base_set = {b.lower() for b in base_plugins}
    skeleton = list(base_plugins)
    customs = [p for p in custom_plugins if p.lower() not in base_set]
    base_yml = [yml_index.get(b.lower()) for b in skeleton]

    after_slots = defaultdict(list)
    end_queue = []
    for p in sorted(customs, key=lambda p: (yml_index.get(p.lower(), 10**9), p)):
        y = yml_index.get(p.lower())
        if y is not None:
            after_slots[slot_for(base_yml, y)].append(p)
        else:
            end_queue.append(p)

    result = list(after_slots.get(0, []))
    for i, b in enumerate(skeleton):
        result.append(b)
        result.extend(after_slots.get(i + 1, []))
    result.extend(end_queue)
    pinned = [p for p in result if is_pinned_tail(p, marks, off)]
    if pinned:
        result = [p for p in result if not is_pinned_tail(p, marks, off)] + pinned
    return result


@dataclass
class MloxRepo:
    tmp: str
    input_path: str
    repo_dir: str
    seed: list = field(default_factory=list)
    forward: dict = field(default_factory=dict)
    reverse: dict = field(default_factory=dict)
    after: dict = field(default_factory=dict)
    pinned: list = field(default_factory=list)

    def cleanup(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)


def build_repository(rule_pack, base_plugins, custom_plugins, yml_index,
                     mlox=None, order=None, marks=(), off=()):
    """Create the temp cwd with the input list and the copied mlox repository.

    Returns an MloxRepo; the caller owns cleanup(). Reads create nothing in the
    user's rule directories.
    """
    directory = Path(mlox) if mlox else rule_paths.mlox_dir()
    base_plugins = [p for p in base_plugins if map_plugin_name(p) is not None]
    custom_plugins = [p for p in custom_plugins if map_plugin_name(p) is not None]
    all_plugins = list(base_plugins) + [
        p for p in custom_plugins if p.lower() not in {b.lower() for b in base_plugins}
    ]
    # Effective generated artifacts (brief 77, overrides brief 84) stay out of
    # the mlox input and the name maps (so a generated .omwaddon never defers
    # behind a same-stem native either); plugin_sort re-appends them at the
    # absolute tail after the sort.
    pinned = [p for p in all_plugins if is_pinned_tail(p, marks, off)]
    forward, reverse, after = build_name_map(
        [p for p in all_plugins if not is_pinned_tail(p, marks, off)])
    subs = ext_substitutions(forward)
    seed = [p for p in build_seed_input(base_plugins, custom_plugins, yml_index,
                                        marks, off)
            if p in forward]
    mapped_seed = [forward[p] for p in seed]

    # Inside Flatpak the sandbox /tmp is private to the host mlox process, so
    # the working directory must live under home (sandbox.host_run_dir).
    work_base = str(sandbox.host_run_dir()) if sandbox.is_flatpak() else None
    tmp = tempfile.mkdtemp(prefix="momw-mlox-", dir=work_base)
    repo = Path(tmp) / "mlox"
    repo.mkdir()

    def read_src(path):
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""

    # Shared base/user copies. mlox always reads user before base, so their
    # dialog order has no effect here; the seed-order pseudo-rules ride in the
    # base copy (read last = lowest priority).
    base_text = drop_degenerate_order_blocks(strip_script_names(
        map_rule_text(read_src(directory / "mlox_base.txt"), subs)))
    pseudo = "[Order]\n" + "\n".join(mapped_seed) + "\n"
    (repo / "mlox_base.txt").write_text(base_text + "\n" + pseudo, encoding="utf-8")
    (repo / "mlox_user.txt").write_text(
        drop_degenerate_order_blocks(strip_script_names(
            map_rule_text(read_src(directory / "mlox_user.txt"), subs))),
        encoding="utf-8",
    )

    # Individual pack files, reversed dialog order -> mlox first-wins preserves
    # the dialog's "later overrides". [NearEnd] stays as the standard bias.
    individual = [
        n for n in rule_paths.ordered_names(directory, rule_pack, order)
        if n not in rule_paths.SHARED_RULE_NAMES
    ]
    chunks = [
        strip_script_names(map_rule_text(read_src(directory / rule_pack / n), subs))
        for n in reversed(individual)
    ]
    (repo / rule_paths.MY_RULES_NAME).write_text(
        drop_degenerate_order_blocks("\n".join(chunks)), encoding="utf-8")

    input_path = Path(tmp) / "list.txt"
    input_path.write_text("\n".join(mapped_seed) + "\n", encoding="utf-8")
    return MloxRepo(tmp, str(input_path), str(repo), seed, forward, reverse,
                    after=after, pinned=pinned)


# mlox marks each proposed line with its original number wrapped in marker
# chars: _001_, *002*, *!003*!, !!004!!, !!!005!!!. Numbering is %03d, so the
# marker grows past three digits at 1000 (_1000_).
_LOAD_LINE = re.compile(r"^([*_!]{1,3})\d{3,}\1\s+(.+?)\s*$")

# mlox error lines start with ERROR plus a delimiter: "ERROR: ..." or the
# logging form "ERROR (logger): ...". A plugin named ERROR.esp must not match.
_ERROR_LINE = re.compile(r"^ERROR[:\s(]")


def parse_output(stdout):
    """The plugin names from the [New Load Order] section, in order."""
    order = []
    inside = False
    for line in stdout.splitlines():
        if "[New Load Order]" in line:
            inside = True
            continue
        if "[END PROPOSED LOAD ORDER]" in line:
            break
        if inside:
            m = _LOAD_LINE.match(line)
            if m:
                order.append(m.group(2))
    return order


def run_mlox(repo, progress=None):
    """Run the detected mlox CLI on the prepared repository; return stdout.

    Always -n (no upstream rule auto-download) and --local (./mlox repository);
    -u is broken in -f mode and never used. The result is read from stdout only.
    A hung binary raises ValueError (the Sort error path), never the raw
    TimeoutExpired: the GUI worker only catches OSError/ValueError.
    """
    from . import mlox_cli

    exe = mlox_cli.detect()
    if not exe:
        raise ValueError("MLOX CLI not found: install it on step 1 (Download MLOX)")
    if progress:
        progress("Preparing MLOX")
    # Lazy onedir extraction (brief 03): a managed install without a tree
    # unpacks once here, off the UI thread; failures fall back to onefile.
    mlox_cli.ensure_extracted(exe)
    extra = mlox_cli.run_env(exe)
    env = dict(os.environ, **extra) if extra else None
    argv = sandbox.host_command(
        [exe, "-n", "--local", "-f", repo.input_path], env=env
    )
    if progress:
        progress("Running MLOX")
    try:
        proc = subprocess.run(
            argv, cwd=repo.tmp, capture_output=True, text=True, timeout=180, env=env
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("MLOX timed out after %s s" % exc.timeout) from exc
    if proc.returncode != 0:
        run_log.warn("MLOX exited with code %d" % proc.returncode)
    # mlox reports rule-graph problems (cycles, missing deps) on stderr as
    # WARNING lines; surface them as non-blocking warnings (owner 12-16).
    for line in (proc.stderr or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("WARNING"):
            # WARNING (logger): <rulefile>:<line>: <message>
            body = line.split("): ", 1)[1] if "): " in line else line
            if "Cycle detected" in body:
                detail = "Cycle detected, edge not added: " + body.split(
                    "not adding: ", 1)[-1]
            else:
                parts = body.split(": ", 2)
                detail = parts[2] if len(parts) == 3 else body
            # mlox logs its internal lower-cased names; restore the casing
            # of the actual input plugins for readability.
            for low, orig in repo.reverse.items():
                if low != orig:
                    detail = detail.replace('"%s"' % low, '"%s"' % orig)
            run_log.warn("MLOX: " + detail)
    return proc.stdout


def mlox_order(repo, progress=None):
    """The full plugin order in original names; raise on any mlox failure.

    No silent fallback to the internal sorter: an ERROR line, an empty order,
    a length mismatch or a name-set mismatch is an explicit Sort failure with
    a reason.
    """
    stdout = run_mlox(repo, progress)
    mapped = parse_output(stdout)
    lines = [line.strip() for line in stdout.splitlines()]
    errors = [line for line in lines if _ERROR_LINE.match(line)]
    if errors:
        raise ValueError("MLOX reported an error: " + errors[0])
    if not mapped:
        raise ValueError("MLOX produced no load order (parse of base rules failed?)")
    if len(mapped) != len(repo.seed):
        raise ValueError(
            "MLOX result length %d != input length %d" % (len(mapped), len(repo.seed))
        )
    # Same length is not enough: a duplicated or renamed line would map back
    # to a wrong name (or a bare mapped .esp) and ride into the TOML silently.
    want = {repo.forward[p].lower() for p in repo.seed}
    got = {n.lower() for n in mapped}
    if got != want:
        raise ValueError(
            "MLOX output names differ from the input (missing: %s)"
            % ", ".join(sorted(want - got)[:3])
        )
    return [repo.reverse.get(n.lower(), n) for n in mapped]


def plugin_sort(rule_pack, base_plugins, custom_plugins, yml_index, mlox=None,
                order=None, progress=None, marks=(), off=()):
    """Sort plugins through the mlox CLI; return the order in original names.

    Builds the temp repository (individual [NearEnd] kept as the standard
    MLOX bias, owner 12-16), runs mlox and maps the result back. Deferred
    duplicates ride right after their native anchor; the internal script pass
    then places the non-generated .omwscripts by the same rules (brief 83), and
    effective generated artifacts are re-appended after them at the absolute
    tail (brief 77, overrides brief 84). The repository is always cleaned up.
    progress(label), when given, names the long external stages (extraction,
    the mlox run itself) for the GUI progress writer.
    """
    repo = build_repository(rule_pack, base_plugins, custom_plugins, yml_index,
                            mlox=mlox, order=order, marks=marks, off=off)
    try:
        sorted_plugins = mlox_order(repo, progress)
    finally:
        repo.cleanup()
    for deferred, anchor in repo.after.items():
        pos = next((i for i, p in enumerate(sorted_plugins)
                    if p.lower() == anchor.lower()), None)
        if pos is None:
            sorted_plugins.append(deferred)
        else:
            sorted_plugins.insert(pos + 1, deferred)
    full_seed = build_seed_input(base_plugins, custom_plugins, yml_index,
                                 marks, off)
    scripts = script_sort.script_names(
        full_seed, lambda p: is_pinned_tail(p, marks, off))
    base_set = {p.lower() for p in base_plugins}
    sorted_plugins = script_sort.place_scripts(
        sorted_plugins, scripts, full_seed, rule_pack, mlox=mlox, order=order,
        base_set=base_set)
    sorted_plugins.extend(repo.pinned)
    return sorted_plugins