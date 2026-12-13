#!/usr/bin/env bash
set -euo pipefail

# Run only inside a supported Claude Code cloud session; never on the user's Mac.
TOOLKIT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

# AI LAB starts this setup in the background at the start of a cloud chat (scripts/cloud_prep.py).
# A manual run waits for that one instead of running twice at once, and stops if it already succeeded.
CLOUD_PREP="$TOOLKIT_DIR/../scripts/cloud_prep.py"
if [ -z "${AI_LAB_PREP_CHILD:-}" ] && [ -f "$CLOUD_PREP" ]; then
  python3 "$CLOUD_PREP" wait || true
  if [ "$(python3 "$CLOUD_PREP" status --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("status",""))' 2>/dev/null)" = "done" ] \
     && [ -z "${AI_LAB_FORCE_SETUP:-}" ]; then
    printf 'Video Editing Toolkit is already prepared in the background (AI_LAB_FORCE_SETUP=1 to run again).\n'
    exit 0
  fi
fi

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1; then
    if command -v sudo >/dev/null 2>&1; then SUDO=sudo; else SUDO=""; fi
    $SUDO apt-get update
    $SUDO apt-get install -y --no-install-recommends ffmpeg fontconfig fonts-dejavu-core curl ca-certificates python3-venv
  else
    echo "This setup script currently supports Debian/Ubuntu cloud environments (apt-get)." >&2
    exit 1
  fi
fi

python3 -m venv "$TOOLKIT_DIR/.venv"
"$TOOLKIT_DIR/.venv/bin/python" -m pip install --upgrade pip
"$TOOLKIT_DIR/.venv/bin/python" -m pip install -r "$TOOLKIT_DIR/requirements.txt"
"$TOOLKIT_DIR/.venv/bin/python" -m pip install -r "$TOOLKIT_DIR/requirements-transcription.txt"
# Optional: YouTube/TikTok links for `asset-add`. A failure here does not block the rest of the toolkit.
"$TOOLKIT_DIR/.venv/bin/python" -m pip install -r "$TOOLKIT_DIR/requirements-social.txt" \
  || echo "Warning: yt-dlp was not installed; YouTube/TikTok links will not work (files, Drive and direct links still do)." >&2

FONT_DIR="$HOME/.local/share/fonts"
mkdir -p "$FONT_DIR"
curl -fsSL "https://raw.githubusercontent.com/google/fonts/main/ofl/greatvibes/GreatVibes-Regular.ttf" -o "$FONT_DIR/GreatVibes-Regular.ttf"
fc-cache -f "$FONT_DIR" || true

# Person-matte effects (optional): packages only; the model weights are downloaded below, never committed.
"$TOOLKIT_DIR/.venv/bin/python" -m pip install -r "$TOOLKIT_DIR/requirements-matte.txt"

# OFL fonts with Cyrillic for matte effects, pinned by SHA-256 (on mismatch: warning, DejaVu fallback).
install_font() {
  local name="$1" url="$2" expected="$3" tmp
  tmp="$(mktemp)"
  if curl -fsSL "$url" -o "$tmp" && [ "$(sha256sum "$tmp" | cut -d' ' -f1)" = "$expected" ]; then
    mv "$tmp" "$FONT_DIR/$name"
  else
    rm -f "$tmp"
    echo "WARNING: font $name not installed (download failed or SHA-256 changed); matte effects fall back to DejaVu." >&2
  fi
}
GF="https://raw.githubusercontent.com/google/fonts/main/ofl"
install_font "Montserrat[wght].ttf" "$GF/montserrat/Montserrat%5Bwght%5D.ttf" 0f7b311b2f3279e4eef9b2f968bcdbab6e28f4daeb1f049f4f278a902bcd82f7
install_font "PlayfairDisplay[wght].ttf" "$GF/playfairdisplay/PlayfairDisplay%5Bwght%5D.ttf" c40f2293766a503bc70cce9e512ef844a4ccb7cbcde792fe2ea31d191917d8d6
install_font "Caveat[wght].ttf" "$GF/caveat/Caveat%5Bwght%5D.ttf" 0bdb6b660482d31531b3945849fba5916b3ef8695da7024a9e6b9ee3c4157988
install_font "Oswald[wght].ttf" "$GF/oswald/Oswald%5Bwght%5D.ttf" 5b38c246e255a12f5712d640d56bcced0472466fc68983d2d0410ec0457c2817
fc-cache -f "$FONT_DIR" || true
# AI LAB font library for subtitles, covers and carousels (OFL, і ї є ґ checked, SHA-256 pinned).
python3 "$TOOLKIT_DIR/fonts/font_library.py" install --all \
  || echo "WARNING: some library fonts were not installed; the others still work (see the list above)." >&2

# REEL AI STUDIO V2 subtitle fonts (Inter, PT Serif, Great Vibes): the V2 render refuses a style whose font is missing.
bash "$TOOLKIT_DIR/v2/setup_fonts.sh" \
  || echo "WARNING: V2 subtitle fonts not (fully) installed; retry: bash VIDEO-EDITING-TOOLKIT/v2/setup_fonts.sh" >&2

# MODNet weights (Apache-2.0), pinned URL + SHA-256, cached in ~/.cache/ai-lab-video/models.
"$TOOLKIT_DIR/.venv/bin/python" "$TOOLKIT_DIR/scripts/motion_effects.py" matte-setup >/dev/null \
  || echo "WARNING: person-matte model not downloaded; matte effects stay unavailable until 'motion_effects.py matte-setup' succeeds." >&2
# YuNet face detector weights (MIT, ~0.2 MB), pinned URL + SHA-256: keeps checklist/captions off the face.
"$TOOLKIT_DIR/.venv/bin/python" "$TOOLKIT_DIR/scripts/motion_effects.py" face-setup >/dev/null \
  || echo "WARNING: face model not downloaded; the face check is skipped (check previews by eye) until 'motion_effects.py face-setup' succeeds." >&2

# AI LAB sound library for V2: the owner's archive by its Drive link, every file pinned by SHA-256.
"$TOOLKIT_DIR/.venv/bin/python" "$TOOLKIT_DIR/v2/sfx_library.py" setup \
  || echo "WARNING: the sound library is not (fully) installed; videos can be edited without sounds. Retry: python3 VIDEO-EDITING-TOOLKIT/v2/sfx_library.py setup" >&2
# Extra sounds (extra-sfx): earshot (pinned, MIT, no models) and the CC0 uisfx interface sounds; Openverse needs nothing.
EXTRA_SFX="$TOOLKIT_DIR/../.claude/skills/extra-sfx/extra_sfx.py"
if [ -f "$EXTRA_SFX" ]; then
  "$TOOLKIT_DIR/.venv/bin/python" "$EXTRA_SFX" install >/dev/null \
    || echo "WARNING: earshot/uisfx not installed; the AI LAB library and Openverse still work. Retry: python3 .claude/skills/extra-sfx/extra_sfx.py install" >&2
fi

# Animated graphics (M8, Remotion): pinned npm packages; the render uses the browser already on the machine.
if command -v npm >/dev/null 2>&1; then
  (cd "$TOOLKIT_DIR/motion-remotion" && npm ci --no-audit --no-fund >/dev/null 2>&1) \
    || echo "WARNING: Remotion not installed; animated graphics are unavailable. Retry: (cd VIDEO-EDITING-TOOLKIT/motion-remotion && npm ci)" >&2
else
  echo "WARNING: Node.js/npm not found; animated graphics (Remotion) are unavailable." >&2
fi

# Speech model for transcription (large-v3-turbo, ~1.6 GB, MIT): fetched once into the Hugging Face cache.
# A failure only warns: `transcribe` then falls back to the smaller model.
"$TOOLKIT_DIR/.venv/bin/python" -c "from faster_whisper import WhisperModel; WhisperModel('large-v3-turbo', device='cpu', compute_type='int8')" >/dev/null 2>&1 \
  || echo "WARNING: speech model large-v3-turbo not downloaded; transcription falls back to the 'small' model (less accurate)." >&2

ffmpeg -version | head -n 1
ffprobe -version | head -n 1
"$TOOLKIT_DIR/.venv/bin/python" "$TOOLKIT_DIR/scripts/video_toolkit.py" --help >/dev/null
printf '\nVideo Editing Toolkit V1 environment is ready.\n'
printf 'Run commands with: %s/.venv/bin/python %s/scripts/video_toolkit.py\n' "$TOOLKIT_DIR" "$TOOLKIT_DIR"
