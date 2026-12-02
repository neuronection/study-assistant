#!/bin/bash
# lib-install.sh — shared install core for the family installer (contract 2).
#
# SOURCE ORDER (the product install.sh must follow):
#   source lib-docker.sh     # globals + helpers; it sources lib-family.sh
#   source lib-install.sh    # this file, after lib-docker.sh
#   take_install_lock ...    # only after both sources
#
# A product install.sh sets the globals below and defines every hook before it
# calls the functions. The first call verifies every required hook with
# `declare -F`; a missing hook is a programming error and exits 1.
#
# Globals (set by lib-docker.sh and the product install.sh):
#   ENV_FILE ENV_TEMPLATE COMPOSE_FILE COMPOSE_ENV_ARGS PROJECT_FALLBACK
#   PRODUCT_KEY PRODUCT_TITLE INSTALLER_JSON MANIFEST_JSON IMAGE_KEYS
#   IMAGE_ENV HEALTH_PATH READY_PATH DOCS_URL SETUP_MODE SCRIPT_DIR
# Optional globals the product may set in config_extra:
#   HTTP_PORT_ENV HTTP_BIND_ENV PUBLIC_URL_ENV (the environment variable names
#   that override the port, bind address and public URL for this product).
#
# Functions (call in this order):
#   install_parse_flags "$@"
#   install_preflight
#   install_load_config
#   install_host_hints
#   install_resolve_pin
#   install_resolve_network
#   install_ensure_env
#   install_persist_runtime
#   install_env_only_exit
#   install_reset
#   install_port_preflight
#   install_verify_images
#   install_pull
#   install_start
#   install_wait_ready
#   install_write_state
#   install_summary
#
# Required product hooks (all checked with `declare -F` before use):
#   install_flag_product generate_secrets post_env pin_env_var pin_export
#   persist_pins assert_services pull_images pre_start start_stack post_start
#   wait_backend wait_ready reset_stack report_failure summary_lines
#   preflight_extra config_extra
# `print_help` is also required for --help.
#
# This file is generated/vendored: edit the dev template, never a product copy.
# It carries no product name, port, env prefix or hardcoded path.

_install_require_hooks() {
    local hook missing=""
    for hook in \
        install_flag_product generate_secrets post_env pin_env_var pin_export \
        persist_pins assert_services pull_images pre_start start_stack post_start \
        wait_backend wait_ready reset_stack report_failure summary_lines \
        preflight_extra config_extra; do
        declare -F "$hook" >/dev/null 2>&1 || missing="${missing:+$missing }$hook"
    done
    if [ -n "$missing" ]; then
        echo "lib-install: missing required product hook(s): $missing" >&2
        echo "  define every hook in the product install.sh (see the header)" >&2
        exit 1
    fi
}

_install_image_repo_hint() {
    case "$1" in
        *@sha256:*) printf '%s' "${1%%@*}" ;;
        *:*)        printf '%s' "${1%%:*}" ;;
        *)          printf '%s' "$1" ;;
    esac
}

_install_manifest_primary_pin() {
    local K REF
    # shellcheck disable=SC2086  # IMAGE_KEYS is the space-separated key set
    for K in ${IMAGE_KEYS:-}; do
        REF="$(json_field "${MANIFEST_JSON:-}" "images.$K")"
        [ -n "$REF" ] && { printf '%s' "$REF"; return 0; }
    done
    printf ''
}

# The value of an optional environment override name, set -u safe.
_install_env_override() {
    [ -n "${1:-}" ] || { printf ''; return 0; }
    printf '%s' "${!1:-}"
}

_install_short_pin() {
    local pin="${1:-}"
    case "$pin" in
        *@sha256:*) printf '%s' "${pin%%@*}@${pin##*@sha256:}" ;;
        *)          printf '%s' "$pin" ;;
    esac
}

_install_setup_hint() {
    case "${SETUP_MODE:-}" in
        "first user = admin") printf '%s' "Open the URL and register — the first user becomes the admin." ;;
        "setup token")        printf '%s' "Open the setup URL printed once by the installer." ;;
        *)                    printf '%s' "Open the URL and complete the first-run setup." ;;
    esac
}

# shellcheck disable=SC2034  # RESET_YES is read by the product reset_stack hook
install_parse_flags() {
    _install_require_hooks
    ENV_ONLY=0
    NO_PULL=0
    NO_WAIT=0
    AUTO_PORTS=0
    NO_PORTS=0
    RESET=0
    RESET_YES=0
    IMAGE_TAG_ARG=""
    HTTP_PORT_ARG=""
    PUBLIC_URL_ARG=""
    BIND_ARG=""
    ALLOW_ROOT="${ALLOW_ROOT:-}"
    case "$ALLOW_ROOT" in 1|true|TRUE|yes|YES) ALLOW_ROOT=1 ;; *) ALLOW_ROOT="" ;; esac
    IMAGE_ARGS=()
    while [ "$#" -gt 0 ]; do
        case "$1" in
            -h|--help)
                if ! declare -F print_help >/dev/null 2>&1; then
                    echo "lib-install: print_help is required for --help" >&2
                    exit 1
                fi
                print_help
                ;;
            --env-only) ENV_ONLY=1 ;;
            --no-pull) NO_PULL=1 ;;
            --no-wait) NO_WAIT=1 ;;
            --auto-ports) AUTO_PORTS=1 ;;
            --no-ports) NO_PORTS=1 ;;
            --reset) RESET=1 ;;
            --yes) RESET_YES=1 ;;
            --allow-root) ALLOW_ROOT=1 ;;
            --image)
                [ "$#" -ge 2 ] || die "--image needs a value ([KEY=]REF)"
                IMAGE_ARGS+=("$2"); shift ;;
            --image-tag)
                [ "$#" -ge 2 ] || die "--image-tag needs a value"
                IMAGE_TAG_ARG="$2"; shift ;;
            --public-url)
                [ "$#" -ge 2 ] || die "--public-url needs a value"
                PUBLIC_URL_ARG="$2"; shift ;;
            --bind)
                [ "$#" -ge 2 ] || die "--bind needs an IP address"
                BIND_ARG="$2"; shift ;;
            --http-port)
                [ "$#" -ge 2 ] || die "--http-port needs a value"
                case "$2" in ''|*[!0-9]*) die "--http-port needs a numeric PORT (got: $2)" ;; esac
                HTTP_PORT_ARG="$2"; shift ;;
            *)
                INSTALL_FLAG_SHIFT=1
                if install_flag_product "$1" "${2:-}"; then
                    case "${INSTALL_FLAG_SHIFT:-1}" in
                        ''|*[!0-9]*) INSTALL_FLAG_SHIFT=1 ;;
                    esac
                    [ "$INSTALL_FLAG_SHIFT" -ge 1 ] || INSTALL_FLAG_SHIFT=1
                    [ "$INSTALL_FLAG_SHIFT" -le "$#" ] \
                        || die "install_flag_product consumed more arguments than remain for '$1'"
                    shift "$INSTALL_FLAG_SHIFT"
                    continue
                fi
                echo -e "${RED}Unknown parameter: $1 (try --help)${NC}" >&2
                exit 1
                ;;
        esac
        shift
    done
}

install_preflight() {
    _install_require_hooks
    if [ "$(id -u)" = "0" ] && [ -z "${ALLOW_ROOT:-}" ]; then
        echo -e "${RED}Refusing to run as root (the installer contract: no root, no sudo).${NC}" >&2
        echo "  Re-run as your normal account (add it to the docker group if needed:" >&2
        echo "  sudo usermod -aG docker <user>, then log in again)." >&2
        echo "  CI/disposable containers only: --allow-root" >&2
        exit 1
    fi
    [ -n "${ALLOW_ROOT:-}" ] \
        && echo -e "${YELLOW}--allow-root: continuing as root (CI/disposable use only).${NC}"
    if [ "${BASH_VERSINFO[0]:-0}" -lt 4 ]; then
        echo "bash >= 4 is required (found ${BASH_VERSION:-unknown})." >&2
        exit 1
    fi
    [ -f "${COMPOSE_FILE:-}" ] \
        || die "run this from the extracted bundle root (the directory holding docker/ and scripts/)"
    local root
    root="$(cd "${SCRIPT_DIR:-$(pwd)}/.." && pwd)"
    take_install_lock "$root"
    migrate_legacy_env "$root" \
        || die "could not migrate the legacy env file to the root .env (see the message above); nothing was changed."
    resolve_env_file "$root"
    check_docker
    [ "${DOCKER_COMPOSE_CMD:-}" = "docker compose" ] \
        || die "Docker Compose v2 ('docker compose') is required; legacy docker-compose v1 cannot run the standalone stack."
    INSTALL_DIR="$(pwd)"
    preflight_extra
}

install_load_config() {
    _install_require_hooks
    [ -n "${INSTALLER_JSON:-}" ] || die "install_load_config: INSTALLER_JSON is unset"
    [ -n "${MANIFEST_JSON:-}" ] || die "install_load_config: MANIFEST_JSON is unset"
    HEALTH_PATH="$(json_field "$INSTALLER_JSON" healthPath)"
    READY_PATH="$(json_field "$INSTALLER_JSON" readyPath)"
    DOCS_URL="$(json_field "$INSTALLER_JSON" docsUrl)"
    IMAGE_ENV="$(json_field "$INSTALLER_JSON" imageEnv)"
    IMAGE_KEYS="$(json_keys "$INSTALLER_JSON" imageKeys)"
    DEFAULT_PORT="$(json_field "$INSTALLER_JSON" defaultPort)"
    MIN_RAM_GB="$(json_field "$INSTALLER_JSON" minRamGb)"
    SETUP_MODE="$(json_field "$INSTALLER_JSON" setupMode)"
    MANIFEST_VERSION="$(json_field "$MANIFEST_JSON" version)"
    # The product resolves its env-file fallback and any product defaults here,
    # before the core validates the fields it needs.
    config_extra
    [ -n "${HEALTH_PATH:-}" ] \
        || die "install_load_config: HEALTH_PATH is unset (ship healthPath or set it in config_extra)"
    [ -n "${IMAGE_ENV:-}" ] \
        || die "install_load_config: IMAGE_ENV is unset (ship imageEnv or set it in config_extra)"
    if [ -z "${IMAGE_KEYS:-}" ]; then
        echo -e "${YELLOW}Could not read imageKeys from the product config — accepting 'app' only.${NC}"
        IMAGE_KEYS="app"
    fi
    case "${DEFAULT_PORT:-}" in ''|*[!0-9]*) die "install_load_config: defaultPort must be numeric (got: ${DEFAULT_PORT:-})" ;; esac
    case "${MIN_RAM_GB:-}" in ''|*[!0-9]*) MIN_RAM_GB=4 ;; esac
    SETUP_HINT="$(_install_setup_hint)"
    PIN_ENV_VAR="$(pin_env_var)"
    [ -n "$PIN_ENV_VAR" ] \
        || die "install_load_config: pin_env_var returned no environment variable name"
}

install_host_hints() {
    _install_require_hooks
    local MEM_MB AVAIL_MB
    if [ -r /proc/meminfo ]; then
        MEM_MB="$(awk '/^MemTotal:/ {print int($2/1024); exit}' /proc/meminfo 2>/dev/null || true)"
        if [ -n "$MEM_MB" ] && [ "$MEM_MB" -lt "$((MIN_RAM_GB * 1024))" ]; then
            echo -e "${YELLOW}RAM hint: ${MIN_RAM_GB} GB is the family minimum; this host reports ${MEM_MB} MB.${NC}"
        fi
    fi
    if command -v df >/dev/null 2>&1; then
        AVAIL_MB="$(df -Pm . 2>/dev/null | awk 'NR==2 {print $4}' || true)"
        if [ -n "$AVAIL_MB" ] && [ "$AVAIL_MB" -gt 0 ] && [ "$AVAIL_MB" -lt 5120 ]; then
            echo -e "${YELLOW}Disk hint: ${AVAIL_MB} MB free — image pulls and uploads need headroom.${NC}"
        fi
    fi
}

install_resolve_pin() {
    _install_require_hooks
    local ARG KEY REF TAG REPO_SRC SRC
    MANIFEST_IMAGE="$(_install_manifest_primary_pin)"
    IMAGE_PIN=""
    OPERATOR_TYPED=0
    # 1. --image [KEY=]REF, the bootstrap's hand-off form (a bare REF wins last).
    for ARG in ${IMAGE_ARGS[@]+"${IMAGE_ARGS[@]}"}; do
        KEY=""
        REF="$ARG"
        case "$ARG" in
            *=*) KEY="${ARG%%=*}"; REF="${ARG#*=}" ;;
        esac
        if [ -n "$KEY" ]; then
            case " ${IMAGE_KEYS:-} " in
                *" $KEY "*) ;;
                *) die "unknown image key '$KEY' in --image '$ARG' — this product's imageKeys: ${IMAGE_KEYS:-}" ;;
            esac
        fi
        IMAGE_PIN="$REF"
        OPERATOR_TYPED=1
    done
    # 2. --image-tag X.Y.Z, with the repository derived from the manifest or pin.
    if [ -z "$IMAGE_PIN" ] && [ -n "${IMAGE_TAG_ARG:-}" ]; then
        TAG="${IMAGE_TAG_ARG#v}"
        case "$TAG" in
            [0-9]*.[0-9]*.[0-9]*) ;;
            *) die "--image-tag must look like X.Y.Z or vX.Y.Z (got: $IMAGE_TAG_ARG)" ;;
        esac
        REPO_SRC="${MANIFEST_IMAGE:-}"
        [ -z "$REPO_SRC" ] && REPO_SRC="$(env_value "$IMAGE_ENV" '')"
        [ -n "$REPO_SRC" ] \
            || die "--image-tag needs the release manifest (or the existing pin) to resolve the image repository — pass --image ${IMAGE_KEYS%% *}=<full ref> instead."
        IMAGE_PIN="$(_install_image_repo_hint "$REPO_SRC"):${TAG}"
        OPERATOR_TYPED=1
    fi
    # 3. the product's environment override.
    if [ -z "$IMAGE_PIN" ]; then
        SRC="$(_install_env_override "$IMAGE_ENV")"
        if [ -n "$SRC" ]; then
            IMAGE_PIN="$SRC"
            OPERATOR_TYPED=1
        fi
    fi
    # 4. the release manifest next to this bundle.
    [ -z "$IMAGE_PIN" ] && [ -n "${MANIFEST_IMAGE:-}" ] && IMAGE_PIN="$MANIFEST_IMAGE"
    # 5. the pin already in the env file (a re-run).
    [ -z "$IMAGE_PIN" ] && IMAGE_PIN="$(env_value "$PIN_ENV_VAR" '')"

    if [ -n "$IMAGE_PIN" ]; then
        # Operator-typed mutable pins are refused here; manifest/env-file pins
        # hit the rendered-compose wall in install_verify_images (exit 3).
        if [ "$OPERATOR_TYPED" -eq 1 ]; then
            case "$IMAGE_PIN" in
                *:latest|*:main)
                    die "Refusing the mutable pin '${IMAGE_PIN}' — latest/main float with the develop branch and can break the migrate step. The installer contract pins releases only; pass a release tag or a digest."
                    ;;
            esac
        fi
        pin_export
    elif [ "$ENV_ONLY" -eq 1 ]; then
        echo -e "${YELLOW}Warning: no image pin found — ${ENV_FILE} will be written without one.${NC}"
        echo "  Set it before starting: --image ${IMAGE_KEYS%% *}=<ref>, --image-tag X.Y.Z, or"
        echo "  ${IMAGE_ENV}=<ref>, or place the release manifest next to this bundle and re-run."
    else
        echo -e "${RED}No image pin. This is a source-free bundle — there is nothing to build.${NC}" >&2
        echo "  Pick one:" >&2
        echo "    * recommended: place the release manifest (from the same release) next to" >&2
        echo "      this bundle — the installer pins the exact image digest from it;" >&2
        echo "    * or re-run with --image-tag X.Y.Z (a published release tag);" >&2
        echo "    * or set ${IMAGE_ENV}=<registry image or digest ref> and re-run." >&2
        echo "  In a full source checkout, scripts/run-docker.sh is the build path." >&2
        exit 1
    fi

    # Release-skew guard: a hand-passed --image-tag must agree with the bundle.
    if [ -n "${IMAGE_TAG_ARG:-}" ] && [ -n "${MANIFEST_VERSION:-}" ]; then
        local MV="${MANIFEST_VERSION#v}"
        if [ "$MV" != "${IMAGE_TAG_ARG#v}" ]; then
            die "--image-tag ${IMAGE_TAG_ARG} does not match this bundle's release manifest (version ${MV}). Pin the matching release, or drop --image-tag and let the manifest pin it."
        fi
    fi
}

install_resolve_network() {
    _install_require_hooks
    local SRC B1 B2 B3 B4 B
    SRC="$(_install_env_override "${HTTP_PORT_ENV:-}")"
    HTTP_PORT="${HTTP_PORT_ARG:-${SRC:-$(env_value HTTP_PORT '')}}"
    [ -n "$HTTP_PORT" ] || HTTP_PORT="$DEFAULT_PORT"
    case "$HTTP_PORT" in ''|*[!0-9]*) die "HTTP_PORT must be numeric (got: $HTTP_PORT)" ;; esac
    HEALTH_URL="http://127.0.0.1:${HTTP_PORT}${HEALTH_PATH}"

    SRC="$(_install_env_override "${HTTP_BIND_ENV:-}")"
    HTTP_BIND="${BIND_ARG:-${SRC:-$(env_value HTTP_BIND '')}}"
    [ -n "$HTTP_BIND" ] || HTTP_BIND="0.0.0.0"
    [ "$HTTP_BIND" = "localhost" ] && HTTP_BIND="127.0.0.1"   # compose needs an IP literal
    case "$HTTP_BIND" in
        *[!0-9.]*) die "--bind must be an IP address like 127.0.0.1 (got: $HTTP_BIND)" ;;
    esac
    IFS='.' read -r B1 B2 B3 B4 <<BIND_EOF
$HTTP_BIND
BIND_EOF
    for B in "$B1" "$B2" "$B3" "$B4"; do
        case "$B" in ''|*[!0-9]*) die "--bind must be an IPv4 address like 127.0.0.1 (got: $HTTP_BIND)" ;; esac
        [ "$B" -le 255 ] || die "--bind octet out of range in ${HTTP_BIND}"
    done
}

install_ensure_env() {
    _install_require_hooks
    [ -n "${ENV_FILE:-}" ] || ENV_FILE=".env"
    ENV_WAS_FRESH=0
    if [ -f "${ENV_FILE:-}" ]; then
        echo -e "${GREEN}${ENV_FILE} already exists — leaving it untouched (secrets, pin and port are kept).${NC}"
    else
        [ -f "${ENV_TEMPLATE:-}" ] \
            || die "${ENV_TEMPLATE:-the env example} is missing — this is not a complete bundle."
        echo -e "${GREEN}No ${ENV_FILE} found — creating one from the example and generating fresh secrets.${NC}"
        ( umask 077; cp "$ENV_TEMPLATE" "$ENV_FILE" )
        chmod 600 "$ENV_FILE"
        generate_secrets
        ENV_WAS_FRESH=1
    fi
}

install_persist_runtime() {
    _install_require_hooks
    local SRC PUBLIC_URL
    if [ -n "${IMAGE_PIN:-}" ] && [ "$IMAGE_PIN" != "$(env_value "$PIN_ENV_VAR" '')" ]; then
        persist_pins
        echo -e "${GREEN}Pinned ${PIN_ENV_VAR}=${IMAGE_PIN} (saved in ${ENV_FILE}).${NC}"
    fi
    # Update-path guard: an install made before the persisted-port default must
    # not silently move ports on a re-run.
    SRC="$(_install_env_override "${HTTP_PORT_ENV:-}")"
    if [ "${ENV_WAS_FRESH:-0}" -eq 0 ] && [ -z "${HTTP_PORT_ARG:-}" ] && [ -z "$SRC" ] \
       && [ -z "$(env_value HTTP_PORT '')" ] && [ "$HTTP_PORT" != "80" ]; then
        echo -e "${YELLOW}This install predates persisted ports: keeping HTTP_PORT=80 (the old default) — set --http-port ${DEFAULT_PORT} to move it.${NC}"
        HTTP_PORT=80
    fi
    if [ "$HTTP_PORT" != "$(env_value HTTP_PORT '')" ]; then
        set_env_value HTTP_PORT "$HTTP_PORT"
        echo -e "${GREEN}Set HTTP_PORT=${HTTP_PORT} (saved in ${ENV_FILE}).${NC}"
    fi
    # Persist the bind only when explicitly chosen.
    SRC="$(_install_env_override "${HTTP_BIND_ENV:-}")"
    if [ -n "${BIND_ARG:-}" ] || [ -n "$SRC" ]; then
        if [ "$HTTP_BIND" != "$(env_value HTTP_BIND '')" ]; then
            set_env_value HTTP_BIND "$HTTP_BIND"
            echo -e "${GREEN}Set HTTP_BIND=${HTTP_BIND} (saved in ${ENV_FILE}).${NC}"
        fi
    fi
    # Persist an explicit public URL when the product names its variable.
    if [ -n "${PUBLIC_URL_ARG:-}" ] && [ -n "${PUBLIC_URL_ENV:-}" ]; then
        case "$PUBLIC_URL_ARG" in
            *://*) PUBLIC_URL="${PUBLIC_URL_ARG%/}" ;;
            *)     PUBLIC_URL="http://${PUBLIC_URL_ARG%/}" ;;
        esac
        if [ "$PUBLIC_URL" != "$(env_value "$PUBLIC_URL_ENV" '')" ]; then
            set_env_value "$PUBLIC_URL_ENV" "$PUBLIC_URL"
            echo -e "${GREEN}Set ${PUBLIC_URL_ENV}=${PUBLIC_URL} (saved in ${ENV_FILE}).${NC}"
        fi
    fi
    # Re-read the port the env file now carries (post_env may edit it).
    HEALTH_URL="http://127.0.0.1:$(env_value HTTP_PORT "$HTTP_PORT")${HEALTH_PATH}"
    HTTP_PORT="$(env_value HTTP_PORT "$HTTP_PORT")"
    post_env
    # A fresh env file cannot log into a database volume left by a previous
    # install (postgres only applies its password on first init).
    if [ "${ENV_WAS_FRESH:-0}" -eq 1 ]; then
        local PG_VOL
        PG_VOL="$(resolve_compose_project)_db_data"
        if docker volume inspect "$PG_VOL" >/dev/null 2>&1; then
            echo -e "${YELLOW}Warning: a previous install's database volume exists (${PG_VOL}).${NC}"
            echo "  The freshly generated credentials will not match it. Either restore your" >&2
            echo "  previous ${ENV_FILE}, or wipe it deliberately: bash $0 --reset --yes" >&2
        fi
    fi
}

install_env_only_exit() {
    _install_require_hooks
    [ "${ENV_ONLY:-0}" -eq 1 ] || return 0
    echo
    echo -e "${GREEN}Done — ${ENV_FILE} is ready. Start the stack with:${NC}"
    echo "  bash $0"
    echo "  (then: ${HEALTH_URL})"
    exit 0
}

install_reset() {
    _install_require_hooks
    [ "${RESET:-0}" -eq 1 ] || return 0
    reset_stack
}

install_port_preflight() {
    _install_require_hooks
    [ "${NO_PORTS:-0}" -eq 0 ] || return 0
    if [ "${AUTO_PORTS:-0}" -eq 1 ]; then
        check_published_ports --auto
    else
        check_published_ports
    fi
    # --auto-ports may have moved the port in the env file.
    HEALTH_URL="http://127.0.0.1:$(env_value HTTP_PORT "$HTTP_PORT")${HEALTH_PATH}"
    HTTP_PORT="$(env_value HTTP_PORT "$HTTP_PORT")"
}

install_verify_images() {
    _install_require_hooks
    [ -n "${IMAGE_PIN:-}" ] || return 0
    command -v python3 >/dev/null 2>&1 || {
        echo -e "${YELLOW}Skipping the image assert (python3 unavailable).${NC}"
        return 0
    }
    local services rendered img
    services="$(assert_services)"
    [ -n "$services" ] \
        || die "install_verify_images: assert_services returned no compose service names"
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
    [ -n "$rendered" ] || {
        echo -e "${YELLOW}Skipping the image assert (compose model not renderable).${NC}"
        return 0
    }
    while IFS= read -r img; do
        [ -n "$img" ] || continue
        case "$img" in
            *:latest|*:main)
                echo -e "${RED}Mutable image ref refused: compose resolved '${img}' — latest/main never reach rendered Compose (the installer contract pins releases only).${NC}" >&2
                echo "  Fix the ${IMAGE_ENV} pin in ${ENV_FILE} (or the release manifest) to a release digest/tag and re-run." >&2
                exit 3
                ;;
        esac
        if [ "$img" != "$IMAGE_PIN" ]; then
            echo -e "${RED}Image verification failed: compose resolved '${img}' but the release pin (release manifest / ${IMAGE_ENV}) is '${IMAGE_PIN}'.${NC}" >&2
            echo "  ${ENV_FILE} and the bundled compose file disagree about the image." >&2
            exit 3
        fi
    done <<< "$rendered"
    echo -e "${GREEN}Image pin verified: ${IMAGE_PIN}${NC}"
}

install_pull() {
    _install_require_hooks
    if [ "${NO_PULL:-0}" -eq 0 ]; then
        echo -e "${GREEN}Pulling the pinned images...${NC}"
        if ! pull_images; then
            echo -e "${RED}Image pull failed (offline host? registry auth?).${NC}" >&2
            echo "  Re-run with --no-pull to reuse local images, or fix the network/credentials." >&2
            exit 2
        fi
    elif [ -n "${IMAGE_PIN:-}" ] && ! docker image inspect "$IMAGE_PIN" >/dev/null 2>&1; then
        echo -e "${YELLOW}--no-pull: ${IMAGE_PIN} is not present locally — 'up' cannot fall back to building (a bundle has no source). Drop --no-pull to pull it first.${NC}"
    fi
}

install_start() {
    _install_require_hooks
    pre_start
    echo -e "${GREEN}Starting the standalone stack...${NC}"
    if ! start_stack; then
        echo -e "${RED}docker compose up failed (exit above).${NC}" >&2
        report_failure start
        exit 3
    fi
    post_start
}

install_wait_ready() {
    _install_require_hooks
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

install_write_state() {
    _install_require_hooks
    write_install_state "$(pwd)" "${HTTP_PORT}" "${MANIFEST_VERSION:-}"
}

install_summary() {
    _install_require_hooks
    local SHORT_PIN HOST_HINT PUBLIC_URL SRC
    SHORT_PIN="$(_install_short_pin "${IMAGE_PIN:-}")"
    HOST_HINT="$(hostname 2>/dev/null || echo localhost)"
    PUBLIC_URL=""
    [ -n "${PUBLIC_URL_ENV:-}" ] && PUBLIC_URL="$(env_value "$PUBLIC_URL_ENV" '')"
    echo
    echo -e "${GREEN}======================================================${NC}"
    echo -e "${GREEN}   ${PRODUCT_TITLE} is running!${NC}"
    echo -e "${GREEN}======================================================${NC}"
    echo "  Install:  ${INSTALL_DIR}"
    [ -n "${MANIFEST_VERSION:-}" ] && echo "  Version:  ${MANIFEST_VERSION}"
    echo "  Image:    ${SHORT_PIN:-unpinned}"
    if [ -n "$PUBLIC_URL" ]; then
        echo "  URL:      ${PUBLIC_URL}   (${PUBLIC_URL_ENV} — the address cookies/CORS accept)"
    else
        echo "  URL:      http://${HOST_HINT}:${HTTP_PORT}   (or http://<your-host>:${HTTP_PORT})"
    fi
    echo "  Bind:     ${HTTP_BIND}:${HTTP_PORT} → container :80"
    echo "  Health:   ${HEALTH_URL}"
    [ -n "${READY_PATH:-}" ] && echo "  Ready:    http://127.0.0.1:${HTTP_PORT}${READY_PATH}"
    echo "  Setup:    ${SETUP_HINT}"
    echo "  Docs:     ${DOCS_URL}"
    summary_lines
}
