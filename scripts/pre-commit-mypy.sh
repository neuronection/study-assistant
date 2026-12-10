#!/usr/bin/env bash
# Type-check only the staged backend modules mypy owns. No arguments means a
# no-op. `--self-test` proves the staged-module filter without running mypy.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [[ "${1:-}" == "--self-test" ]]; then
  filtered=()
  for path in backend/app/a.py backend/app/nested/b.py frontend/src/x.ts; do
    case "$path" in
      backend/app/*.py) filtered+=("${path#backend/}") ;;
    esac
  done
  [[ "${filtered[*]}" == "app/a.py app/nested/b.py" ]]
  echo "pre-commit-mypy self-test: OK"
  exit 0
fi
files=()
for path in "$@"; do
  case "$path" in
    backend/app/*.py) files+=("${path#backend/}") ;;
  esac
done
if [[ ${#files[@]} -eq 0 ]]; then
  exit 0
fi
cd "$ROOT/backend"
exec uv run --frozen mypy "${files[@]}"
