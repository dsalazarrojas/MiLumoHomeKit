#!/bin/bash

# Bulk convert media files to optimized WAV for Raspberry Pi
# Produces files named <stem>.wavOptimizedForPi.wav next to each original.

set -euo pipefail

SR=${1:-8000}          # sample rate default 8000
MEDIA_DIR=${2:-media/mp3s}

print() { echo "[convert] $@"; }

if ! command -v ffmpeg >/dev/null 2>&1; then
    echo "ffmpeg is required but not found. Install with: sudo apt install -y ffmpeg" >&2
    exit 1
fi

if [[ ! -d "$MEDIA_DIR" ]]; then
    echo "Media directory not found: $MEDIA_DIR" >&2
    exit 1
fi

find "$MEDIA_DIR" -type f \( -iname '*.mp3' -o -iname '*.m4a' -o -iname '*.wav' \) -print0 \
  | while IFS= read -r -d '' f; do
    base=$(basename "$f")
    dir=$(dirname "$f")
    stem=${base%.*}
    out="$dir/${stem}.wavOptimizedForPi.wav"
    if [[ -f "$out" ]]; then
        print "Skipping (already exists): $out"
        continue
    fi

    print "Converting $base -> $(basename "$out") (SR=$SR)..."
    if ffmpeg -y -i "$f" -ar "$SR" -ac 1 -acodec pcm_s16le "$out" </dev/null >/dev/null 2>&1; then
        print "Created: $out"
    else
        echo "Conversion failed for: $f" >&2
        [[ -f "$out" ]] && rm -f "$out"
    fi
  done

print "Bulk conversion finished"
