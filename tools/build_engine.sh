#!/usr/bin/env bash
# Baut libenginesim.so aus dem Submodul engine-sim (Motorsound und Fahrphysik).
# Auf dem Pi etwa 30 s, danach nur noch geänderte Dateien.
#
#   tools/build_engine.sh            # Release, -mcpu=native
#   tools/build_engine.sh --clean    # Build-Verzeichnis vorher löschen
#
# Nach einem Update des Submoduls oder einem deploy.sh mit geändertem C++-Code erneut
# ausführen. Die Bibliothek läuft nur auf dem Rechner, auf dem sie gebaut wurde
# (-mcpu=native), deshalb kopiert deploy.sh sie nicht.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$REPO/engine-sim"
BUILD="$SRC/build-headless"

if [[ ! -f "$SRC/headless/CMakeLists.txt" ]]; then
    echo "engine-sim fehlt. Im Git-Klon: git submodule update --init engine-sim" >&2
    exit 1
fi

# Nur die nötigen Unter-Submodule (delta-studio ist groß und wird nicht gebraucht).
# Nach deploy.sh gibt es auf dem Pi kein .git, die Quellen sind dann schon da.
if [[ -e "$SRC/.git" ]]; then
    git -C "$SRC" submodule update --init \
        dependencies/submodules/piranha \
        dependencies/submodules/simple-2d-constraint-solver \
        dependencies/submodules/csv-io
fi

if [[ "${1:-}" == "--clean" ]]; then
    rm -rf "$BUILD"
fi

GEN=()
command -v ninja >/dev/null && GEN=(-G Ninja)
cmake -S "$SRC/headless" -B "$BUILD" -DCMAKE_BUILD_TYPE=Release "${GEN[@]}"
cmake --build "$BUILD" -j"$(nproc)"
echo "Fertig: $BUILD/libenginesim.so"
