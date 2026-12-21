#!/bin/bash
# build_mac.sh
# ------------
# Builds the Stellar Theory Audio Video Sync Tool as a macOS .app bundle
# and packages it into a distributable .dmg file.
#
# Run from the project root folder:
#   chmod +x build_mac.sh
#   ./build_mac.sh
#
# Requirements:
#   brew install ffmpeg create-dmg
#   pip install pyinstaller librosa scipy soundfile numpy pillow

set -e  # exit on any error

echo "=================================================="
echo "  Stellar Theory Sync Tool — macOS Build"
echo "=================================================="

# ── Preflight checks ──────────────────────────────────────────────────────────

echo ""
echo "[1/6] Checking requirements..."

# Python
python3 --version || { echo "ERROR: python3 not found"; exit 1; }

# PyInstaller
python3 -c "import PyInstaller" 2>/dev/null || {
    echo "ERROR: PyInstaller not found. Run: pip install pyinstaller"
    exit 1
}

# ffmpeg — resolve symlinks with realpath, fall back to `which`
FFMPEG_PATH=""
for candidate in "/opt/homebrew/bin/ffmpeg" "/usr/local/bin/ffmpeg"; do
    if [ -e "$candidate" ]; then
        FFMPEG_PATH=$(realpath "$candidate")
        break
    fi
done

if [ -z "$FFMPEG_PATH" ]; then
    FFMPEG_PATH=$(which ffmpeg 2>/dev/null || echo "")
fi

if [ -z "$FFMPEG_PATH" ] || [ ! -f "$FFMPEG_PATH" ]; then
    echo "ERROR: ffmpeg not found. Run: brew install ffmpeg"
    exit 1
fi
echo "  ffmpeg found at: $FFMPEG_PATH"

# create-dmg (optional — only needed for DMG packaging)
CREATE_DMG=$(which create-dmg 2>/dev/null || echo "")
if [ -z "$CREATE_DMG" ]; then
    echo "  WARNING: create-dmg not found. DMG will not be created."
    echo "           Install with: brew install create-dmg"
fi

# Required Python packages
for pkg in librosa scipy soundfile numpy PIL; do
    python3 -c "import $pkg" 2>/dev/null || {
        echo "ERROR: Python package missing: $pkg"
        echo "Run: pip install librosa scipy soundfile numpy pillow"
        exit 1
    }
done
echo "  All requirements satisfied."

# ── Clean previous builds ─────────────────────────────────────────────────────

echo ""
echo "[2/6] Cleaning previous build artifacts..."
rm -rf build dist
echo "  Done."

# ── Run PyInstaller ───────────────────────────────────────────────────────────

echo ""
echo "[3/6] Running PyInstaller..."
python3 -m PyInstaller stellar_sync.spec
echo "  PyInstaller finished."

APP_PATH="dist/Stellar Theory Sync.app"

if [ ! -d "$APP_PATH" ]; then
    echo "ERROR: App bundle not found at '$APP_PATH'"
    echo "       Check PyInstaller output above for errors."
    exit 1
fi

# ── Verify ffmpeg is bundled ──────────────────────────────────────────────────

echo ""
echo "[4/6] Verifying bundled ffmpeg..."
BUNDLED_FFMPEG="$APP_PATH/Contents/MacOS/ffmpeg"
if [ -f "$BUNDLED_FFMPEG" ]; then
    echo "  ffmpeg bundled successfully."
else
    # Some PyInstaller versions place it differently
    BUNDLED_FFMPEG_ALT=$(find "$APP_PATH" -name "ffmpeg" -type f 2>/dev/null | head -1)
    if [ -n "$BUNDLED_FFMPEG_ALT" ]; then
        echo "  ffmpeg bundled at: $BUNDLED_FFMPEG_ALT"
    else
        echo "  WARNING: ffmpeg not found inside app bundle."
        echo "           The app may not work without a system ffmpeg."
    fi
fi

# ── Code sign (ad-hoc) ────────────────────────────────────────────────────────
# Ad-hoc signing lets the app run on your own machine without Gatekeeper
# blocking it. For full distribution (no "unidentified developer" warning)
# you would need an Apple Developer account and a proper certificate.
# For now, ad-hoc signing is sufficient.

echo ""
echo "[5/6] Ad-hoc code signing..."
codesign --force --deep --sign - "$APP_PATH" && echo "  Signed." || echo "  WARNING: codesign failed — app may show Gatekeeper warning."

# ── Package as DMG ────────────────────────────────────────────────────────────

echo ""
echo "[6/6] Creating DMG..."

DMG_NAME="StellarTheorySync-1.0.0-mac.dmg"

if [ -n "$CREATE_DMG" ]; then
    DMG_STAGE="build/dmg_stage"
    rm -rf "$DMG_STAGE"
    mkdir -p "$DMG_STAGE"
    cp -R "$APP_PATH" "$DMG_STAGE/"

    CREATE_DMG_ARGS=(
        --volname "Stellar Theory Sync"
        --window-pos 200 120
        --window-size 600 400
        --icon-size 100
        --icon "Stellar Theory Sync.app" 175 190
        --hide-extension "Stellar Theory Sync.app"
        --app-drop-link 425 190
    )
    if [ -f "icon.icns" ]; then
        CREATE_DMG_ARGS+=(--volicon "icon.icns")
    fi

    create-dmg "${CREATE_DMG_ARGS[@]}" "$DMG_NAME" "$DMG_STAGE" \
    && echo "  DMG created: $DMG_NAME" \
    || {
        echo "  create-dmg failed. Falling back to hdiutil..."
        hdiutil create \
            -volname "Stellar Theory Sync" \
            -srcfolder "$APP_PATH" \
            -ov -format UDZO \
            "$DMG_NAME" \
        && echo "  DMG created: $DMG_NAME"
    }
    rm -rf "$DMG_STAGE"
else
    echo "  create-dmg not installed — using hdiutil fallback..."
    hdiutil create \
        -volname "Stellar Theory Sync" \
        -srcfolder "dist/Stellar Theory Sync.app" \
        -ov -format UDZO \
        "$DMG_NAME" \
    && echo "  DMG created: $DMG_NAME"
fi

# ── Summary ───────────────────────────────────────────────────────────────────

echo ""
echo "=================================================="
echo "  Build complete!"
echo "=================================================="
echo ""
echo "  App bundle : dist/Stellar Theory Sync.app"
if [ -f "$DMG_NAME" ]; then
echo "  DMG        : $DMG_NAME"
fi
echo ""
echo "  To test the app:"
echo "    open 'dist/Stellar Theory Sync.app'"
echo ""
echo "  If macOS blocks it with 'unidentified developer':"
echo "    Right-click the app → Open → Open anyway"
echo "    (this is expected for ad-hoc signed apps)"
echo ""
