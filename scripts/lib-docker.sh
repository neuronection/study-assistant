#!/bin/bash

# Study Assistant — shared helpers for the Docker ops scripts.
#
# Sourced by scripts/run-docker.sh, scripts/update-docker.sh and the
# bundle installer/updater (scripts/install.sh, scripts/update.sh); not
# meant to be run directly. Family-adapted from Health Assistant's
# lib-docker.sh.

# Colors for output
# shellcheck disable=SC2034  # YELLOW is used by the sourcing scripts
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

COMPOSE_FILE="docker/docker-compose.standalone.yml"
COMPOSE_OVERRIDE_FILE="docker/docker-compose.override.yml"
[ -f "$COMPOSE_OVERRIDE_FILE" ] || COMPOSE_OVERRIDE_FILE="docker/docker-compose.override.yaml"
COMPOSE_ENV_ARGS=(--env-file docker/.env -f "${COMPOSE_FILE}")
if [ -f "$COMPOSE_OVERRIDE_FILE" ]; then COMPOSE_ENV_ARGS+=(-f "$COMPOSE_OVERRIDE_FILE"); fi
HEALTH_URL="http://127.0.0.1:${HTTP_PORT:-80}/api/v1/health"
APP_URL="http://127.0.0.1:${HTTP_PORT:-80}/"


check_cwd() {
    if [ ! -d "backend" ] || [ ! -d "frontend" ]; then
        die "Please run this script from the Study Assistant root directory"
    fi
}

require_env() {
    # Web mode runs PostgreSQL 16 (ADR-0022/ADR-0064): SA_DB_OWNER_PASSWORD
    # + SA_DB_PASSWORD are required by the compose `:?` guards. Prefer
    # docker/.env (family convention), fall back to a root .env.
    if [ -f "docker/.env" ]; then
        COMPOSE_ENV_ARGS=(--env-file docker/.env -f "${COMPOSE_FILE}")
        if [ -f "$COMPOSE_OVERRIDE_FILE" ]; then COMPOSE_ENV_ARGS+=(-f "$COMPOSE_OVERRIDE_FILE"); fi
    elif [ -f ".env" ]; then
        echo -e "${YELLOW}Note: using root .env (docker/.env is the family convention).${NC}"
        COMPOSE_ENV_ARGS=(--env-file .env -f "${COMPOSE_FILE}")
        if [ -f "$COMPOSE_OVERRIDE_FILE" ]; then COMPOSE_ENV_ARGS+=(-f "$COMPOSE_OVERRIDE_FILE"); fi
    else
        die "docker/.env not found. Run: cp docker/.env.production.example docker/.env && set SA_DB_OWNER_PASSWORD + SA_DB_PASSWORD"
    fi
}

# ── env-file helpers (shared installer/updater helpers) ──────────────────────
# Used by the bundle installer/updater (scripts/install.sh, update.sh); the
# developer scripts keep require_env above. Written to survive
# `set -euo pipefail` in the sourcing script.
#
# Study keeps its docker/.env → root .env fallback (family convention first):
# docker/.env when it exists, root .env when only that does, docker/.env when
# neither does (the installer then creates it from the example). The installer
# never migrates a root .env silently — it uses it where it is.

ENV_FILE="docker/.env"

# The compose project name fallback: study's pinned top-level `name:` in
# the standalone compose file. lib-family.sh's resolve_compose_project()
# reads PROJECT_FALLBACK; it must be set before the source below.
PROJECT_FALLBACK="study-assistant"

# shellcheck source=/dev/null
. "$(dirname "${BASH_SOURCE[0]}")/lib-family.sh"

resolve_env_file() {
    if [ -f "docker/.env" ]; then
        ENV_FILE="docker/.env"
    elif [ -f ".env" ]; then
        ENV_FILE=".env"
        echo -e "${YELLOW}Note: using root .env (docker/.env is the family convention).${NC}"
    else
        ENV_FILE="docker/.env"
    fi
    COMPOSE_ENV_ARGS=(--env-file "$ENV_FILE" -f "${COMPOSE_FILE}")
    if [ -f "$COMPOSE_OVERRIDE_FILE" ]; then COMPOSE_ENV_ARGS+=(-f "$COMPOSE_OVERRIDE_FILE"); fi
}

# refresh_images — pull the registry image when STUDY_IMAGE points at one;
# a no-op for local builds (compose builds instead).
refresh_images() {
    if [ -n "${STUDY_IMAGE:-}" ]; then
        run_compose pull
    fi
}

# up_stack — bring the stack up: registry image → no local build; otherwise
# build the image from docker/Dockerfile.
up_stack() {
    if [ -n "${STUDY_IMAGE:-}" ]; then
        run_compose up -d --no-build
    else
        run_compose up --build -d
    fi
}

# One-time database/role rename for the ADR-0022 amendment (2026-09-30):
# legacy `neuro_study*` names → `neuronection_study*` (database
# neuronection_study (+ _test / _demo), roles neuronection_study_owner /
# neuronection_study_app). Existing volumes ignore POSTGRES_DB after first
# boot, so the db service is started first and the names are inspected
# inside it. PostgreSQL refuses to rename the session's own user, so the
# owner role is renamed through a throwaway superuser, and it refuses to
# rename a database other clients are connected to, so a pending rename
# stops the stack first (the caller brings it straight back up). No-op on
# fresh installs and on re-runs (nothing legacy left to rename); a
# connected bootstrap role is required, else we fail loud with the manual
# recipe (docker/README.md → "Renaming neuro_* → neuronection_*").
migrate_legacy_db_names() {
    local PAIR ROLE OLD_DB NEW_DB OLD_EXISTS NEW_EXISTS CONNECTED="" PENDING=""
    local -a PSQL
    run_compose up -d db >/dev/null \
        || die "Could not start postgres to check legacy database names."
    for _ in $(seq 1 30); do
        for ROLE in neuronection_study_owner neuro_study_owner admin; do
            if run_compose exec -T db psql -U "$ROLE" -d postgres -tAc "select 1" >/dev/null 2>&1; then
                CONNECTED="$ROLE"
                break 2
            fi
        done
        sleep 2
    done
    [ -z "$CONNECTED" ] && die "Cannot connect to postgres to check legacy database names — see docker/README.md → \"Renaming neuro_* → neuronection_*\"."
    PSQL=(exec -T db psql -U "$CONNECTED" -d postgres -v ON_ERROR_STOP=1)

    # Inspect before mutating: rename only when the legacy name exists and
    # the new one is absent — a stack that already carries both is a manual
    # call — and remember that something is pending, because ALTER DATABASE
    # cannot run while clients hold a connection to the old database.
    for PAIR in \
        "neuro_study:neuronection_study" \
        "neuro_study_test:neuronection_study_test" \
        "neuro_study_demo:neuronection_study_demo"; do
        OLD_DB="${PAIR%%:*}"
        NEW_DB="${PAIR##*:}"
        OLD_EXISTS="$(run_compose "${PSQL[@]}" -tAc "select 1 from pg_database where datname='$OLD_DB'")"
        [ "$OLD_EXISTS" = "1" ] || continue
        NEW_EXISTS="$(run_compose "${PSQL[@]}" -tAc "select 1 from pg_database where datname='$NEW_DB'")"
        [ "$NEW_EXISTS" = "1" ] && die "Both ${OLD_DB} and ${NEW_DB} exist — resolve manually (dump the old one, restore into ${NEW_DB}) before re-running."
        PENDING=1
    done
    if [ "$(run_compose "${PSQL[@]}" -tAc "select 1 from pg_roles where rolname='neuro_study_app'")" = "1" ]; then
        [ "$(run_compose "${PSQL[@]}" -tAc "select 1 from pg_roles where rolname='neuronection_study_app'")" = "1" ] \
            && die "Both neuro_study_app and neuronection_study_app exist — resolve manually before re-running."
        PENDING=1
    fi
    if [ "$(run_compose "${PSQL[@]}" -tAc "select 1 from pg_roles where rolname='neuro_study_owner'")" = "1" ]; then
        [ "$(run_compose "${PSQL[@]}" -tAc "select 1 from pg_roles where rolname='neuronection_study_owner'")" = "1" ] \
            && die "Both neuro_study_owner and neuronection_study_owner exist — resolve manually before re-running."
        PENDING=1
    fi

    if [ -n "$PENDING" ]; then
        run_compose stop >/dev/null 2>&1 || true
        run_compose up -d db >/dev/null \
            || die "Could not restart postgres for the legacy rename."
        for _ in $(seq 1 30); do
            run_compose exec -T db psql -U "$CONNECTED" -d postgres -tAc "select 1" >/dev/null 2>&1 && break
            sleep 2
        done
        run_compose exec -T db psql -U "$CONNECTED" -d postgres -tAc "select 1" >/dev/null 2>&1 \
            || die "postgres did not come back for the legacy rename — see docker/README.md → \"Renaming neuro_* → neuronection_*\"."
    fi

    for PAIR in \
        "neuro_study:neuronection_study" \
        "neuro_study_test:neuronection_study_test" \
        "neuro_study_demo:neuronection_study_demo"; do
        OLD_DB="${PAIR%%:*}"
        NEW_DB="${PAIR##*:}"
        OLD_EXISTS="$(run_compose "${PSQL[@]}" -tAc "select 1 from pg_database where datname='$OLD_DB'")"
        [ "$OLD_EXISTS" = "1" ] || continue
        run_compose "${PSQL[@]}" -c "ALTER DATABASE \"${OLD_DB}\" RENAME TO \"${NEW_DB}\";" >/dev/null \
            || die "Could not rename database ${OLD_DB} → ${NEW_DB} — see docker/README.md → \"Renaming neuro_* → neuronection_*\"."
        echo -e "${GREEN}Renamed database ${OLD_DB} → ${NEW_DB}${NC}"
    done

    if [ "$(run_compose "${PSQL[@]}" -tAc "select 1 from pg_roles where rolname='neuro_study_app'")" = "1" ]; then
        run_compose "${PSQL[@]}" -c "ALTER ROLE neuro_study_app RENAME TO neuronection_study_app;" >/dev/null \
            || die "Could not rename role neuro_study_app — see docker/README.md → \"Renaming neuro_* → neuronection_*\"."
        echo -e "${GREEN}Renamed role neuro_study_app → neuronection_study_app${NC}"
    fi

    # The owner role goes last: once renamed, the bootstrap session user we
    # connected as may no longer exist.
    if [ "$(run_compose "${PSQL[@]}" -tAc "select 1 from pg_roles where rolname='neuro_study_owner'")" = "1" ]; then
        run_compose "${PSQL[@]}" -c "DROP ROLE IF EXISTS sa_db_migrator;" >/dev/null
        run_compose "${PSQL[@]}" -c "CREATE ROLE sa_db_migrator LOGIN SUPERUSER;" >/dev/null \
            || die "Could not create the throwaway sa_db_migrator role — see docker/README.md → \"Renaming neuro_* → neuronection_*\"."
        run_compose exec -T db \
            psql -U sa_db_migrator -d postgres -v ON_ERROR_STOP=1 \
            -c "ALTER ROLE neuro_study_owner RENAME TO neuronection_study_owner;" >/dev/null \
            || die "Could not rename role neuro_study_owner — see docker/README.md → \"Renaming neuro_* → neuronection_*\"."
        run_compose exec -T db \
            psql -U neuronection_study_owner -d postgres -v ON_ERROR_STOP=1 \
            -c "DROP ROLE sa_db_migrator;" >/dev/null
        echo -e "${GREEN}Renamed role neuro_study_owner → neuronection_study_owner${NC}"
    fi
    run_compose "${PSQL[@]}" -c "DROP ROLE IF EXISTS sa_db_migrator;" >/dev/null 2>&1 || true
}

# Wait until the app reports healthy via the nginx entrypoint. The poll
# interval and attempt count are overridable (HEALTH_WAIT_INTERVAL /
# HEALTH_WAIT_ATTEMPTS — the installer selftest drives both). On failure,
# name the compose services and the last log lines instead of pointing at
# a bare curl.
wait_for_backend_healthy() {
    local interval="${HEALTH_WAIT_INTERVAL:-2}"
    local attempts="${HEALTH_WAIT_ATTEMPTS:-60}"
    local i
    echo -e "${GREEN}Waiting for the app to become healthy at ${HEALTH_URL}...${NC}"
    for i in $(seq 1 "$attempts"); do
        if curl -fsS "$HEALTH_URL" 2>/dev/null | grep -q '"status"'; then
            echo -e "${GREEN}App is healthy: ${HEALTH_URL}${NC}"
            return 0
        fi
        sleep "$interval"
    done
    echo -e "${RED}App did not become healthy within $((attempts * interval))s.${NC}" >&2
    report_compose_failure
    return 1
}

# Print what the stack actually looks like plus the last log lines of the
# one-shot migrate job and the app, so a failed boot names its culprit
# instead of pointing at a bare health URL.
report_compose_failure() {
    echo -e "${YELLOW}Compose services:${NC}" >&2
    run_compose ps -a 2>/dev/null | sed 's/^/  /' >&2 || true
    echo -e "${YELLOW}Last log lines — migrate:${NC}" >&2
    run_compose logs --tail 15 migrate 2>/dev/null | sed 's/^/  /' >&2 || true
    echo -e "${YELLOW}Last log lines — app:${NC}" >&2
    run_compose logs --tail 15 app 2>/dev/null | sed 's/^/  /' >&2 || true
    echo >&2
    echo -e "Fix the failure above, then re-run this script — it reuses ${ENV_FILE}." >&2
    echo -e "Dig deeper: ${DOCKER_COMPOSE_CMD[*]} ${COMPOSE_ENV_ARGS[*]} logs migrate" >&2
}

# ── Published-port pre-flight ────────────────────────────────────────────────
# A bind conflict otherwise surfaces mid-startup as a raw daemon error,
# after the pull, with no hint which knob to turn. The port set is read
# from the RENDERED compose model — the only source that knows about bind
# addresses and services added later — so this runs after the env file
# exists (compose interpolates it).

# Fail fast, before anything is pulled or started, when a published host
# port is already taken by something that is not this stack. --auto moves
# a busy port to the next free one and writes it to the env file instead.
# Exit code 4 = port conflict (the installer contract).
# Usage: check_published_ports [--auto]
check_published_ports() {
    local AUTO=0
    if [ "${1:-}" = "--auto" ]; then AUTO=1; fi
    local PROJECT LIST SVC PORT VAR FREE CONFLICTS=""
    PROJECT="$(resolve_compose_project)"
    LIST="$(rendered_ports)"
    if [ -z "$LIST" ]; then
        echo -e "${YELLOW}Port pre-flight: could not render the compose model — skipping.${NC}"
        return 0
    fi
    while IFS=$'\t' read -r SVC PORT; do
        [ -n "$PORT" ] || continue
        port_in_use "$PORT" || continue
        port_owner_is_project "$PORT" "$PROJECT" && continue
        VAR="$(port_env_var "$PORT" || true)"
        if [ "$AUTO" = "1" ] && [ -n "$VAR" ]; then
            FREE="$(next_free_port "$PORT")" || FREE=""
            if [ -n "$FREE" ]; then
                set_env_value "$VAR" "$FREE"
                echo -e "${GREEN}Port ${PORT} was busy — ${VAR}=${FREE} written to .env (${ENV_FILE}).${NC}"
                continue
            fi
        fi
        if [ -n "$VAR" ]; then
            CONFLICTS="${CONFLICTS}  ${SVC}: host port ${PORT} is in use → set ${VAR}=<free port> in ${ENV_FILE}"$'\n'
        else
            CONFLICTS="${CONFLICTS}  ${SVC}: host port ${PORT} is in use and is a literal in ${COMPOSE_FILE} → edit it there"$'\n'
        fi
    done <<< "$LIST"
    if [ -n "$CONFLICTS" ]; then
        echo -e "${RED}"
        echo "Port conflict — the stack cannot start:"
        printf '%s' "$CONFLICTS"
        echo -e "${NC}"
        echo "  Find the holder:  ss -ltnp | grep ':<port>'   (or: lsof -i :<port>)"
        echo "  Then re-run this script — it reuses ${ENV_FILE}."
        echo "  Or let the installer pick free ports: --auto-ports"
        echo -e "${RED}Aborted before pulling or starting anything.${NC}"
        exit 4
    fi
    echo -e "${GREEN}Port pre-flight: no conflicts.${NC}"
}
