#!/usr/bin/env bash
# Build a .deb that installs the app as a private application directory.
#
# The repo has two top-level packages, `gui` and `momw_integrator`. Installing a
# package named `gui` into site-packages would collide with anything else using
# that name. Debian's convention for applications is a private tree under
# /usr/lib plus a wrapper in /usr/bin: `gui` stays private and no import needs
# rewriting. The wrapper sets PYTHONPATH to the app dir and runs
# `python3 -m momw_integrator`, so no launcher script or sys.path hack is needed.
set -euo pipefail

VERSION="${1:-0.1.0}"
NAME=momw-custom-integrator
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STAGE="$ROOT/build/deb"
APPDIR="/usr/lib/$NAME"
MAINTAINER="${MAINTAINER:-$(git -C "$ROOT" config user.name) <$(git -C "$ROOT" config user.email)>}"

rm -rf "$STAGE"
mkdir -p "$STAGE/DEBIAN" "$STAGE$APPDIR" "$STAGE/usr/bin" \
         "$STAGE/usr/share/applications" "$STAGE/usr/share/doc/$NAME"

# Code and docs only. Local state, caches, rule dirs and generated output are
# deliberately excluded: they live outside the repository.
for item in gui momw_integrator scripts; do
    cp -a "$ROOT/$item" "$STAGE$APPDIR/"
done
# Ship architecture docs, not the personal workflow cheat-sheet.
mkdir -p "$STAGE/usr/share/doc/$NAME/docs"
for f in "$ROOT"/docs/*; do
    case "$(basename "$f")" in
        AGENT_PLAYBOOK.md) continue ;;
    esac
    cp -a "$f" "$STAGE/usr/share/doc/$NAME/docs/"
done
cp "$ROOT/README.md" "$STAGE/usr/share/doc/$NAME/"

find "$STAGE" -name __pycache__ -type d -prune -exec rm -rf {} +
find "$STAGE" -name '*.pyc' -delete

cat > "$STAGE/usr/bin/momw-gui" <<'WRAPPER'
#!/bin/sh
exec env PYTHONPATH=/usr/lib/momw-custom-integrator /usr/bin/python3 -m momw_integrator "$@"
WRAPPER
chmod 0755 "$STAGE/usr/bin/momw-gui"

cat > "$STAGE/usr/share/applications/momw-gui.desktop" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=MOMW Custom Integrator
Comment=Manage Modding-OpenMW pack customizations
Exec=momw-gui
Terminal=false
Categories=Game;Utility;
StartupNotify=true
DESKTOP

# Debian policy: 0644 files, 0755 executables and directories. The builder's
# umask leaves group-writable bits, which lintian flags.
find "$STAGE" -type d -exec chmod 0755 {} +
find "$STAGE" -type f -exec chmod 0644 {} +
chmod 0755 "$STAGE/usr/bin/momw-gui"

SIZE=$(du -sk "$STAGE/usr" | cut -f1)
cat > "$STAGE/DEBIAN/control" <<CONTROL
Package: $NAME
Version: $VERSION
Section: games
Priority: optional
Architecture: all
Depends: python3 (>= 3.12), python3-gi, python3-gi-cairo, python3-cairo,
 gir1.2-gtk-3.0, gir1.2-pango-1.0, libglib2.0-bin
Maintainer: $MAINTAINER
Installed-Size: $SIZE
Description: GTK3 manager for Modding-OpenMW customizations
 Per-pack openmw.cfg generation, custom mod enable/disable, and adaptation of
 momw-customizations.toml rules when a pack's folder layout changes.
 .
 Requires the external MOMW tools (momw-configurator, umo) from the MOMW Tools
 Pack; their directory is set inside the application.
CONTROL

# Fail the build if the builder's own home path leaked into any shipped file.
# The Maintainer field legitimately carries a name and address; paths do not.
if grep -rlF "$HOME" "$STAGE" >/dev/null 2>&1; then
    echo "ERROR: absolute home paths in staged tree:" >&2
    grep -rlF "$HOME" "$STAGE" >&2
    exit 1
fi

OUT="$ROOT/build/${NAME}_${VERSION}_all.deb"
dpkg-deb --root-owner-group --build "$STAGE" "$OUT"
echo "built: $OUT"
