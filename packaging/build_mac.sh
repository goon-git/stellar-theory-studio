#!/usr/bin/env bash
# Build "Stellar Theory Studio.app" and a zip of it, ready to attach to a GitHub release.
# Usage (from anywhere):  packaging/build_mac.sh [version]
# Needs: Python 3.12+ with the packages in packaging/requirements.txt (pip install -r ...).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${1:-${STUDIO_VERSION:-0.0.0-dev}}"
PYTHON="${PYTHON:-python3}"
cd "$ROOT"

"$PYTHON" packaging/make_icons.py
STUDIO_VERSION="$VERSION" "$PYTHON" -m PyInstaller --noconfirm --clean \
  --distpath packaging/dist --workpath packaging/build/pyinstaller \
  packaging/stellar_studio.spec

ZIP="packaging/dist/StellarTheoryStudio-v${VERSION#v}-mac.zip"
rm -f "$ZIP"
# ditto keeps the .app bundle intact (plain zip can break it).
ditto -c -k --keepParent "packaging/dist/Stellar Theory Studio.app" "$ZIP"
echo "Built $ZIP"
