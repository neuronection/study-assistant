#!/bin/bash

# Study Assistant — bundle installer (the family installer contract)
#
# Runs INSIDE the extracted source-free release bundle (the directory holding
# docker/ and scripts/) and takes a fresh host to a running standalone stack:
#   pre-flight (Docker/Compose v2, no root) → env file (generate the five
#   per-instance secrets, keep an existing one) → pin the image from the
#   release manifest / flags → port pre-flight → pull → up -d → wait for
#   /api/v1/health → summary with URL, first-admin note, backup/update/
#   rollback hints.
#
# Usage (from the extracted bundle root):
#   bash scripts/install.sh                            # install + start (port 8091 — the family default; 8090=health, 8092=career)
#   bash scripts/install.sh --http-port 8091           # publish nginx on 8091
#   bash scripts/install.sh --public-url https://study.example.com    # public URL (SA_PUBLIC_URL) — pins Secure cookies, CORS/OAuth
#   bash scripts/install.sh --bind 127.0.0.1           # publish on loopback only (behind your own reverse proxy)
#   bash scripts/install.sh --image app=ghcr.io/…@sha256:…   # pin-passing form (what the bootstrap forwards)
#   bash scripts/install.sh --image-tag 0.13.1         # pin a published release tag
#   bash scripts/install.sh --env-only                 # write the env file only
#   bash scripts/install.sh --no-pull                  # reuse local images (offline)
#   bash scripts/install.sh --no-wait                  # skip the /api/v1/health wait
#   bash scripts/install.sh --auto-ports               # move busy ports to free ones
#   bash scripts/install.sh --no-ports                 # skip the port pre-flight
#   bash scripts/install.sh --reset --yes              # wipe stack volumes, reinstall
#   bash scripts/install.sh -h|--help                  # this help
#
# Image pin priority (the contract's hand-off order): --image [KEY=]REF >
# --image-tag TAG > $STUDY_IMAGE (environment) > manifest.json next to this
# bundle > the pin already in the env file. KEY=REF names one image slot
# from installer.json's imageKeys (study: app); a bare REF overrides the
# primary image. This is a source-free bundle: without a pin there is
# nothing to build, so the installer refuses. In a full source checkout
# scripts/run-docker.sh is the build path.
#
# Idempotent: a re-run keeps the env file (secrets are never overwritten and
# never printed), refreshes images via study's refresh_images and re-runs
# up_stack (up -d --no-build under a pin). Data volumes are never touched
# except by the explicit --reset.
#
# Root .env is canonical (contract v2). A pre-migration tree keeps its live
# env at docker/.env until the shared install/update preflight migrates it;
# an existing root .env is honored and left untouched.
#
# Exit codes (the installer contract): 0 ok · 1 usage/prerequisite ·
# 2 image pull (download) · 3 compose config/start or health-wait ·
# 4 port conflict.

set -euo pipefail

print_help() {
    sed -n '3,/^[^#]/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'
    exit 0
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# lib-docker.sh is linted as its own shellcheck input; the runtime-computed
# path cannot be followed, so point the directive at /dev/null (SC1091).
# shellcheck source=/dev/null
source "$SCRIPT_DIR/lib-docker.sh"

# ── shared install core (plan 231) ───────────────────────────────────────────
# lib-docker.sh sources lib-family.sh and owns ENV_FILE/COMPOSE_ENV_ARGS; the
# generated scripts/lib-install.sh owns the phase order (flags → preflight →
# config → hints → pin → network → env → persist → env-only → reset → port →
# verify → pull → pre-start → start → wait → state → summary). Source it after
# lib-docker and before any lock is taken (the core takes the lock in its
# preflight), then supply study's config and hooks below. Never edit the
# vendored core.
ENV_FILE="${ENV_FILE:-.env}"
# shellcheck disable=SC2034  # read by install_ensure_env in the sourced core
ENV_TEMPLATE="docker/.env.production.example"
COMPOSE_FILE="${COMPOSE_FILE:-docker/docker-compose.standalone.yml}"
PROJECT_FALLBACK="${PROJECT_FALLBACK:-study-assistant}"
PRODUCT_KEY="$(json_field installer.json product)"
[ -n "$PRODUCT_KEY" ] || PRODUCT_KEY="study"
PRODUCT_TITLE="$(json_field installer.json title)"
[ -n "$PRODUCT_TITLE" ] || PRODUCT_TITLE="Study Assistant"
# Globals below are read by the sourced core, not by this file.
# shellcheck disable=SC2034
INSTALLER_JSON="installer.json"
# shellcheck disable=SC2034
MANIFEST_JSON="manifest.json"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/lib-install.sh"

# ── product hooks (the shared core fails closed when one is missing) ─────────
# install.sh accepts no product-only flags.
install_flag_product() { return 1; }

# Resolve the live env (root .env, legacy fallback) plus the optional
# network-override names the core reads. The defaults preserve the pre-core
# fallbacks for a v1/incomplete installer.json.
config_extra() {
    resolve_env_file
    # shellcheck disable=SC2034  # read by the sourced core's network/summary steps
    HTTP_PORT_ENV="STUDY_HTTP_PORT"
    # shellcheck disable=SC2034
    HTTP_BIND_ENV="STUDY_HTTP_BIND"
    # shellcheck disable=SC2034
    PUBLIC_URL_ENV="SA_PUBLIC_URL"
    [ -n "${HEALTH_PATH:-}" ] || HEALTH_PATH="/api/v1/health"
    [ -n "${IMAGE_ENV:-}" ] || IMAGE_ENV="STUDY_IMAGE"
    [ -n "${DOCS_URL:-}" ] || DOCS_URL="https://neuronection.com/en/docs/study/"
    case "${DEFAULT_PORT:-}" in ''|*[!0-9]*) DEFAULT_PORT=8091 ;; esac
    return 0
}

# Product pre-flight after the Docker/Compose checks: nothing study-specific.
preflight_extra() { :; }

gen_secret() { # [BYTES] → urlsafe random token (32 bytes default)
    local BYTES="${1:-32}"
    if command -v python3 &>/dev/null; then
        python3 -c 'import secrets, sys; print(secrets.token_urlsafe(int(sys.argv[1])))' "$BYTES"
    elif command -v base64 &>/dev/null; then
        # 32 bytes → 44-char urlsafe base64. The session/refresh keys take
        # any strong string; the data key uses gen_fernet_key below.
        head -c "$BYTES" /dev/urandom | base64 | tr '+/' '-_'
    else
        die "Cannot generate secrets: python3 (or coreutils base64) is required."
    fi
}

# A Fernet key (the SA_DATA_KEY shape): 32 random bytes, urlsafe base64 with
# padding — exactly what cryptography.fernet.Fernet.generate_key() produces,
# from the stdlib alone.
gen_fernet_key() {
    python3 -c 'import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())'
}

# Study's five per-instance secrets (the compose :? guards fail closed
# without them): the key family + the two split DB credentials.
generate_secrets() {
    set_env_value SA_SESSION_KEY "$(gen_secret 32)"
    set_env_value SA_REFRESH_KEY "$(gen_secret 32)"
    set_env_value SA_DATA_KEY "$(gen_fernet_key)"
    local OWNER_PW APP_PW
    OWNER_PW="$(gen_secret 24)"
    APP_PW="$(gen_secret 24)"
    # Distinct owner/app passwords (the credential split).
    while [ "$OWNER_PW" = "$APP_PW" ]; do APP_PW="$(gen_secret 24)"; done
    set_env_value SA_DB_OWNER_PASSWORD "$OWNER_PW"
    set_env_value SA_DB_PASSWORD "$APP_PW"
    echo -e "${GREEN}Generated fresh per-instance secrets (values not printed).${NC}"
}

# No product action between runtime persistence and the --env-only exit.
post_env() { :; }

pin_env_var() { printf '%s' "$IMAGE_ENV"; }
# study's refresh_images/up_stack key off $STUDY_IMAGE, so export the intended
# pin here (IMAGE_ENV is STUDY_IMAGE).
pin_export() { export "$IMAGE_ENV=$IMAGE_PIN"; }
# The core writes the pin only when it moved; a no-op re-run never rewrites.
persist_pins() { set_env_value "$IMAGE_ENV" "$IMAGE_PIN"; }

# The rendered compose model must agree with the pin for both app services.
assert_services() { printf 'app migrate'; }
# refresh_images pulls exactly when a registry pin is in play (STUDY_IMAGE);
# a no-op for local builds.
pull_images() { refresh_images; }

# One-time ADR-0022 DB/role rename (neuro_* → neuronection_*), before the
# stack boots against the new names. No-op on fresh installs and re-runs.
pre_start() { migrate_legacy_db_names; }

# up_stack is study's start helper: `up -d --no-build` under a pin (a
# source-free bundle has nothing to build).
start_stack() { up_stack; }

# nginx resolves `app` once at startup. A recreated app gets a new container
# IP and the old nginx keeps the stale one (502 on /health). Recreate nginx
# after the stack is up when the compose model ships one; a model without
# nginx skips this and never fails the install.
post_start() {
    if run_compose config --services 2>/dev/null | grep -qx nginx; then
        if ! run_compose up -d --force-recreate nginx >/dev/null; then
            echo -e "${RED}could not recreate nginx after the app restart.${NC}" >&2
            report_failure start
            exit 3
        fi
    fi
}
wait_backend() { wait_for_backend_healthy; }

# study's inline /ready probe (installer.json ships readyPath=/ready).
wait_ready() {
    local url="http://127.0.0.1:${HTTP_PORT}${READY_PATH}"
    local try=0
    until curl -fsS "$url" >/dev/null 2>&1; do
        try=$((try + 1))
        if [ "$try" -ge 60 ]; then
            echo -e "${RED}${url} did not become ready.${NC}" >&2
            return 1
        fi
        sleep 2
    done
}

# --reset: deliberate, destructive, confirmed. The env file is kept.
reset_stack() {
    local PROJECT DB_VOL DATA_VOL VOL
    PROJECT="$(resolve_compose_project)"
    DB_VOL="${PROJECT}_db_data"
    DATA_VOL="${PROJECT}_data"
    echo -e "${RED}Reset: this permanently deletes the stack's data volumes:${NC}"
    echo "  ${DB_VOL}   (database)"
    echo "  ${DATA_VOL}   (uploads, blobs, cache, import-inbox)"
    echo "  ${ENV_FILE} is kept."
    if [ "$RESET_YES" -ne 1 ]; then
        if ! read -r -p "Type 'yes' to confirm and reset: " REPLY; then
            die "--reset needs --yes when not run interactively."
        fi
        [ "$REPLY" = "yes" ] || die "Aborted — nothing was changed."
    fi
    echo -e "${YELLOW}Stopping the stack...${NC}"
    run_compose down >/dev/null 2>&1 || true
    for VOL in "$DB_VOL" "$DATA_VOL"; do
        if docker volume inspect "$VOL" >/dev/null 2>&1; then
            docker volume rm "$VOL" >/dev/null 2>&1 \
                && echo -e "${GREEN}Removed ${VOL}${NC}" \
                || echo -e "${YELLOW}Could not remove ${VOL} (left in place)${NC}"
        else
            echo -e "${GREEN}${VOL} did not exist — nothing to remove.${NC}"
        fi
    done
    echo -e "${GREEN}Data reset complete — the stack will start from empty storage.${NC}"
}

# Compose diagnostics on a start failure (wait_backend already reports its
# own failure inside lib-docker.sh; the ready probe names its URL).
report_failure() {
    case "${1:-}" in
        start) report_compose_failure ;;
    esac
}

# The study-specific tail of the summary (the core prints the header, URL,
# bind, health, setup and docs lines first). State was already written by
# install_write_state.
summary_lines() {
    echo
    echo -e "${YELLOW}Next steps:${NC}"
    echo "  * Backups: bash scripts/backup.sh (off-host: SA_BACKUP_RCLONE_REMOTE / SA_BACKUP_S3_URI /"
    echo "    SA_BACKUP_AZURE_URL in ${ENV_FILE}; SA_BACKUP_AGE_RECIPIENT encrypts the archive)"
    echo "  * Updates: curl -fsSL https://neuronection.com/install/study.sh | bash -s -- --dir ${INSTALL_DIR}"
    echo "             (asks before upgrading; --upgrade for automation; low-level: scripts/update.sh)"
    echo "  * Rollback: the previous pin is kept by update.sh; data restores via scripts/restore.sh"
}

# ── install (the shared core owns the phase order) ───────────────────────────
install_parse_flags "$@"
install_preflight
install_load_config
install_host_hints
install_resolve_pin
install_resolve_network
install_ensure_env
install_persist_runtime
install_env_only_exit
install_reset
install_port_preflight
install_verify_images
install_pull
install_start
install_wait_ready
install_write_state
install_summary
