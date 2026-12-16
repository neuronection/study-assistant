#!/usr/bin/env bash
# Sync canonical brand assets (assets/*, vendored exact copies of the approved
# Neuronection brand kit's matte 3D PNG renders and web rasters) to derived
# runtime copies in frontend/public/.
#
# Usage:
#   bash scripts/sync-brand.sh          # copy canonical files + derive PWA icons
#   bash scripts/sync-brand.sh --check  # verify without rewriting
#
# Requires Python 3 with Pillow (the repo .venv or system python3) for the
# deterministic PWA derivation in scripts/gen-brand-pwa.py.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"

CHECK=0
if [[ "${1:-}" == "--check" ]]; then
  CHECK=1
elif [[ $# -gt 0 ]]; then
  echo "usage: $0 [--check]" >&2
  exit 2
fi

COPIES=(
  "icon-512.png"
  "icon-192.png"
  "icon-32.png"
  "icon-16.png"
  "favicon.ico"
  "apple-touch-icon.png"
)

PYTHON="$ROOT/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="python3"
fi

if [[ "$CHECK" == "1" ]]; then
  status=0
  if ! "$PYTHON" "$ROOT/scripts/gen-brand-pwa.py" --check; then
    status=1
  fi
  for name in "${COPIES[@]}"; do
    src="$ROOT/assets/$name"
    dst="$ROOT/frontend/public/$name"
    if [[ ! -f "$src" ]]; then
      echo "sync-brand: missing canonical assets/$name" >&2
      status=1
    elif [[ ! -f "$dst" ]]; then
      echo "sync-brand: missing derived frontend/public/$name" >&2
      status=1
    elif ! cmp -s "$src" "$dst"; then
      echo "sync-brand: out of date frontend/public/$name" >&2
      status=1
    else
      echo "sync-brand: OK frontend/public/$name"
    fi
  done
  exit "$status"
fi

"$PYTHON" "$ROOT/scripts/gen-brand-pwa.py"

for name in "${COPIES[@]}"; do
  cp "$ROOT/assets/$name" "$ROOT/frontend/public/$name"
  echo "sync-brand: assets/$name -> frontend/public/$name"
done
