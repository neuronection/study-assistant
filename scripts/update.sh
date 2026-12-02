#!/bin/bash

# Study Assistant — bundle updater (the family installer contract)
#
# Updates an install made by scripts/install.sh from a NEW source-free
# release bundle (extracted over the existing install directory — the bundle
# carries no .env, so the env file and its secrets survive):
#   records and keeps the previous image pin → bumps STUDY_IMAGE to the
#   new release (flags, $STUDY_IMAGE, or the manifest.json shipped next to
#   the new bundle) → pull → up -d → wait for /api/v1/health.
#
# Usage (from the new bundle's root, over the existing install):
#   bash scripts/update.sh                     # pin from manifest.json when present
#   bash scripts/update.sh --image app=ghcr.io/…@sha256:…   # pin-passing form
#   bash scripts/update.sh --image-tag 0.13.2  # pin to a release tag
#   bash scripts/update.sh --no-pull           # reuse local images
#   bash scripts/update.sh --no-wait           # skip the health wait
#   bash scripts/update.sh -h|--help          # this help
#
# No git, no destructive data operations: this script never pulls source,
# never removes volumes and never touches secrets in the env file (the only
# writes are the STUDY_IMAGE pin and a comment recording the previous pin).
# Take a backup first — scripts/backup.sh — pre-1.0 schema migrations have
# no downgrade path.
#
# Rollback: the previous pin is printed and kept as a comment in the env
# file — restore it with:
#   bash scripts/update.sh --image <previous pin>
# and restore data from the pre-upgrade backup when needed.
#
# Exit codes (the installer contract): 0 ok · 1 usage/prerequisite ·
# 2 image verify/pull · 3 compose start or health-wait · 4 port conflict.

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

# ── shared update core (plan 231) ────────────────────────────────────────────
# lib-docker.sh sources lib-family.sh and owns ENV_FILE/COMPOSE_ENV_ARGS; the
# generated scripts/lib-update.sh owns the phase order (flags → config → pin →
# port → verify → pull → backfill → pre-start → start → wait → persist → state
# → summary). Source it after lib-docker and before any lock is taken, then
# supply study's config and hooks below. Never edit the vendored core.
ENV_FILE="${ENV_FILE:-.env}"
ENV_TEMPLATE=""  # resolved by update_config_extra (release example for backfill)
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
IMAGE_ENV="$(json_field installer.json imageEnv)"
[ -n "$IMAGE_ENV" ] || IMAGE_ENV="STUDY_IMAGE"
# shellcheck disable=SC2034
IMAGE_KEYS=""
HEALTH_PATH="$(json_field installer.json healthPath)"
[ -n "$HEALTH_PATH" ] || HEALTH_PATH="/api/v1/health"
# readyPath null = not shipped at this release — print no Ready line, never probe.
READY_PATH="$(json_field installer.json readyPath)"
DOCS_URL="$(json_field installer.json docsUrl)"
[ -n "$DOCS_URL" ] || DOCS_URL="https://neuronection.com/docs/study"
# shellcheck disable=SC2034
SETUP_MODE="$(json_field installer.json setupMode)"
PREVIOUS_TREE="${PREVIOUS_TREE:-}"
# shellcheck disable=SC2034
UPDATE_SCRIPT="scripts/update.sh"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/lib-update.sh"

# ── product hooks (the shared core fails closed when one is missing) ─────────
# update.sh accepts no product-only flags.
update_flag_extra() { return 1; }

# Resolve the live env (root .env, legacy fallback) plus the release
# example used for the post-pull backfill. Require an existing install before
# the core reads its pin.
update_config_extra() {
    resolve_env_file
    [ -f "$ENV_FILE" ] \
        || die "${ENV_FILE} not found — this is not an existing install. Run scripts/install.sh first."
    local ex
    for ex in docker/.env.production.example .env.production.example docker/.env.example; do
        if [ -f "$ex" ]; then
            # shellcheck disable=SC2034  # consumed by update_backfill_env in the core
            ENV_TEMPLATE="$ex"
            break
        fi
    done
    return 0
}

pin_env_var() { printf '%s' "$IMAGE_ENV"; }
# study's refresh_images/up_stack key off $STUDY_IMAGE, so export the intended
# pin here in both the move and the keep branch (IMAGE_ENV is STUDY_IMAGE).
pin_export() { export "$IMAGE_ENV=$IMAGE_PIN"; }

# Pin-last: the core calls this only after the stack is healthy.
persist_pins() {
    if [ -n "${OLD_PIN:-}" ]; then
        printf '# previous %s (kept by scripts/update.sh %s): %s\n' \
            "$IMAGE_ENV" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$OLD_PIN" >> "$ENV_FILE"
    fi
    set_env_value "$IMAGE_ENV" "$NEW_PIN"
}

# The rendered compose model must agree with the pin for both app services.
assert_services() { printf 'app migrate'; }
# refresh_images pulls exactly when a registry pin is in play (STUDY_IMAGE);
# a no-op for local builds.
pull_images() { refresh_images; }

# One-time ADR-0022 DB/role rename (neuro_* → neuronection_*), before the
# stack boots against the new names. No-op on fresh installs and re-runs.
pre_start() { migrate_legacy_db_names; }

# up_stack is study's start helper: `up -d --no-build` under a pin.
start_stack() { up_stack; }

# nginx resolves `app` once at startup. A recreated app gets a new container
# IP and the old nginx keeps the stale one (502 on /health). Recreate nginx
# after the stack is up when the compose model ships one; a model without
# nginx skips this and never fails the update.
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

report_failure() {
    case "${1:-}" in
        start) report_compose_failure ;;
    esac
    echo -e "${YELLOW}Rollback: bash scripts/update.sh --image ${OLD_PIN:-<previous pin>}${NC}" >&2
}

summary_lines() { :; }

# ── update (the shared core owns the phase order) ────────────────────────────
update_parse_flags "$@"
update_preflight
update_load_config
update_resolve_pin
update_apply_pin_plan
update_port_preflight
update_verify_images
update_pull
update_backfill_env
update_pre_start
update_start
update_wait_ready
update_persist_pins
update_write_state
update_summary
