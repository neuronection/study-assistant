#!/bin/bash
# lib-update.sh — shared update core for the family installer (contract 2).
#
# SOURCE ORDER (the product update.sh must follow):
#   source lib-docker.sh    # globals + helpers; it sources lib-family.sh
#   source lib-update.sh    # this file, after lib-docker.sh
#   take_install_lock ...   # only after both sources
#
# A product update.sh sets the globals below and defines every hook before it
# calls the functions. The first call verifies every required hook with
# `declare -F`; a missing hook is a programming error and exits 1.
#
# Globals (set by lib-docker.sh and the product update.sh):
#   ENV_FILE ENV_TEMPLATE COMPOSE_FILE COMPOSE_ENV_ARGS PROJECT_FALLBACK
#   PRODUCT_KEY PRODUCT_TITLE INSTALLER_JSON MANIFEST_JSON IMAGE_KEYS
#   IMAGE_ENV HEALTH_PATH READY_PATH DOCS_URL SETUP_MODE PREVIOUS_TREE
#   SCRIPT_DIR (the product scripts directory; UPDATE_SCRIPT for rollback text)
#
# Functions (call in this order):
#   update_parse_flags "$@"
#   update_preflight
#   update_load_config
#   update_resolve_pin
#   update_apply_pin_plan
#   update_port_preflight
#   update_verify_images
#   update_pull
#   update_backfill_env
#   update_pre_start
#   update_start
#   update_wait_ready
#   update_persist_pins
#   update_write_state
#   update_summary
#
# Pin-last: update_persist_pins is a separate call and must run only after
# update_wait_ready succeeds. A failed pull/start/wait leaves ENV_FILE intact.
#
# Required product hooks (all checked with `declare -F` before use):
#   update_flag_extra update_config_extra pin_env_var pin_export persist_pins
#   assert_services pull_images pre_start start_stack post_start wait_backend
#   wait_ready report_failure summary_lines
# `print_help` is also required for --help.
#
# This file is generated/vendored: edit the dev template, never a product copy.

_update_require_hooks() {
    local hook missing=""
    for hook in \
        update_flag_extra update_config_extra pin_env_var pin_export persist_pins \
        assert_services pull_images pre_start start_stack post_start wait_backend \
        wait_ready report_failure summary_lines; do
        declare -F "$hook" >/dev/null 2>&1 || missing="${missing:+$missing }$hook"
    done
    if [ -n "$missing" ]; then
        echo "lib-update: missing required product hook(s): $missing" >&2
        echo "  define every hook in the product update.sh (see the header)" >&2
        exit 1
    fi
}

_update_image_repo_hint() {
    case "$1" in
        *@sha256:*) printf '%s' "${1%%@*}" ;;
        *:*)        printf '%s' "${1%%:*}" ;;
        *)          printf '%s' "$1" ;;
    esac
}

_update_manifest_primary_pin() {
    local K REF
    # shellcheck disable=SC2086  # IMAGE_KEYS is the space-separated key set
    for K in ${IMAGE_KEYS:-}; do
        REF="$(json_field "${MANIFEST_JSON:-}" "images.$K")"
        [ -n "$REF" ] && { printf '%s' "$REF"; return 0; }
    done
    printf ''
}

_update_port_conflict() {
    echo -e "${RED}$1${NC}" >&2
    exit 4
}

update_parse_flags() {
    _update_require_hooks
    NO_PULL=0
    NO_WAIT=0
    IMAGE_TAG_ARG=""
    IMAGE_ARGS=()
    ALLOW_ROOT="${ALLOW_ROOT:-}"
    case "$ALLOW_ROOT" in 1|true|TRUE|yes|YES) ALLOW_ROOT=1 ;; *) ALLOW_ROOT="" ;; esac
    while [ "$#" -gt 0 ]; do
        case "$1" in
            -h|--help)
                if ! declare -F print_help >/dev/null 2>&1; then
                    echo "lib-update: print_help is required for --help" >&2
                    exit 1
                fi
                print_help
                ;;
            --no-pull) NO_PULL=1 ;;
            --no-wait) NO_WAIT=1 ;;
            --allow-root) ALLOW_ROOT=1 ;;
            --image)
                [ "$#" -ge 2 ] || die "--image needs a value ([KEY=]REF)"
                IMAGE_ARGS+=("$2"); shift ;;
            --image-tag)
                [ "$#" -ge 2 ] || die "--image-tag needs a value"
                IMAGE_TAG_ARG="$2"; shift ;;
            *)
                UPDATE_FLAG_SHIFT=1
                if update_flag_extra "$1" "${2:-}"; then
                    case "${UPDATE_FLAG_SHIFT:-1}" in
                        ''|*[!0-9]*) UPDATE_FLAG_SHIFT=1 ;;
                    esac
                    [ "$UPDATE_FLAG_SHIFT" -ge 1 ] || UPDATE_FLAG_SHIFT=1
                    [ "$UPDATE_FLAG_SHIFT" -le "$#" ] \
                        || die "update_flag_extra consumed more arguments than remain for '$1'"
                    shift "$UPDATE_FLAG_SHIFT"
                    continue
                fi
                echo "Unknown parameter: $1 (try --help)" >&2
                exit 1
                ;;
        esac
        shift
    done
}

update_preflight() {
    _update_require_hooks
    if [ "$(id -u)" = "0" ] && [ -z "${ALLOW_ROOT:-}" ]; then
        echo -e "${RED}Refusing to run as root (the installer contract: no root, no sudo).${NC}" >&2
        echo "  Re-run as your normal account; CI/disposable containers only: --allow-root" >&2
        exit 1
    fi
    [ -f "${COMPOSE_FILE:-}" ] \
        || die "run this from the extracted bundle root (the new release tree)"
    local root
    root="$(cd "${SCRIPT_DIR:-$(pwd)}/.." && pwd)"
    take_install_lock "$root"
    # N-1 path: an older tree may have recorded the legacy env file. Migrate
    # it in this (new) tree before update_config_extra requires the env file.
    migrate_legacy_env "$root" \
        || die "could not migrate the legacy env file to the root .env (see the message above); nothing was changed."
    resolve_env_file "$root"
    check_docker
    [ "${DOCKER_COMPOSE_CMD:-}" = "docker compose" ] \
        || die "Docker Compose v2 ('docker compose') is required; legacy docker-compose v1 cannot run the standalone stack."
    update_config_extra
    [ -f "${ENV_FILE:-}" ] \
        || die "${ENV_FILE:-the env file} not found — this is not an existing install. Run the installer first."
}

update_load_config() {
    _update_require_hooks
    [ -n "${INSTALLER_JSON:-}" ] || die "update_load_config: INSTALLER_JSON is unset"
    [ -n "${MANIFEST_JSON:-}" ] || die "update_load_config: MANIFEST_JSON is unset"
    local cfg
    cfg="$(json_field "$INSTALLER_JSON" healthPath)"
    [ -n "$cfg" ] && HEALTH_PATH="$cfg"
    [ -n "${HEALTH_PATH:-}" ] \
        || die "update_load_config: HEALTH_PATH is unset (ship healthPath or set it in the product updater)"
    READY_PATH="$(json_field "$INSTALLER_JSON" readyPath)"
    cfg="$(json_field "$INSTALLER_JSON" imageEnv)"
    [ -n "$cfg" ] && IMAGE_ENV="$cfg"
    [ -n "${IMAGE_ENV:-}" ] \
        || die "update_load_config: IMAGE_ENV is unset (ship imageEnv or set it in the product updater)"
    cfg="$(json_keys "$INSTALLER_JSON" imageKeys)"
    if [ -n "$cfg" ]; then
        IMAGE_KEYS="$cfg"
    elif [ -z "${IMAGE_KEYS:-}" ]; then
        echo -e "${YELLOW}Could not read imageKeys from the product config — accepting 'app' only.${NC}"
        IMAGE_KEYS="app"
    fi
    HTTP_PORT="$(env_value HTTP_PORT 80)"
    HEALTH_URL="http://127.0.0.1:${HTTP_PORT}${HEALTH_PATH}"
    MANIFEST_IMAGE="$(_update_manifest_primary_pin)"
    MANIFEST_VERSION="$(json_field "$MANIFEST_JSON" version)"
    PIN_ENV_VAR="$(pin_env_var)"
    [ -n "$PIN_ENV_VAR" ] \
        || die "update_load_config: pin_env_var returned no environment variable name"
}

update_resolve_pin() {
    _update_require_hooks
    local ARG KEY REF TAG REPO_SRC
    NEW_PIN=""
    OPERATOR_TYPED=0
    for ARG in ${IMAGE_ARGS[@]+"${IMAGE_ARGS[@]}"}; do
        KEY=""
        REF="$ARG"
        # Image refs never contain '=': a value that does is the bootstrap's
        # KEY=REF pin-passing form (the hand-off form the one-liner uses).
        case "$ARG" in
            *=*) KEY="${ARG%%=*}"; REF="${ARG#*=}" ;;
        esac
        if [ -n "$KEY" ]; then
            case " ${IMAGE_KEYS:-} " in
                *" $KEY "*) ;;
                *) die "unknown image key '$KEY' in --image '$ARG' — this product's imageKeys: ${IMAGE_KEYS:-}" ;;
            esac
        fi
        NEW_PIN="$REF"
        OPERATOR_TYPED=1
    done
    if [ -z "$NEW_PIN" ] && [ -n "${IMAGE_TAG_ARG:-}" ]; then
        TAG="${IMAGE_TAG_ARG#v}"
        case "$TAG" in
            [0-9]*.[0-9]*.[0-9]*) ;;
            *) die "--image-tag must look like X.Y.Z or vX.Y.Z (got: $IMAGE_TAG_ARG)" ;;
        esac
        REPO_SRC="${MANIFEST_IMAGE:-}"
        [ -z "$REPO_SRC" ] && REPO_SRC="$(env_value "${IMAGE_ENV:-}" '')"
        [ -n "$REPO_SRC" ] \
            || die "--image-tag needs the release manifest (or the existing pin) to resolve the image repository — pass --image ${IMAGE_KEYS%% *}=<full ref> instead."
        NEW_PIN="$(_update_image_repo_hint "$REPO_SRC"):${TAG}"
        OPERATOR_TYPED=1
    fi
    if [ -z "$NEW_PIN" ] && [ -n "${PIN_ENV_VAR:-}" ] && [ -n "${!PIN_ENV_VAR:-}" ]; then
        NEW_PIN="${!PIN_ENV_VAR}"
        OPERATOR_TYPED=1
    fi
    if [ -z "$NEW_PIN" ] && [ -n "${MANIFEST_IMAGE:-}" ]; then
        NEW_PIN="$MANIFEST_IMAGE"
    fi
    if [ -z "$NEW_PIN" ]; then
        echo -e "${GREEN}No new pin found — refreshing the current release.${NC}"
    fi
    # Operator-typed mutable pins are refused here; manifest-sourced pins are
    # checked against the rendered compose model below (exit 3).
    if [ "$OPERATOR_TYPED" -eq 1 ]; then
        case "${NEW_PIN:-}" in
            *:latest|*:main)
                die "Refusing the mutable pin '${NEW_PIN}' — latest/main float with the develop branch and can break the migrate step. The installer contract pins releases only; pass a release tag or a digest."
                ;;
        esac
    fi
}

update_apply_pin_plan() {
    _update_require_hooks
    OLD_PIN="$(env_value "$PIN_ENV_VAR" '')"
    IMAGE_PIN="$OLD_PIN"
    PIN_WILL_MOVE=0
    if [ -n "${NEW_PIN:-}" ] && [ "$NEW_PIN" != "$OLD_PIN" ]; then
        # Export the intended pin for the checks/pull; persist it only after
        # the stack is replaced and healthy (a failed run leaves ENV_FILE intact).
        PIN_WILL_MOVE=1
        IMAGE_PIN="$NEW_PIN"
        pin_export
        echo -e "${GREEN}Image pin will move: ${OLD_PIN:-<none>} → ${NEW_PIN}${NC}"
        echo -e "${YELLOW}Rollback on failure: bash \"${UPDATE_SCRIPT:-$0}\" --image ${OLD_PIN:-<previous pin>}${NC}"
    elif [ -n "$OLD_PIN" ]; then
        pin_export
        echo -e "${GREEN}Keeping the current image pin: ${OLD_PIN}${NC}"
    fi
}

update_port_preflight() {
    _update_require_hooks
    local service port project var ports
    project="$(resolve_compose_project)"
    ports="$(rendered_ports)"
    while IFS=$'\t' read -r service port; do
        [ -n "$service" ] && [ -n "$port" ] || continue
        port_owner_is_project "$port" "$project" && continue
        port_in_use "$port" || continue
        var="$(port_env_var "$port" || true)"
        if [ -n "$var" ]; then
            _update_port_conflict \
                "Port ${port} is already in use by another process; service '${service}' publishes it from ${var}. Free the port or set ${var} to another value."
        fi
        _update_port_conflict \
            "Port ${port} is already in use by another process; service '${service}' publishes it as a literal. Edit the compose file or free the port."
    done <<< "$ports"
}

update_verify_images() {
    _update_require_hooks
    [ -n "${IMAGE_PIN:-}" ] || return 0
    command -v python3 >/dev/null 2>&1 || return 0
    local services rendered img
    services="$(assert_services)"
    [ -n "$services" ] \
        || die "update_verify_images: assert_services returned no compose service names"
    # shellcheck disable=SC2086  # the service list is intentionally word-split
    rendered="$(run_compose config --format json 2>/dev/null | python3 -c '
import json, sys
try:
    model = json.load(sys.stdin)
except Exception:
    sys.exit(1)
for name in sys.argv[1:]:
    svc = (model.get("services") or {}).get(name) or {}
    print(svc.get("image") or "")
' $services 2>/dev/null || true)"
    if [ -n "$rendered" ]; then
        while IFS= read -r img; do
            [ -n "$img" ] || continue
            case "$img" in
                *:latest|*:main)
                    echo -e "${RED}Mutable image ref refused: compose resolved '${img}' — latest/main never reach rendered Compose (the installer contract pins releases only).${NC}" >&2
                    exit 3
                    ;;
            esac
            if [ "$img" != "$IMAGE_PIN" ]; then
                echo -e "${RED}Image verification failed: compose resolved '${img}' but the release pin is '${IMAGE_PIN}'.${NC}" >&2
                exit 3
            fi
        done <<< "$rendered"
        echo -e "${GREEN}Image pin verified: ${IMAGE_PIN}${NC}"
    fi
}

update_pull() {
    _update_require_hooks
    if [ "${NO_PULL:-0}" -eq 0 ]; then
        echo -e "${GREEN}Pulling the pinned images...${NC}"
        if ! pull_images; then
            echo -e "${RED}Image pull failed (offline host? registry auth?).${NC}" >&2
            echo "  The previous containers keep running. Re-run with --no-pull to reuse" >&2
            echo "  local images, or fix the network/credentials." >&2
            exit 2
        fi
    fi
}

update_backfill_env() {
    _update_require_hooks
    [ -n "${PREVIOUS_TREE:-}" ] || return 0
    [ -n "${ENV_TEMPLATE:-}" ] || return 0
    [ -f "$ENV_TEMPLATE" ] || return 0
    [ -f "$PREVIOUS_TREE/$ENV_TEMPLATE" ] || return 0
    backfill_env "$ENV_TEMPLATE" "$PREVIOUS_TREE/$ENV_TEMPLATE" "$ENV_FILE"
}

update_pre_start() {
    _update_require_hooks
    pre_start
}

update_start() {
    _update_require_hooks
    echo -e "${GREEN}Recreating the standalone stack...${NC}"
    if ! start_stack; then
        echo -e "${RED}docker compose up failed (exit above).${NC}" >&2
        report_failure start
        exit 3
    fi
    post_start
}

update_wait_ready() {
    _update_require_hooks
    [ "${NO_WAIT:-0}" -eq 0 ] || return 0
    if ! wait_backend; then
        report_failure wait
        exit 3
    fi
    if [ -n "${READY_PATH:-}" ]; then
        if ! wait_ready; then
            report_failure ready
            exit 3
        fi
    fi
}

update_persist_pins() {
    _update_require_hooks
    [ "${PIN_WILL_MOVE:-0}" -eq 1 ] || return 0
    persist_pins
    echo -e "${GREEN}Image pin saved: ${OLD_PIN:-<none>} → ${NEW_PIN}${NC}"
}

update_write_state() {
    _update_require_hooks
    write_install_state "$(pwd)" "${HTTP_PORT}" "${MANIFEST_VERSION:-}"
}

update_summary() {
    _update_require_hooks
    echo
    echo -e "${GREEN}Update complete.${NC}"
    echo "  URL:      http://$(hostname 2>/dev/null || echo localhost):${HTTP_PORT}"
    echo "  Health:   ${HEALTH_URL}"
    [ -n "${READY_PATH:-}" ] && echo "  Ready:    http://127.0.0.1:${HTTP_PORT}${READY_PATH}"
    echo "  Rollback: the previous pin is kept in ${ENV_FILE}; data via the restore script"
    summary_lines
}
