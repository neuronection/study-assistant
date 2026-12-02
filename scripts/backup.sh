#!/usr/bin/env bash
# Study Assistant instance backup (Docker deployment): Postgres dump + data
# volume (blobs, cache, thumbnails, import-inbox, in-app backups).
# Usage: scripts/backup.sh [output-dir]
# Reads the resolved env file (.env, or the legacy location on an unmigrated
# tree) or the environment for SA_DB_* settings. Output:
#   <output-dir>/study-assistant-YYYYMMDD-HHMMSS.tar.gz
#     manifest.json   — what this archive contains
#     database.dump   — pg_dump custom format (neuronection_study)
#     data.tar.gz     — the `data` volume (SA_DATA_DIR=/data)
#   <output-dir>/backup_runs.jsonl — one ledger row per run (ADR-0063)
#
# Off-host upload (ADR-0063: a T1 backup must leave the host). Set one or
# more targets in .env or the environment; every configured target
# receives the archive:
#   SA_BACKUP_RCLONE_REMOTE   rclone remote, e.g. "myremote:study-backups"
#   SA_BACKUP_S3_URI          S3 prefix,        e.g. "s3://bucket/study" (aws cli)
#   SA_BACKUP_AZURE_URL       azcopy target,    e.g. "https://acct.blob.core.windows.net/cont/study?<sas>"
# Optional age encryption (the family backup rule: encrypt whenever the
# destination is shared; the age PRIVATE key stays offline, never on this
# host — restore with scripts/restore.sh, which decrypts .age archives):
#   SA_BACKUP_AGE_RECIPIENT   age public key (study's name for it)
#   BACKUP_AGE_RECIPIENT      family alias — either name works
# A run with no target is recorded in the ledger as "local-only" — on a T1
# deployment that is a DR gap, not a success.
set -euo pipefail
umask 077

print_help() {
    sed -n '3,/^[^#]/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'
    exit 0
}
CHECK_ONLY=0
case "${1:-}" in
  -h|--help) print_help ;;
  --check) CHECK_ONLY=1; set -- ;;
esac

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT_DIR="${1:-$ROOT/backups}"

# shellcheck source=/dev/null
source "$ROOT/scripts/lib-docker.sh"

# Load the resolved env file. lib-docker.sh (sourced above) ran
# resolve_env_file, so root .env wins and an unmigrated legacy tree still
# works. Does not override real env vars.
ENV_FILE_USED=""
if [[ -f "$ROOT/$ENV_FILE" ]]; then
  ENV_FILE_USED="$ROOT/$ENV_FILE"
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE_USED"
  set +a
fi

# Destination values may be signed URLs (a bearer credential). Echo and
# ledger only the redacted form; the uploader still receives the raw value.
redact_destination() { printf '%s' "${1%%\?*}"; }

# --check is the bootstrap's pre-upgrade probe: read-only.
if [ "$CHECK_ONLY" -eq 1 ]; then
  command -v docker >/dev/null 2>&1 || { echo "backup check: docker is not installed" >&2; exit 2; }
  docker compose version >/dev/null 2>&1 || { echo "backup check: docker compose is not available" >&2; exit 2; }
  if [ -z "${SA_DB_OWNER_PASSWORD:-${SA_DB_PASSWORD:-}}" ]; then
    echo "backup check: SA_DB_OWNER_PASSWORD is not set (env or .env)" >&2
    exit 2
  fi
  if [ -n "${SA_BACKUP_RCLONE_REMOTE:-}${SA_BACKUP_S3_URI:-}${SA_BACKUP_AZURE_URL:-}" ] \
      && [ -z "${SA_BACKUP_AGE_RECIPIENT:-${BACKUP_AGE_RECIPIENT:-}}" ]; then
    echo "backup check: an off-host destination is set without an age recipient — refusing an unencrypted upload" >&2
    exit 2
  fi
  echo "backup check: ok (docker, DB credentials and encryption posture)"
  exit 0
fi

take_install_lock "$ROOT"

if [ -z "${1:-}" ]; then
  if [ -n "${BACKUP_DIR:-}" ]; then
    OUT_DIR="$BACKUP_DIR"
  elif [ ! -d "$ROOT/backups" ]; then
    OUT_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/neuronection/study/backups"
  fi
fi
mkdir -p "$OUT_DIR"

DB_NAME="${SA_DB_NAME:-neuronection_study}"
DB_OWNER="${SA_DB_OWNER:-neuronection_study_owner}"
DB_PASSWORD="${SA_DB_OWNER_PASSWORD:-${SA_DB_PASSWORD:?Set SA_DB_OWNER_PASSWORD (env or .env)}}"
PROJECT="${SA_COMPOSE_PROJECT:-study-assistant}"
COMPOSE_FILE="${SA_COMPOSE_FILE:-docker/docker-compose.standalone.yml}"
COMPOSE=(docker compose -f "$ROOT/$COMPOSE_FILE")
if [[ "$COMPOSE_FILE" == *standalone* && -f "$ROOT/docker/docker-compose.override.yml" ]]; then
  COMPOSE+=(-f "$ROOT/docker/docker-compose.override.yml")
fi

STAMP="$(date -u +%Y%m%d-%H%M%S)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

echo "==> Dumping database '$DB_NAME' (as $DB_OWNER)"
"${COMPOSE[@]}" exec -T db \
  env PGPASSWORD="$DB_PASSWORD" pg_dump -U "$DB_OWNER" -Fc "$DB_NAME" \
  > "$WORK/database.dump"

echo "==> Archiving data volume (blobs, cache, thumbnails, import-inbox)"
docker run --rm -v "${PROJECT}_data":/data:ro -v "$WORK":/out alpine \
  tar czf /out/data.tar.gz -C /data .

if [[ -f "$ROOT/installer.json" ]]; then
  echo "==> Archiving installer.json"
  cp "$ROOT/installer.json" "$WORK/installer.json"
  chmod 644 "$WORK/installer.json"
fi

echo "==> Archiving the resolved env file (mode 600)"
if [[ -n "${ENV_FILE_USED:-}" ]]; then
  cp "$ENV_FILE_USED" "$WORK/env"
  chmod 600 "$WORK/env"
else
  echo "warning: no env file found — skipping the env snapshot" >&2
fi

CONTENTS='"database.dump (pg_dump custom format)", "data.tar.gz (SA_DATA_DIR volume)"'
[[ -f "$WORK/installer.json" ]] && CONTENTS+=', "installer.json"'
[[ -f "$WORK/env" ]] && CONTENTS+=', "env (.env, mode 600)"'
cat > "$WORK/manifest.json" <<EOF
{
  "created_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "contents": [$CONTENTS],
  "postgres_db": "$DB_NAME",
  "postgres_owner": "$DB_OWNER",
  "app_version": "see /api/v1/health"
}
EOF

ARCHIVE="$OUT_DIR/study-assistant-$STAMP.tar.gz"
ARCHIVE_NAME="$(basename "$ARCHIVE")"
tar czf "$ARCHIVE" -C "$WORK" .
chmod 600 "$ARCHIVE"

# --- optional age encryption (the family backup rule: encrypt when the
# destination is shared; the private key must never travel with the
# archive). SA_BACKUP_AGE_RECIPIENT is study's name, BACKUP_AGE_RECIPIENT
# the family alias — either works. The plaintext archive stays local (it is
# the restore source); only the .age file leaves the host.
UPLOAD_PATH="$ARCHIVE"
UPLOAD_NAME="$ARCHIVE_NAME"
AGE_RECIPIENT="${SA_BACKUP_AGE_RECIPIENT:-${BACKUP_AGE_RECIPIENT:-}}"
if [[ -n "$AGE_RECIPIENT" ]]; then
  echo "==> Encrypting archive (age)"
  command -v age >/dev/null 2>&1 \
    || { echo "age is not installed (an age recipient is set)" >&2; exit 1; }
  UPLOAD_PATH="$ARCHIVE.age"
  UPLOAD_NAME="${ARCHIVE_NAME}.age"
  age -r "$AGE_RECIPIENT" -o "$UPLOAD_PATH" "$ARCHIVE"
fi
SHA="$(sha256sum "$UPLOAD_PATH" | cut -d' ' -f1)"
BYTES="$(stat -c%s "$UPLOAD_PATH")"

if [[ "$UPLOAD_PATH" == "$ARCHIVE" ]] && [[ -n "${SA_BACKUP_RCLONE_REMOTE:-}${SA_BACKUP_S3_URI:-}${SA_BACKUP_AZURE_URL:-}" ]]; then
  echo "refusing to upload an unencrypted archive that contains .env — set SA_BACKUP_AGE_RECIPIENT (keep the private key off-host)." >&2
  exit 1
fi

# --- off-host upload (ADR-0063) -------------------------------------------
# Every configured target gets the archive; a failed upload is loud (the
# script exits non-zero) and the ledger row records the failure.
STATUS="local-only"
declare -a UPLOADED=()
if [[ -n "${SA_BACKUP_RCLONE_REMOTE:-}" ]]; then
  echo "==> Uploading to rclone remote '$(redact_destination "$SA_BACKUP_RCLONE_REMOTE")'"
  rclone copy "$UPLOAD_PATH" "$SA_BACKUP_RCLONE_REMOTE/" \
    && UPLOADED+=("rclone:$(redact_destination "$SA_BACKUP_RCLONE_REMOTE")") \
    || { STATUS="upload-failed"; echo "    rclone upload FAILED (archive kept locally)" >&2; }
fi
if [[ -n "${SA_BACKUP_S3_URI:-}" ]]; then
  echo "==> Uploading to S3 '$(redact_destination "$SA_BACKUP_S3_URI")'"
  aws s3 cp "$UPLOAD_PATH" "$SA_BACKUP_S3_URI/$UPLOAD_NAME" \
    && UPLOADED+=("$(redact_destination "$SA_BACKUP_S3_URI")") \
    || { STATUS="upload-failed"; echo "    aws s3 upload FAILED (archive kept locally)" >&2; }
fi
if [[ -n "${SA_BACKUP_AZURE_URL:-}" ]]; then
  echo "==> Uploading with azcopy to $(redact_destination "$SA_BACKUP_AZURE_URL")"
  azcopy copy "$UPLOAD_PATH" "$SA_BACKUP_AZURE_URL/$UPLOAD_NAME" \
    && UPLOADED+=("azcopy:$(redact_destination "$SA_BACKUP_AZURE_URL")") \
    || { STATUS="upload-failed"; echo "    azcopy upload FAILED (archive kept locally)" >&2; }
fi
if [[ "$STATUS" == "local-only" && "${#UPLOADED[@]}" -gt 0 ]]; then
  STATUS="uploaded"
fi
if [[ "$STATUS" == "local-only" ]]; then
  echo "    (no off-host target configured — this run stays on this host;"
  echo "     set SA_BACKUP_RCLONE_REMOTE / SA_BACKUP_S3_URI / SA_BACKUP_AZURE_URL)"
fi


# Optional local retention: BACKUP_KEEP=N prunes older archives in OUT_DIR
# after a successful run (never remote copies, never the newest N).
if [[ "${BACKUP_KEEP:-}" =~ ^[0-9]+$ ]] && [ "$BACKUP_KEEP" -gt 0 ]; then
  echo "==> Pruning local archives (keep $BACKUP_KEEP)"
  ls -1t "$OUT_DIR"/study-assistant-*.tar.gz* 2>/dev/null | tail -n +$((BACKUP_KEEP + 1)) | while IFS= read -r old; do
    rm -f "$old" && echo "    removed $(basename "$old")"
  done
fi

# --- run ledger (ADR-0063: one row per run) --------------------------------
LEDGER="$OUT_DIR/backup_runs.jsonl"
UPLOADED_JSON="["
first=1
for target in "${UPLOADED[@]:-}"; do
  [[ -n "$target" ]] || continue
  [[ "$first" -eq 1 ]] || UPLOADED_JSON+=","
  UPLOADED_JSON+="\"$target\""
  first=0
done
UPLOADED_JSON+="]"
printf '{"run_at":"%s","archive":"%s","bytes":%s,"sha256":"%s","uploaded_to":%s,"status":"%s"}\n' \
  "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$UPLOAD_NAME" "$BYTES" "$SHA" \
  "$UPLOADED_JSON" "$STATUS" >> "$LEDGER"

echo "==> Done: $UPLOAD_PATH"
echo "    Ledger row appended: $LEDGER"
echo "    Restore with: scripts/restore.sh $UPLOAD_PATH --yes"
echo "    Retention is manual: keep at least the last N archives off-machine."
if [[ "$STATUS" == "upload-failed" ]]; then
  echo "==> One or more off-host uploads FAILED — see above (ADR-0063)." >&2
  exit 1
fi
