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

VERSION="${1:?usage: build-deb.sh <version>}"
NAME=momw-custom-integrator
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STAGE="$ROOT/build/deb"
APPDIR="/usr/lib/$NAME"
# Maintainer is a property of the package, not of the builder: a static value
# keeps the build reproducible from a git archive (no .git, no identity).
# Forks override it via the environment.
MAINTAINER="${MAINTAINER:-ktim816 <ktim8168@mail.ru>}"

rm -rf "$STAGE"
mkdir -p "$STAGE/DEBIAN" "$STAGE$APPDIR" "$STAGE/usr/bin" \
         "$STAGE/usr/share/applications" "$STAGE/usr/share/doc/$NAME"

# Code only. Local state, caches, rule dirs and generated output are
# deliberately excluded: they live outside the repository.
for item in gui momw_integrator; do
    cp -a "$ROOT/$item" "$STAGE$APPDIR/"
done

find "$STAGE" -name __pycache__ -type d -prune -exec rm -rf {} +
find "$STAGE" -name '*.pyc' -delete
# Ship bytecode (brief 75): /usr/lib is not user-writable, so without .pyc
# Python recompiles every source on every launch (~170 ms measured).
# -s records the FINAL install paths, not the builder's stage path (the
# home-path leak gate below would fail otherwise). unchecked-hash skips
# source validation, same rationale as the Flatpak manifest.
python3 -m compileall -q --invalidation-mode unchecked-hash \
    -s "$STAGE" -p / "$STAGE$APPDIR"

# Debian policy wants a copyright file; LICENSE is the single source.
cp "$ROOT/LICENSE" "$STAGE/usr/share/doc/$NAME/copyright"

# Application icon: the hicolor PNG renders plus the scalable SVG source, so
# the menu entry and the window chrome resolve it under any icon theme.
mkdir -p "$STAGE/usr/share/icons/hicolor/scalable/apps"
cp -a "$ROOT/packaging/icons/hicolor/." "$STAGE/usr/share/icons/hicolor/"
cp "$ROOT/packaging/icons/momw-custom-integrator.svg" \
   "$STAGE/usr/share/icons/hicolor/scalable/apps/momw-custom-integrator.svg"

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
Icon=momw-custom-integrator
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
 gir1.2-gtk-3.0, gir1.2-pango-1.0, gir1.2-gtksource-3.0, gir1.2-vte-2.91,
 gir1.2-notify-0.7, libglib2.0-bin
Maintainer: $MAINTAINER
Installed-Size: $SIZE
Description: Customize Modding-OpenMW mod lists without editing files by hand
 Builds openmw.cfg for each installed pack, toggles custom mods and plugins,
 sorts plugins and data paths with MLOX, and adapts customization rules when
 mod folders move or get renamed. Each pack keeps its own state.
 .
 The MOMW tools (configurator, umo, MLOX) are downloaded inside the app and
 run as host processes; nothing is bundled.
 .
 Custom configurations are an experimental MOMW feature and are not supported
 by the Modding-OpenMW team; this is an independent front-end.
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
