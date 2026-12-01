#!/bin/bash
# N-1 -> N upgrade smoke for the release workflow.
#
# Installs the previous stable release from its published GitHub assets, then
# runs the new bootstrap with the bundle built by this release and asserts the
# updater actually moved the pin, kept the rollback comment, and is idempotent.
#
# Usage:
#   scripts/upgrade-smoke.sh --previous-tag v0.19.0 --new-bundle /path/bundle.tar.gz [--port 18091] [--dir DIR]
#
# Needs Docker + Compose v2, gh (authenticated via GH_TOKEN in CI), and the new
# bundle's manifest.json + SHA256SUMS beside it. Never touches a real install.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PREV=""; NEW=""; PORT=18091; DIR=""
usage() { sed -n '2,/^[^#]/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
while [ "$#" -gt 0 ]; do
  case "$1" in
    --previous-tag) PREV="${2:?}"; shift 2 ;;
    --new-bundle) NEW="${2:?}"; shift 2 ;;
    --port) PORT="${2:?}"; shift 2 ;;
    --dir) DIR="${2:?}"; shift 2 ;;
    -h|--help) usage 0 ;;
    *) echo "unknown argument: $1" >&2; usage 2 ;;
  esac
done
[ -n "$PREV" ] && [ -n "$NEW" ] || usage 2
[ -f "$NEW" ] || { echo "new bundle not found: $NEW" >&2; exit 2; }
[ -f "$(dirname "$NEW")/manifest.json" ] || { echo "manifest.json must sit beside $NEW" >&2; exit 2; }

# Isolate this smoke from a developer stack using the default project.
export SA_COMPOSE_PROJECT="study-assistant-smoke-$$"

WORK="${DIR:-$(mktemp -d)}"
export NEURONECTION_STATE_DIR="$WORK/state"
INST="$WORK/install"
PREVDIR="$WORK/prev"
mkdir -p "$INST" "$PREVDIR"
cleanup() {
  if [ -f "$INST/docker/docker-compose.standalone.yml" ]; then
    ( cd "$INST" && docker compose -f docker/docker-compose.standalone.yml --env-file docker/.env down -v >/dev/null 2>&1 || true )
  fi
  [ -n "$DIR" ] || rm -rf "$WORK"
}
trap cleanup EXIT

echo "==> Downloading $PREV"
gh release download "$PREV" --pattern 'study-compose-*.tar.gz' --pattern manifest.json --pattern SHA256SUMS --dir "$PREVDIR"
tar -xzf "$PREVDIR"/study-compose-*.tar.gz -C "$INST"
cp "$PREVDIR/manifest.json" "$INST/"

echo "==> Installing $PREV on port $PORT"
INSTALL_ARGS=(--http-port "$PORT")
if grep -q -- '--no-integrations' "$INST/scripts/install.sh"; then
  INSTALL_ARGS+=(--no-integrations)
fi
( cd "$INST" && bash scripts/install.sh "${INSTALL_ARGS[@]}" )

echo "==> Upgrading to the bundle built by this release"
bash "$ROOT/scripts/bootstrap.sh" --upgrade --offline "$NEW" --dir "$INST"

echo "==> Verifying the pin move"
grep -q '^# previous STUDY_IMAGE' "$INST/docker/.env" \
  || { echo "FAIL: no previous-pin comment in docker/.env" >&2; exit 1; }
NEW_PIN="$(grep '^STUDY_IMAGE=' "$INST/docker/.env" | tail -1 | cut -d= -f2-)"
EXPECTED="$(sed -n 's/.*"app"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$(dirname "$NEW")/manifest.json" | head -1)"
[ "$NEW_PIN" = "$EXPECTED" ] \
  || { echo "FAIL: pin is '$NEW_PIN', expected '$EXPECTED'" >&2; exit 1; }
curl -fsS "http://127.0.0.1:$PORT/api/v1/health" >/dev/null

[ -f "$WORK/state/study/install.json" ] \
  && grep -q "\"dir\":\"$INST\"" "$WORK/state/study/install.json" \
  || { echo "FAIL: install state not written for $INST" >&2; exit 1; }

echo "==> The new release's backup runs (lock + archive path)"
( cd "$INST" && BACKUP_ALLOW_UNENCRYPTED=1 bash scripts/backup.sh "$WORK/backup-check" ) >/dev/null \
  || { echo "FAIL: the upgraded tree's backup.sh failed" >&2; exit 1; }
[ -n "$(ls -1 "$WORK"/backup-check/*.tar.gz* 2>/dev/null)" ] \
  || { echo "FAIL: backup.sh produced no archive" >&2; exit 1; }

echo "==> Idempotent second upgrade"
bash "$ROOT/scripts/bootstrap.sh" --upgrade --offline "$NEW" --dir "$INST" --no-backup
curl -fsS "http://127.0.0.1:$PORT/api/v1/health" >/dev/null

echo "upgrade smoke: OK ($PREV -> $(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$(dirname "$NEW")/manifest.json" | head -1))"
