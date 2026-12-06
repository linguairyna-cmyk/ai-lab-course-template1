#!/usr/bin/env bash
# Fonts for the REEL AI STUDIO V2 typographic subtitle styles (all open licences: OFL).
# Inter (all weights) from the system package; PT Serif and Great Vibes from Google Fonts;
# then the AI LAB font library (VIDEO-EDITING-TOOLKIT/fonts/font-library.json), pinned by SHA-256.
set -euo pipefail
SUDO=""; [ "$(id -u)" -ne 0 ] && SUDO="sudo"
LISTED="$(fc-list : family fullname)"
if ! grep -q "Inter Display" <<<"$LISTED"; then
  if command -v apt-get >/dev/null; then $SUDO apt-get install -y --no-install-recommends fonts-inter; fi
fi
FONT_DIR="$HOME/.local/share/fonts"; mkdir -p "$FONT_DIR"
for f in PT_Serif-Web-Regular.ttf PT_Serif-Web-Bold.ttf PT_Serif-Web-Italic.ttf PT_Serif-Web-BoldItalic.ttf; do
  [ -s "$FONT_DIR/$f" ] || curl -fsSL "https://raw.githubusercontent.com/google/fonts/main/ofl/ptserif/$f" -o "$FONT_DIR/$f"
done
[ -s "$FONT_DIR/GreatVibes-Regular.ttf" ] || curl -fsSL "https://raw.githubusercontent.com/google/fonts/main/ofl/greatvibes/GreatVibes-Regular.ttf" -o "$FONT_DIR/GreatVibes-Regular.ttf"
fc-cache -f >/dev/null
LISTED="$(fc-list : family fullname)"
for fam in "Inter Light" "Inter SemiBold" "Inter Black" "Inter Display Black" "PT Serif" "Great Vibes"; do
  grep -q "$fam" <<<"$LISTED" && echo "OK   $fam" || { echo "MISS $fam"; exit 1; }
done
python3 "$(dirname "$0")/../fonts/font_library.py" install --all
