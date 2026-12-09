#!/usr/bin/env bash
# Render every shot's PNG sequence (resumable). Usage: tools/render_all.sh [shot ...]
cd "$(dirname "$0")/.."
shots="${@:-1 2 3 4 5 6 7 8 9 10 11 12 13}"
for s in $shots; do
  echo "=== shot $s start $(date +%T)"
  blender -b -P tools/shot_render.py -- "$s" --samples 16 --resume 1 2>&1 | grep --line-buffered -E "^(SHOT|ZOOM|FRAME)"
  echo "=== shot $s done $(date +%T)"
done
echo ALL_DONE
