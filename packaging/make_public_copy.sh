#!/usr/bin/env bash
# Make (or refresh) the public Stellar Theory Studio repo from this workspace.
#
# Copies only what the Studio needs: the files git tracks here, plus the tracked files
# of the five tools that keep their own repos (as they are on disk now). Personal tools,
# your song renders and anything git ignores are left out.
#
# Usage:  packaging/make_public_copy.sh [destination]   (default: ../stellar-theory-studio)
# The destination's own .git is kept, so a refresh shows up there as ordinary changes
# for you to review and commit. Nothing is committed or pushed by this script.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${1:-$ROOT/../stellar-theory-studio}"
mkdir -p "$DEST"
DEST="$(cd "$DEST" && pwd)"
[ "$DEST" != "$ROOT" ] || { echo "Destination must not be this workspace." >&2; exit 1; }

# Parts of this repo the Studio uses.
MAIN_PATHS=(
  .github LICENSE README.md packaging
  stellar_studio stellar_common audio_to_midi rough_mix pack_generator parallax
  clip_generator clip_concatenator midi_transcriber silent_buffer sync_audio_video
  logo/exports "production_dashboard/Production Status - Example.csv"
)

# Tracked here but personal: renders your own music video from your own drive.
EXCLUDE=(parallax/packs/render_delainey.py)

LIST="$(mktemp)"
trap 'rm -f "$LIST"' EXIT
# Filter out any old per-tool .github workflows and .DS_Store files.
git -C "$ROOT" ls-files -- "${MAIN_PATHS[@]}" \
  | grep -Ev '(\.DS_Store$|^[^/]+/\.github/)' >> "$LIST"

for skip in "${EXCLUDE[@]}"; do
  grep -vxF -- "$skip" "$LIST" > "$LIST.tmp" && mv "$LIST.tmp" "$LIST"
done

# Replace everything except the destination's git history.
find "$DEST" -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +
(cd "$ROOT" && tar -cf - -T "$LIST") | (cd "$DEST" && tar -xf -)

# This repo's .gitignore hides the tool folders (they have their own repos); the public one must not.
sed '/^# Tools that keep their own git history$/,/^$/d' "$ROOT/.gitignore" > "$DEST/.gitignore"

[ -d "$DEST/.git" ] || git -C "$DEST" init -q -b main
echo "Public copy ready: $DEST ($(wc -l < "$LIST" | tr -d ' ') files)"
git -C "$DEST" status --short | tail -n 5
