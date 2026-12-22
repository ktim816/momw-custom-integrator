#!/usr/bin/env bash
# Build a self-contained x86_64 AppImage (brief 90).
#
# appimage-builder pulls python3 plus the deb Depends set from Ubuntu noble
# into an AppDir and packs it with the AppImageKit runtime. The private app
# tree mirrors the deb layout (usr/lib/momw-custom-integrator); AppRun v2 execs
# the bundled python3 with `-m momw_integrator` and PYTHONPATH/GDK_BACKEND from
# the recipe. noble's glibc 2.39 is the floor for RUNNING the result.
#
# The tool itself is fetched pinned and sha256-verified into build/ (never the
# repo) and extracted once: --appimage-extract needs no FUSE on the build host.
# Wrap the call in heavy-run: the apt bundle and the xz payload are heavy.
set -euo pipefail

VERSION="${1:?usage: build-appimage.sh <version>}"
NAME=momw-custom-integrator
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD="$ROOT/build/appimage"
APPDIR="$BUILD/AppDir"
RECIPE="$ROOT/packaging/AppImageBuilder.yml"

AIB_VERSION=1.1.0
AIB_SHA256=4b4f99cae9291d78ba12dbdabca7c0a67c72aa61eb2e5d424089171a9485e96f
AIB_URL="https://github.com/AppImageCrafters/appimage-builder/releases/download/v${AIB_VERSION}/appimage-builder-${AIB_VERSION}-x86_64.AppImage"
TOOLS="$BUILD/tools"
CARRIER="$TOOLS/appimage-builder-${AIB_VERSION}-x86_64.AppImage"
AIB="$TOOLS/appimage-builder-${AIB_VERSION}"

mkdir -p "$TOOLS"
if [ ! -x "$AIB/AppRun" ]; then
    if [ ! -f "$CARRIER" ]; then
        curl -fsSL --retry 3 -o "$CARRIER" "$AIB_URL"
    fi
    echo "${AIB_SHA256}  ${CARRIER}" | sha256sum -c -
    chmod 0755 "$CARRIER"
    (cd "$TOOLS" && "./$(basename "$CARRIER")" --appimage-extract >/dev/null)
    mv "$TOOLS/squashfs-root" "$AIB"
fi

export MOMW_VERSION="$VERSION"
# The apt venv stores every key as <md5>.asc, and apt only parses armored keys
# under that extension: export the distro keyring armored for the recipe.
KEYRING="$BUILD/tools/ubuntu-archive-keyring.asc"
gpg --no-default-keyring --keyring /usr/share/keyrings/ubuntu-archive-keyring.gpg \
    --export --armor > "$KEYRING"
export MOMW_KEY_URL="file://$KEYRING"
AIB_RUN=("$AIB/AppRun" --recipe "$RECIPE" --appdir "$APPDIR"
         --build-dir "$BUILD/aib" --skip-tests)

# Phase 1: stage and set up the AppDir, stop before the payload is packed so
# the leak gate below runs on the exact tree that will ship.
(cd "$ROOT" && "${AIB_RUN[@]}" --skip-appimage)

# Fail the build if the builder's own home path leaked into any shipped file.
# The recipe's after_runtime folds appimage-builder's build-path mapping back
# to $APPDIR; anything left here is a real leak.
if grep -rlF "$HOME" "$APPDIR" >/dev/null 2>&1; then
    echo "ERROR: absolute home paths in staged AppDir:" >&2
    grep -rlF "$HOME" "$APPDIR" >&2
    exit 1
fi

# Phase 2: pack the gated AppDir. The primer writes the bundle to the cwd.
(cd "$BUILD" && "${AIB_RUN[@]}" --skip-script --skip-build)

OUT="$ROOT/build/${NAME}-${VERSION}-x86_64.AppImage"
mv "$BUILD/${NAME}-${VERSION}-x86_64.AppImage" "$OUT"
rm -f "$BUILD/${NAME}-${VERSION}-x86_64.AppImage.zsync"
echo "built: $OUT"
sha256sum "$OUT"
