#!/usr/bin/env bash
# shellcheck disable=SC2034,SC1091,SC2015,SC2153,SC2329  # API globals, sourced harness and assertion idiom

# Study Assistant — installer self-test (the family installer contract wall)
#
# Exercises scripts/install.sh, scripts/update.sh and
# scripts/build-deploy-bundle.sh against a fake `docker` (no daemon, no
# images, no network) and a fake `curl`, plus a real bound socket for the
# port-conflict cases. Covers the contract flags, the image pin sources
# (manifest / --image-tag / $STUDY_IMAGE), the :latest refusal, the
# release-skew guard, the image assert, the port pre-flight, --auto-ports,
# --reset, the /api/v1/health wait failure reporting, root .env (with the
# legacy docker/.env migration), study's refresh_images / up_stack --no-build start
# pair, the contractVersion 2 bundle/manifest shape (lib-family.sh and the
# shared lib-update.sh and lib-install.sh, including docker/init-db.sh), the
# lib-family source order and the shared install/update cores (source order,
# fail-closed hooks, pin-last). No case needs real Docker, a registry or a
# network.
#
# The shared sandbox/runner/shims/assertions live in
# scripts/selftest-harness.sh (plan 231 §2.1, API v1). This file keeps every
# study case and label inline and supplies only the product hooks; it never
# generates suites.
#
# Usage:
#   bash scripts/install.selftest.sh          # run every case
#   bash scripts/install.selftest.sh -v       # also print each command's output
#
# Exit: 0 all cases pass, 1 at least one failed.

set -u


HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CORE="$(cd "$HERE/.." && pwd)"

HARNESS_PRODUCT="study"
HARNESS_CORE="$CORE"
# shellcheck source=scripts/selftest-harness.sh
. "$HERE/selftest-harness.sh"
[ "${HARNESS_API_VERSION:-}" = "1" ] \
    || { echo "selftest-harness.sh API v1 is required (got: ${HARNESS_API_VERSION:-unset})" >&2; exit 1; }

VERBOSE=0
[ "${1:-}" = "-v" ] && VERBOSE=1

PIN_DIGEST="ghcr.io/neuronection/study-assistant@sha256:000000000000000000000000000000000000000000000000000000000000c0ffee"
OLD_PIN="ghcr.io/neuronection/study-assistant@sha00000000000000000000000000000000000000000000000000000000000000ldp1n"
SANDBOX_VERSION="0.13.1"

# ── product hooks (defined after sourcing, before harness_begin) ────────────
product_pins() {
    HARNESS_PIN="$PIN_DIGEST"
    HARNESS_VERSION="$SANDBOX_VERSION"
}

# The study sandbox: harness_new_sandbox copies the REAL install/update/lib
# scripts, installer.json and docker/.env.production.example; this writes the
# study compose model, the release manifest (contractVersion 2) and the
# rendered-compose fixture. It must not write to stdout.
product_sandbox() { # DIR PORT
    local DIR="$1" port="$2"
    # The shared harness copies install/update/lib-docker/lib-family/lib-update;
    # the vendored install core is product-scoped, so copy the real one here.
    cp "$CORE/scripts/lib-install.sh" "$DIR/scripts/lib-install.sh"
    cat > "$DIR/docker/docker-compose.standalone.yml" <<YAML
services:
  nginx:
    image: nginx:1.31.8-alpine
    ports:
      - "\${HTTP_PORT:-$port}:80"
YAML
    printf '{\n  "schemaVersion": 2,\n  "product": "study",\n  "version": "%s",\n  "tag": "v%s",\n  "contractVersion": "2",\n  "images": { "app": "%s" }\n}\n' \
        "$HARNESS_VERSION" "$HARNESS_VERSION" "$HARNESS_PIN" > "$DIR/manifest.json"
    printf '{"name": "study-assistant", "services": {\n  "db": {"image": "pgvector/pgvector:0.8.7-pg16"},\n  "nginx": {"image": "nginx:1.31.8-alpine", "ports": [{"published": "%s", "target": 80}]},\n  "app": {"image": "%s"},\n  "migrate": {"image": "%s"}\n}}\n' \
        "$port" "$HARNESS_PIN" "$HARNESS_PIN" > "$DIR/fixtures/compose.json"
}

# An existing operator .env (root): the update cases start from the previous
# pin and the sandbox's published port.
product_seed_env() { # DIR
    cat > "$1/.env" <<ENV
SA_SESSION_KEY=marker-session-secret-keep-me
SA_REFRESH_KEY=marker-refresh-secret-keep-me
SA_DATA_KEY=marker-data-secret-keep-me
SA_DB_OWNER_PASSWORD=marker-owner-pw
SA_DB_PASSWORD=marker-app-pw
STUDY_IMAGE=${SEED_PIN}
HTTP_PORT=${SEED_PORT}
ENV
}

# installer.json is the public projection: the dev-workspace facts repoDir and
# phase are intentionally absent. It must match the contract schema shape
# (installer.schema.json: required keys, additionalProperties:false, the study
# values the family contract pins — contractVersion 2, the four runtime facts,
# healthPath /api/v1/health, readyPath /ready).
product_installer_assert() { # FILE
    python3 - "$1" <<'PY'
import json, sys
required = ["product", "title", "repo", "targetPath",
            "bundlePrefix", "bootstrapAsset", "envPrefix", "imageEnv",
            "imageKeys", "envFile", "dbService", "backupLedger", "restoreMode",
            "defaultDirName", "defaultPort", "healthPath",
            "readyPath", "setupMode", "minRamGb", "docsUrl", "installUrl",
            "contractVersion", "installFlags", "cookiePrefix", "sensitiveBackups"]
cfg = json.load(open(sys.argv[1]))
missing = [k for k in required if k not in cfg]
extra = [k for k in cfg if k not in required]
assert not missing, "missing required keys: %s" % missing
assert not extra, "extra keys rejected by additionalProperties:false: %s" % extra
assert cfg["product"] == "study", cfg["product"]
assert cfg["repo"] == "neuronection/study-assistant"
assert cfg["targetPath"] == "scripts/bootstrap.sh"
assert cfg["bundlePrefix"] == "study-compose", cfg["bundlePrefix"]
assert cfg["bootstrapAsset"] == "study-bootstrap", cfg["bootstrapAsset"]
assert cfg["envPrefix"] == "STUDY", cfg["envPrefix"]
assert cfg["imageEnv"] == "STUDY_IMAGE"
assert cfg["imageKeys"] == ["app"], cfg["imageKeys"]
assert cfg["readyPath"] == "/ready", "study exposes its readiness probe"
assert cfg["setupMode"] == "first user = admin", cfg["setupMode"]
assert cfg["defaultPort"] == 8091, cfg["defaultPort"]  # family default (8090/8091/8092)
assert cfg["healthPath"] == "/api/v1/health", "study's health endpoint is /api/v1/health"
assert cfg["docsUrl"] == "https://neuronection.com/en/docs/study/", cfg["docsUrl"]
assert cfg["installUrl"] == "https://neuronection.com/install/study.sh", cfg["installUrl"]
assert cfg["contractVersion"] == "2"
assert cfg["envFile"] == ".env", cfg["envFile"]
assert cfg["dbService"] == "db", cfg["dbService"]
assert cfg["backupLedger"] == "jsonl", cfg["backupLedger"]
assert cfg["restoreMode"] == "in-place", cfg["restoreMode"]
flags = set(cfg["installFlags"])
need = {"no-pull", "no-wait", "auto-ports", "no-ports", "http-port", "public-url", "bind",
        "env-only", "reset", "yes", "image-tag"}
assert need <= flags, "installFlags missing: %s" % (need - flags)
assert "no-token" not in flags
assert cfg["cookiePrefix"] == "sa_", cfg["cookiePrefix"]
assert cfg["sensitiveBackups"] is False, cfg["sensitiveBackups"]
print("installer.json schema shape OK")
PY
}

product_help_specs() {
    printf '%s\n' \
        "install.sh|bundle installer" \
        "update.sh|bundle updater" \
        "backup.sh|Usage: scripts/backup.sh [output-dir]" \
        "restore.sh|Restore a Study Assistant instance backup" \
        "uninstall.sh|family uninstall contract"
}

product_bundle_prefix() { printf '%s' "study-compose"; }

# Host scripts the source-free bundle ships (build-deploy-bundle.sh is the
# builder, not a member).
product_bundle_members() {
    printf '%s\n' install.sh update.sh backup.sh restore.sh uninstall.sh \
        lib-docker.sh lib-family.sh lib-update.sh lib-install.sh
}

# Thin adapters so the inline cases keep their original call shape; the
# harness owns the sandbox, runner, shims and listeners.
new_sandbox() { # NAME PIN [PORT]
    HARNESS_PIN="$2" harness_new_sandbox "$1" "${3:-$FREE_PORT}"
}

seed_env() { # DIR PIN PORT
    SEED_PIN="$2" SEED_PORT="$3" product_seed_env "$1"
}

# Run a script from the sandbox's own scripts/ copy so ROOT/SCRIPT_DIR is the
# sandbox (harness_run always runs the repo copy, which is right for most
# cases but wrong for the root-relative env migration).
run_sandbox_script() { # DIR SCRIPT [ARGS...]
    local DIR="$1" script="$2"
    shift 2
    CASE_OUT="$(cd "$DIR" && env \
        HOME="$DIR/home" \
        XDG_STATE_HOME="$DIR/home/.local/state" \
        XDG_DATA_HOME="$DIR/home/.local/share" \
        NEURONECTION_STATE_DIR="$DIR/state" \
        DOCKER_FIXTURES="$DIR/fixtures" \
        DOCKER_CALLS="$DIR/calls" \
        CURL_FIXTURES="$DIR/fixtures" \
        CURL_CALLS="$DIR/curl_calls" \
        HEALTH_WAIT_INTERVAL=1 HEALTH_WAIT_ATTEMPTS=2 \
        READY_WAIT_INTERVAL=1 READY_WAIT_ATTEMPTS=2 \
        CURL_MODE="${CURL_MODE:-ok}" PULL_MODE="${PULL_MODE:-ok}" \
        bash "$DIR/scripts/$script" "$@" </dev/null 2>&1)"
    RUN_STATUS=$?
    RUN_CALLS="$(cat "$DIR/calls" 2>/dev/null || true)"
}

product_cases() {

# ── help and usage ───────────────────────────────────────────────────────────
say "${HARNESS_YELLOW}install.sh: --help and unknown flags${HARNESS_NC}"
SB="$(new_sandbox help "$PIN_DIGEST" "$FREE_PORT")"
harness_run "$SB" install.sh --help
assert_eq "--help exits 0" "$RUN_STATUS" "0"
assert_contains "help names --image-tag" "$CASE_OUT" "--image-tag"
assert_contains "help names --http-port" "$CASE_OUT" "--http-port"
assert_contains "help names the exit codes" "$CASE_OUT" "4 port conflict"
assert_not_contains "--help performs no install" "$RUN_CALLS" "up -d"

harness_run "$SB" install.sh --bogus-flag
assert_eq "unknown flag exits 1" "$RUN_STATUS" "1"
assert_contains "unknown flag points at --help" "$CASE_OUT" "try --help"

# ── --help for every bundled script ─────────────────────────────────────────
say "${HARNESS_YELLOW}--help: every bundled script exits 0 with its own header${HARNESS_NC}"
SB="$(new_sandbox help-all "$PIN_DIGEST" "$FREE_PORT")"
while IFS='|' read -r HELP_SCRIPT HELP_HEADER; do
    [ -n "$HELP_SCRIPT" ] || continue
    harness_run "$SB" "$HELP_SCRIPT" --help
    assert_eq "$HELP_SCRIPT --help exits 0" "$RUN_STATUS" "0"
    assert_contains "$HELP_SCRIPT --help prints its own header" "$CASE_OUT" "$HELP_HEADER"
done < <(product_help_specs)

# ── lib-family source order and fallback ─────────────────────────────────────
say "${HARNESS_YELLOW}lib-family.sh: source order and PROJECT_FALLBACK${HARNESS_NC}"
ORDER_OUT="$(
    cd "$CORE" || exit 1
    source "$CORE/scripts/lib-docker.sh" || exit 1
    declare -F take_install_lock >/dev/null || { echo "missing take_install_lock"; exit 1; }
    declare -F env_value >/dev/null || { echo "missing env_value"; exit 1; }
    declare -F run_compose >/dev/null || { echo "missing run_compose"; exit 1; }
    echo "functions-ok"
    echo "fallback=$PROJECT_FALLBACK"
    run_compose() { return 0; }
    echo "resolved=$(resolve_compose_project)"
    PROJECT_FALLBACK="probe-project"
    echo "probe=$(resolve_compose_project)"
)"
assert_contains "sourcing lib-docker.sh defines the family functions" "$ORDER_OUT" "functions-ok"
assert_contains "lib-docker.sh sets PROJECT_FALLBACK for study" "$ORDER_OUT" "fallback=study-assistant"
assert_contains "resolve_compose_project falls back to PROJECT_FALLBACK" "$ORDER_OUT" "resolved=study-assistant"
assert_contains "resolve_compose_project reads PROJECT_FALLBACK, not a literal" "$ORDER_OUT" "probe=probe-project"
if grep -qE 'career-assistant|study-assistant|health-assistant' "$CORE/scripts/lib-family.sh"; then
    bad "lib-family.sh carries no product literal"
else
    ok "lib-family.sh carries no product literal"
fi

say "${HARNESS_YELLOW}install.sh: refuses root${HARNESS_NC}"
TEST_PATH="$HARNESS_WORK/bin-root"
harness_run "$SB" install.sh --env-only
unset TEST_PATH
assert_eq "root exits 1" "$RUN_STATUS" "1"
assert_contains "root refusal names the fix" "$CASE_OUT" "Refusing to run as root"
assert_not_contains "root refusal starts nothing" "$RUN_CALLS" "up -d"

# ── installer.json is the canonical config ────────────────────────────────────
say "${HARNESS_YELLOW}installer.json: canonical contract config${HARNESS_NC}"
if product_installer_assert "$CORE/installer.json" >/dev/null 2>&1; then
    ok "repo installer.json matches the schema shape"
else
    bad "repo installer.json matches the schema shape"
    product_installer_assert "$CORE/installer.json" 2>&1 | sed 's/^/       | /' | head -5
fi

# ── image pin sources ────────────────────────────────────────────────────────
say "${HARNESS_YELLOW}install.sh: image pin sources${HARNESS_NC}"
SB="$(new_sandbox pin-manifest "$PIN_DIGEST" "$FREE_PORT")"
harness_run "$SB" install.sh --env-only
assert_eq "--env-only with manifest exits 0" "$RUN_STATUS" "0"
assert_contains "manifest digest pinned" "$(grep '^STUDY_IMAGE=' "$SB/.env")" "STUDY_IMAGE=$PIN_DIGEST"
assert_not_contains "--env-only pulls nothing" "$RUN_CALLS" " pull"
assert_not_contains "--env-only starts nothing" "$RUN_CALLS" " up -d"
assert_eq ".env is 0600" "$(stat -c %a "$SB/.env")" "600"
if grep -qE 'replace-with-generated|^SA_DB_OWNER_PASSWORD=change-me|^SA_DB_PASSWORD=change-me$' "$SB/.env"; then
    bad "placeholders were replaced by generated secrets"
else
    ok "placeholders were replaced by generated secrets"
fi
SK1="$(grep '^SA_SESSION_KEY=' "$SB/.env" | cut -d= -f2-)"
SK2="$(grep '^SA_REFRESH_KEY=' "$SB/.env" | cut -d= -f2-)"
SK3="$(grep '^SA_DATA_KEY=' "$SB/.env" | cut -d= -f2-)"
if [ "$SK1" != "$SK2" ] && [ "$SK2" != "$SK3" ]; then
    ok "the three key-family secrets are independent"
else
    bad "the three key-family secrets are independent"
fi
assert_not_contains "secrets are not printed" "$CASE_OUT" "$SK1"
assert_not_contains "secrets are not printed (data key)" "$CASE_OUT" "$SK3"

SB="$(new_sandbox pin-keyref "$PIN_DIGEST" "$FREE_PORT")"
harness_run "$SB" install.sh --env-only --image "app=$PIN_DIGEST"
assert_eq "--image KEY=REF (the bootstrap hand-off form) exits 0" "$RUN_STATUS" "0"
assert_contains "KEY=REF pin lands in .env" "$(grep '^STUDY_IMAGE=' "$SB/.env")" "STUDY_IMAGE=$PIN_DIGEST"

SB="$(new_sandbox pin-rogue "$PIN_DIGEST" "$FREE_PORT")"
harness_run "$SB" install.sh --env-only --image "rogue=$PIN_DIGEST"
assert_eq "a foreign image key exits 1" "$RUN_STATUS" "1"
assert_contains "foreign key names imageKeys" "$CASE_OUT" "unknown image key 'rogue'"

SB="$(new_sandbox pin-tag "$PIN_DIGEST" "$FREE_PORT")"
harness_run "$SB" install.sh --env-only --image-tag v0.13.1
assert_eq "--image-tag exits 0" "$RUN_STATUS" "0"
assert_contains "tag resolves via the manifest repo" "$(grep '^STUDY_IMAGE=' "$SB/.env")" "STUDY_IMAGE=ghcr.io/neuronection/study-assistant:0.13.1"

SB="$(new_sandbox pin-env "$PIN_DIGEST" "$FREE_PORT")"
rm "$SB/manifest.json"
CASE_OUT="$(cd "$SB" && STUDY_IMAGE="$PIN_DIGEST" bash "$CORE/scripts/install.sh" --env-only 2>&1)"
assert_eq "STUDY_IMAGE env pins" "$?" "0"
assert_contains "env pin lands in .env" "$(grep '^STUDY_IMAGE=' "$SB/.env")" "STUDY_IMAGE=$PIN_DIGEST"

SB="$(new_sandbox pin-latest "$PIN_DIGEST" "$FREE_PORT")"
harness_run "$SB" install.sh --env-only --image "ghcr.io/neuronection/study-assistant:latest"
assert_eq "operator-typed :latest is refused" "$RUN_STATUS" "1"
assert_contains ":latest refusal cites the rule" "$CASE_OUT" "Refusing the mutable pin"
if [ -f "$SB/.env" ]; then
    bad "refusal happens before .env is written"
else
    ok "refusal happens before .env is written"
fi

SB="$(new_sandbox pin-skew "$PIN_DIGEST" "$FREE_PORT")"
harness_run "$SB" install.sh --env-only --image-tag 0.14.0
assert_eq "tag skewing from the manifest exits 1" "$RUN_STATUS" "1"
assert_contains "skew names the manifest version" "$CASE_OUT" "version 0.13.1"

SB="$(new_sandbox pin-none "$PIN_DIGEST" "$FREE_PORT")"
rm "$SB/manifest.json"
harness_run "$SB" install.sh
assert_eq "no pin exits 1" "$RUN_STATUS" "1"
assert_contains "no pin explains the bundle has no source" "$CASE_OUT" "No image pin"
assert_contains "no pin names the manifest fix" "$CASE_OUT" "release manifest"
if [ -f "$SB/.env" ]; then
    bad "no-pin failure writes no .env"
else
    ok "no-pin failure writes no .env"
fi

harness_run "$SB" install.sh --env-only
assert_eq "--env-only without a pin still writes .env" "$RUN_STATUS" "0"
assert_contains "--env-only warns about the missing pin" "$CASE_OUT" "no image pin"

# ── existing .env and re-run ──────────────────────────────────────────────────
say "${HARNESS_YELLOW}install.sh: existing .env and re-run${HARNESS_NC}"
SB="$(new_sandbox exists "$OLD_PIN" "$FREE_PORT")"
rm "$SB/manifest.json"
seed_env "$SB" "$OLD_PIN" 8091
BEFORE_SHA="$(sha256sum "$SB/.env" | awk '{print $1}')"
harness_run "$SB" install.sh --env-only
assert_eq "existing .env run exits 0" "$RUN_STATUS" "0"
assert_contains "existing .env is announced" "$CASE_OUT" "leaving it untouched"
assert_eq "existing .env is byte-identical" "$(sha256sum "$SB/.env" | awk '{print $1}')" "$BEFORE_SHA"
assert_not_contains "existing .env run starts nothing" "$RUN_CALLS" "up -d"

# root .env is canonical: an existing root .env is used where it is,
# never migrated or overwritten.
SB="$(new_sandbox exists-root "$OLD_PIN" "$FREE_PORT")"
rm "$SB/manifest.json"
cat > "$SB/.env" <<ENV
SA_SESSION_KEY=marker-session-secret-keep-me
SA_REFRESH_KEY=marker-refresh-secret-keep-me
SA_DATA_KEY=marker-data-secret-keep-me
SA_DB_OWNER_PASSWORD=marker-owner-pw
SA_DB_PASSWORD=marker-app-pw
STUDY_IMAGE=$OLD_PIN
HTTP_PORT=$FREE_PORT
ENV
BEFORE_SHA="$(sha256sum "$SB/.env" | awk '{print $1}')"
harness_run "$SB" install.sh --env-only
assert_eq "root .env install exits 0" "$RUN_STATUS" "0"
assert_contains "root .env is kept, not replaced" "$CASE_OUT" "leaving it untouched"
assert_eq "root .env is byte-identical" "$(sha256sum "$SB/.env" | awk '{print $1}')" "$BEFORE_SHA"
if [ -f "$SB/docker/.env" ]; then
    bad "root .env install creates no legacy env"
else
    ok "root .env install creates no legacy env"
fi

SB="$(new_sandbox rerun "$PIN_DIGEST" "$FREE_PORT")"
harness_run "$SB" install.sh --http-port "$FREE_PORT"
assert_eq "first install exits 0" "$RUN_STATUS" "0"
assert_contains "first install recreates nginx after the app" "$RUN_CALLS" "up -d --force-recreate nginx"
assert_contains "health wait passes" "$CASE_OUT" "App is healthy"
assert_contains "health wait hits /api/v1/health" "$CASE_OUT" "/api/v1/health"
assert_contains "summary names the URL" "$CASE_OUT" ":$FREE_PORT"
assert_contains "summary names the image pin" "$CASE_OUT" "$PIN_DIGEST"
assert_contains "first-admin setup note" "$CASE_OUT" "first user becomes the admin"
assert_contains "summary names the readiness endpoint" "$CASE_OUT" "Ready:"
assert_contains "summary links the canonical docs" "$CASE_OUT" "https://neuronection.com/en/docs/study/"
assert_contains "stack starts with study's up_stack --no-build" "$RUN_CALLS" "up -d --no-build"
ENV_SHA="$(sha256sum "$SB/.env" | awk '{print $1}')"
harness_run "$SB" install.sh
assert_eq "re-run exits 0" "$RUN_STATUS" "0"
assert_contains "re-run keeps .env" "$CASE_OUT" "leaving it untouched"
assert_eq "re-run does not rewrite .env" "$(sha256sum "$SB/.env" | awk '{print $1}')" "$ENV_SHA"
assert_contains "re-run still refreshes the stack (study's --no-build pair)" "$RUN_CALLS" "up -d --no-build"
assert_contains "re-run still pulls" "$RUN_CALLS" " pull"

# ── backup archive members ───────────────────────────────────────────────────
say "${HARNESS_YELLOW}backup.sh: archive carries installer.json and env${HARNESS_NC}"
SB="$(new_sandbox backup-archive "$PIN_DIGEST" "$FREE_PORT")"
seed_env "$SB" "$PIN_DIGEST" "$FREE_PORT"
cp "$CORE/scripts/backup.sh" "$SB/scripts/backup.sh"
OUT="$HARNESS_WORK/backup-archive"
run_sandbox_script "$SB" backup.sh "$OUT"
assert_eq "backup run exits 0" "$RUN_STATUS" "0"
ARCHIVE="$(find "$OUT" -maxdepth 1 -name 'study-assistant-*.tar.gz' -print -quit)"
TARLIST="$(tar -tzf "$ARCHIVE" 2>/dev/null)"
assert_contains "archive lists installer.json" "$TARLIST" "./installer.json"
assert_contains "archive lists env" "$TARLIST" "./env"

# ── legacy env migration (contract v2) ───────────────────────────────────────
say "${HARNESS_YELLOW}install.sh: legacy docker/.env migrates to root .env${HARNESS_NC}"
SB="$(new_sandbox migrate-install "$PIN_DIGEST" "$FREE_PORT")"
mkdir -p "$SB/docker"
cat > "$SB/docker/.env" <<ENV
SA_SESSION_KEY=marker-session-secret-keep-me
SA_REFRESH_KEY=marker-refresh-secret-keep-me
SA_DATA_KEY=marker-data-secret-keep-me
SA_DB_OWNER_PASSWORD=marker-owner-pw
SA_DB_PASSWORD=marker-app-pw
STUDY_IMAGE=$PIN_DIGEST
HTTP_PORT=$FREE_PORT
ENV
LEGACY_SHA="$(sha256sum "$SB/docker/.env" | awk '{print $1}')"
run_sandbox_script "$SB" install.sh --env-only
assert_eq "install migration exits 0" "$RUN_STATUS" "0"
assert_contains "install announces the legacy migration" "$CASE_OUT" "$SB/docker/.env to .env"
assert_eq "root .env exists after the migration" "$([ -f "$SB/.env" ] && echo yes)" "yes"
assert_eq "root .env is mode 600" "$(stat -c %a "$SB/.env" 2>/dev/null)" "600"
assert_eq "root .env is byte-identical to the legacy file" "$(sha256sum "$SB/.env" | awk '{print $1}')" "$LEGACY_SHA"
assert_eq "the legacy env is removed after migration" "$([ -e "$SB/docker/.env" ] && echo present || echo absent)" "absent"
assert_contains "install read the migrated legacy port" "$CASE_OUT" ":$FREE_PORT"

say "${HARNESS_YELLOW}update.sh: legacy docker/.env migrates to root .env${HARNESS_NC}"
SB="$(new_sandbox migrate-update "$PIN_DIGEST" "$FREE_PORT")"
mkdir -p "$SB/docker"
cat > "$SB/docker/.env" <<ENV
SA_SESSION_KEY=marker-session-secret-keep-me
SA_REFRESH_KEY=marker-refresh-secret-keep-me
SA_DATA_KEY=marker-data-secret-keep-me
SA_DB_OWNER_PASSWORD=marker-owner-pw
SA_DB_PASSWORD=marker-app-pw
STUDY_IMAGE=$OLD_PIN
HTTP_PORT=$FREE_PORT
ENV
run_sandbox_script "$SB" update.sh
assert_eq "update migration exits 0" "$RUN_STATUS" "0"
assert_contains "update announces the legacy migration" "$CASE_OUT" "$SB/docker/.env to .env"
assert_eq "root .env exists after the upgrade" "$([ -f "$SB/.env" ] && echo yes)" "yes"
assert_eq "upgrade kept the legacy secret" "$(grep -c '^SA_SESSION_KEY=marker-session-secret-keep-me$' "$SB/.env")" "1"
assert_contains "upgrade moved the pin into the migrated root .env" "$(grep '^STUDY_IMAGE=' "$SB/.env")" "STUDY_IMAGE=$PIN_DIGEST"
assert_eq "upgrade removed the legacy env" "$([ -e "$SB/docker/.env" ] && echo present || echo absent)" "absent"

# ── port pre-flight ───────────────────────────────────────────────────────────
say "${HARNESS_YELLOW}install.sh: port pre-flight${HARNESS_NC}"
harness_start_listener "$BUSY_PORT" || bad "could not bind the busy test port"
SB="$(new_sandbox ports-busy "$PIN_DIGEST" "$BUSY_PORT")"
harness_run "$SB" install.sh --http-port "$BUSY_PORT"
assert_eq "busy port exits 4" "$RUN_STATUS" "4"
assert_contains "busy port names the .env knob" "$CASE_OUT" "HTTP_PORT"
assert_contains "busy port names the port" "$CASE_OUT" "$BUSY_PORT"
assert_not_contains "busy port aborts before pulling" "$RUN_CALLS" " pull"
assert_not_contains "busy port aborts before starting" "$RUN_CALLS" " up"

SB="$(new_sandbox ports-ours "$PIN_DIGEST" "$BUSY_PORT")"
printf '%s\tstudy-assistant\n' "$BUSY_PORT" > "$SB/fixtures/port_owners"
harness_run "$SB" install.sh --http-port "$BUSY_PORT"
assert_eq "our own project's port is not a conflict" "$RUN_STATUS" "0"
harness_stop_listeners

harness_start_listener "$BUSY_PORT" || bad "could not bind the busy test port"
SB="$(new_sandbox ports-auto "$PIN_DIGEST" "$BUSY_PORT")"
harness_run "$SB" install.sh --http-port "$BUSY_PORT" --auto-ports
assert_eq "--auto-ports exits 0" "$RUN_STATUS" "0"
assert_contains "--auto-ports reports the move (fixtures needle)" "$CASE_OUT" "written to .env"
AUTO_PORT="$(grep '^HTTP_PORT=' "$SB/.env" | cut -d= -f2)"
if [ -n "$AUTO_PORT" ] && [ "$AUTO_PORT" != "$BUSY_PORT" ]; then
    ok "--auto-ports picked a different port ($AUTO_PORT)"
else
    bad "--auto-ports kept the busy port"
fi
assert_contains "--auto-ports still starts the stack" "$RUN_CALLS" "up -d"

SB="$(new_sandbox ports-skip "$PIN_DIGEST" "$BUSY_PORT")"
harness_run "$SB" install.sh --http-port "$BUSY_PORT" --no-ports
assert_eq "--no-ports skips the conflict check" "$RUN_STATUS" "0"
assert_contains "--no-ports starts the stack" "$RUN_CALLS" "up -d"
harness_stop_listeners

# ── image verification ────────────────────────────────────────────────────────
say "${HARNESS_YELLOW}install.sh: image verification${HARNESS_NC}"
SB="$(new_sandbox assert-bad "$PIN_DIGEST" "$FREE_PORT")"
# render a compose model that disagrees with the manifest pin
python3 - "$SB/fixtures/compose.json" <<'PY'
import json, sys
path = sys.argv[1]
data = json.load(open(path))
bad = "ghcr.io/neuronection/study-assistant@sha256:" + "b" * 64
for name in ("app", "migrate"):
    data["services"][name]["image"] = bad
json.dump(data, open(path, "w"))
PY
harness_run "$SB" install.sh --http-port "$FREE_PORT"
assert_eq "rendered-image mismatch exits 3 (fixtures: manifest-image-compose-assert)" "$RUN_STATUS" "3"
assert_contains "mismatch names both refs" "$CASE_OUT" "Image verification failed"
assert_contains "mismatch cites the manifest" "$CASE_OUT" "release manifest"
assert_not_contains "mismatch aborts before pulling" "$RUN_CALLS" " pull"
assert_not_contains "mismatch aborts before starting" "$RUN_CALLS" " up -d"

# A manifest-sourced mutable pin flows to the render wall (fixtures row
# mutable-compose-ref-refused): exit 3, latest named, nothing pulled/started.
SB="$(new_sandbox mutable-manifest "ghcr.io/neuronection/study-assistant:latest" "$FREE_PORT")"
harness_run "$SB" install.sh --http-port "$FREE_PORT"
assert_eq "manifest :latest pin exits 3 at the render wall" "$RUN_STATUS" "3"
assert_contains "the mutable ref is named" "$CASE_OUT" "latest"
assert_not_contains "mutable manifest aborts before pulling" "$RUN_CALLS" " pull"
assert_not_contains "mutable manifest aborts before starting" "$RUN_CALLS" " up -d"

# ── reset ────────────────────────────────────────────────────────────────────
say "${HARNESS_YELLOW}install.sh: --reset${HARNESS_NC}"
SB="$(new_sandbox reset "$PIN_DIGEST" "$FREE_PORT")"
harness_run "$SB" install.sh --http-port "$FREE_PORT" --reset
assert_eq "--reset without --yes refuses non-interactively" "$RUN_STATUS" "1"
assert_contains "--reset without --yes explains the flag" "$CASE_OUT" "--reset needs --yes"

DOCKER_VOLUME_EXISTS=1
export DOCKER_VOLUME_EXISTS
SB="$(new_sandbox reset-yes "$PIN_DIGEST" "$FREE_PORT")"
harness_run "$SB" install.sh --http-port "$FREE_PORT" --reset --yes
unset DOCKER_VOLUME_EXISTS
assert_eq "--reset --yes exits 0" "$RUN_STATUS" "0"
assert_contains "reset lists the db volume" "$CASE_OUT" "study-assistant_db_data"
assert_contains "reset lists the data volume" "$CASE_OUT" "study-assistant_data"
assert_contains "reset removes the volumes" "$RUN_CALLS" "volume rm"
assert_contains "reset warns about the leftover db volume" "$CASE_OUT" "previous install's database volume"

# ── health-wait failure reporting ────────────────────────────────────────────
say "${HARNESS_YELLOW}install.sh: health-wait failure reporting${HARNESS_NC}"
CURL_MODE=fail
SB="$(new_sandbox wait-fail "$PIN_DIGEST" "$FREE_PORT")"
harness_run "$SB" install.sh --http-port "$FREE_PORT"
assert_eq "failed health wait exits 3" "$RUN_STATUS" "3"
assert_contains "failure names the timeout" "$CASE_OUT" "did not become healthy"
assert_contains "failure prints the compose table" "$CASE_OUT" "Compose services"
assert_contains "failure tails migrate logs" "$CASE_OUT" "Last log lines — migrate"
CURL_MODE=ok

# ── update.sh ────────────────────────────────────────────────────────────────
say "${HARNESS_YELLOW}update.sh: pin bump, rollback pin, no destructive ops${HARNESS_NC}"
SB="$(new_sandbox update-bump "$PIN_DIGEST" "$FREE_PORT")"
seed_env "$SB" "$OLD_PIN" "$FREE_PORT"
harness_run "$SB" update.sh
assert_eq "update with new manifest exits 0" "$RUN_STATUS" "0"
assert_contains "pin moved to the manifest digest" "$(grep '^STUDY_IMAGE=' "$SB/.env")" "STUDY_IMAGE=$PIN_DIGEST"
assert_contains "previous pin kept as a comment" "$(grep '# previous STUDY_IMAGE' "$SB/.env")" "$OLD_PIN"
assert_contains "pin move is reported" "$CASE_OUT" "Image pin will move"
assert_contains "rollback command printed" "$CASE_OUT" "Rollback on failure:"
assert_contains "rollback command names the previous pin" "$CASE_OUT" "--image $OLD_PIN"
assert_contains "update pulls" "$RUN_CALLS" " pull"
assert_contains "update recreates the stack (study's --no-build pair)" "$RUN_CALLS" "up -d --no-build"
assert_contains "update recreates nginx after the app" "$RUN_CALLS" "up -d --force-recreate nginx"
assert_not_contains "update removes no volumes" "$RUN_CALLS" "volume rm"

# A compose model without an nginx service must skip the recreate and still
# succeed (nginx upstream staleness is not a concern for a model without one).
SB="$(new_sandbox update-no-nginx "$PIN_DIGEST" "$FREE_PORT")"
seed_env "$SB" "$OLD_PIN" "$FREE_PORT"
python3 - "$SB/fixtures/compose.json" <<'PY'
import json, sys
path = sys.argv[1]
model = json.load(open(path))
model.get("services", {}).pop("nginx", None)
json.dump(model, open(path, "w"))
PY
harness_run "$SB" update.sh
assert_eq "update without an nginx service exits 0" "$RUN_STATUS" "0"
assert_not_contains "update skips the nginx recreate when absent" "$RUN_CALLS" "force-recreate nginx"

# A failed nginx recreate must abort the update (exit 3) before the health
# wait and the success summary. The fixture docker fails only the
# `up -d --force-recreate nginx` call when DOCKER_FAIL_RECREATE=1.
SB="$(new_sandbox update-nginx-fail "$PIN_DIGEST" "$FREE_PORT")"
seed_env "$SB" "$OLD_PIN" "$FREE_PORT"
DOCKER_FAIL_RECREATE=1
export DOCKER_FAIL_RECREATE
harness_run "$SB" update.sh
unset DOCKER_FAIL_RECREATE
assert_eq "failed nginx recreate exits 3" "$RUN_STATUS" "3"
assert_contains "failure names the nginx recreate" "$CASE_OUT" "could not recreate nginx"
assert_not_contains "failure skips the health wait" "$RUN_CURLS" "/health"
assert_not_contains "failure prints no success summary" "$CASE_OUT" "Update complete."

SB="$(new_sandbox update-keep "$OLD_PIN" "$FREE_PORT")"
rm "$SB/manifest.json"
seed_env "$SB" "$OLD_PIN" "$FREE_PORT"
harness_run "$SB" update.sh
assert_eq "update without a new pin exits 0" "$RUN_STATUS" "0"
assert_contains "current pin kept" "$CASE_OUT" "Keeping the current image pin"
assert_contains "pin unchanged in .env" "$(grep '^STUDY_IMAGE=' "$SB/.env")" "STUDY_IMAGE=$OLD_PIN"

SB="$(new_sandbox update-noenv "$PIN_DIGEST" "$FREE_PORT")"
rm "$SB/manifest.json"
harness_run "$SB" update.sh
assert_eq "update without an env file exits 1" "$RUN_STATUS" "1"
assert_contains "points at install.sh" "$CASE_OUT" "Run scripts/install.sh first"

# Pin-last: a failed /api/v1/health wait exits 3 and leaves .env (and
# the previous pin) untouched, so a re-run offers the same upgrade.
SB="$(new_sandbox update-pin-last "$PIN_DIGEST" "$FREE_PORT")"
seed_env "$SB" "$OLD_PIN" "$FREE_PORT"
BEFORE_ENV_SHA="$(sha256sum "$SB/.env" | awk '{print $1}')"
CURL_MODE=fail
harness_run "$SB" update.sh
CURL_MODE=ok
assert_eq "failed health wait exits 3" "$RUN_STATUS" "3"
assert_eq "failed update leaves .env unchanged (pin-last)" "$(sha256sum "$SB/.env" | awk '{print $1}')" "$BEFORE_ENV_SHA"
assert_contains "failed update keeps the previous pin" "$(grep '^STUDY_IMAGE=' "$SB/.env")" "STUDY_IMAGE=$OLD_PIN"
assert_not_contains "failed update did not write the new pin" "$(grep '^STUDY_IMAGE=' "$SB/.env")" "STUDY_IMAGE=$PIN_DIGEST"

# ── shared update core (plan 231) ────────────────────────────────────────────
say "${HARNESS_YELLOW}update.sh: shared core source order, calls and fail-closed hooks${HARNESS_NC}"
DOCKER_SRC_LINE="$(grep -nE '^[[:space:]]*(\.|source)[[:space:]]+.*lib-docker\.sh' "$CORE/scripts/update.sh" | head -1 | cut -d: -f1)"
UPDATE_SRC_LINE="$(grep -nE '^[[:space:]]*(\.|source)[[:space:]]+.*lib-update\.sh' "$CORE/scripts/update.sh" | head -1 | cut -d: -f1)"
if [ -n "$DOCKER_SRC_LINE" ] && [ -n "$UPDATE_SRC_LINE" ] && [ "$DOCKER_SRC_LINE" -lt "$UPDATE_SRC_LINE" ]; then
    ok "update.sh sources lib-docker.sh before lib-update.sh"
else
    bad "update.sh sources lib-docker.sh before lib-update.sh"
fi
CORE_CALLS="update_parse_flags update_preflight update_load_config update_resolve_pin update_apply_pin_plan update_port_preflight update_verify_images update_pull update_backfill_env update_pre_start update_start update_wait_ready update_persist_pins update_write_state update_summary"
ORDER_OK=1
LAST_LINE=0
for fn in $CORE_CALLS; do
    LINE="$(grep -nE "^${fn}([[:space:]]|$)" "$CORE/scripts/update.sh" | head -1 | cut -d: -f1)"
    if [ -z "$LINE" ] || [ "$LINE" -le "$LAST_LINE" ]; then ORDER_OK=0; break; fi
    LAST_LINE="$LINE"
done
assert_eq "update.sh calls the 15 shared core functions in order" "$ORDER_OK" "1"
# A missing hook must fail closed (exit 1) before any docker/env work. The
# sabotaged copy undefines one hook right before the core parses flags.
SB="$(new_sandbox update-hooks "$PIN_DIGEST" "$FREE_PORT")"
sed 's/^update_parse_flags "\$@"$/unset -f assert_services\nupdate_parse_flags "$@"/' \
    "$CORE/scripts/update.sh" > "$SB/scripts/update-broken.sh"
CASE_OUT="$(cd "$SB" && bash -c 'source scripts/update-broken.sh --help' 2>&1)"
RUN_STATUS=$?
assert_eq "update.sh fails closed when a required hook is missing" "$RUN_STATUS" "1"
assert_contains "the missing hook is named" "$CASE_OUT" "missing required product hook(s): assert_services"

# ── shared install core (plan 231) ──────────────────────────────────────────
say "${HARNESS_YELLOW}install.sh: shared core source order, calls and fail-closed hooks${HARNESS_NC}"
DOCKER_SRC_LINE="$(grep -nE '^[[:space:]]*(\.|source)[[:space:]]+.*lib-docker\.sh' "$CORE/scripts/install.sh" | head -1 | cut -d: -f1)"
INSTALL_SRC_LINE="$(grep -nE '^[[:space:]]*(\.|source)[[:space:]]+.*lib-install\.sh' "$CORE/scripts/install.sh" | head -1 | cut -d: -f1)"
if [ -n "$DOCKER_SRC_LINE" ] && [ -n "$INSTALL_SRC_LINE" ] && [ "$DOCKER_SRC_LINE" -lt "$INSTALL_SRC_LINE" ]; then
    ok "install.sh sources lib-docker.sh before lib-install.sh"
else
    bad "install.sh sources lib-docker.sh before lib-install.sh"
fi
INSTALL_CORE_CALLS="install_parse_flags install_preflight install_load_config install_host_hints install_resolve_pin install_resolve_network install_ensure_env install_persist_runtime install_env_only_exit install_reset install_port_preflight install_verify_images install_pull install_start install_wait_ready install_write_state install_summary"
ORDER_OK=1
LAST_LINE=0
for fn in $INSTALL_CORE_CALLS; do
    LINE="$(grep -nE "^${fn}([[:space:]]|$)" "$CORE/scripts/install.sh" | head -1 | cut -d: -f1)"
    if [ -z "$LINE" ] || [ "$LINE" -le "$LAST_LINE" ]; then ORDER_OK=0; break; fi
    LAST_LINE="$LINE"
done
assert_eq "install.sh calls the 17 shared core functions in order" "$ORDER_OK" "1"
# A missing hook must fail closed (exit 1) before any docker/env work.
SB="$(new_sandbox install-hooks "$PIN_DIGEST" "$FREE_PORT")"
sed 's/^install_parse_flags "\$@"$/unset -f assert_services\ninstall_parse_flags "$@"/' \
    "$CORE/scripts/install.sh" > "$SB/scripts/install-broken.sh"
CASE_OUT="$(cd "$SB" && bash -c 'source scripts/install-broken.sh --help' 2>&1)"
RUN_STATUS=$?
assert_eq "install.sh fails closed when a required hook is missing" "$RUN_STATUS" "1"
assert_contains "the missing hook is named" "$CASE_OUT" "missing required product hook(s): assert_services"

# ── bundle builder (manifest v2 + bundle shape) ──────────────────────────────
say "${HARNESS_YELLOW}build-deploy-bundle.sh: source-free bundle, manifest v2${HARNESS_NC}"
BB="$HARNESS_WORK/bundle-repo"
mkdir -p "$BB/docker" "$BB/scripts"
for f in docker-compose.prod.yml docker-compose.standalone.yml docker-compose.cloud.yml \
    nginx.conf nginx-TLS.conf entrypoint.sh init-db.sh backup-sidecar.sh README.md .env.production.example; do
    cp "$CORE/docker/$f" "$BB/docker/$f"
done
while IFS= read -r f; do
    cp "$CORE/scripts/$f" "$BB/scripts/$f"
done < <(product_bundle_members)
cp "$CORE/scripts/build-deploy-bundle.sh" "$BB/scripts/build-deploy-bundle.sh"
cp "$CORE/installer.json" "$BB/installer.json"
git -C "$BB" init -q
git -C "$BB" add -A
git -C "$BB" -c user.email=selftest@localhost -c user.name=selftest commit -qm "selftest fixture"
BIMAGE="ghcr.io/neuronection/study-assistant@sha256:$(printf 'a%.0s' $(seq 1 64))"
if CASE_OUT="$(cd "$BB" && bash scripts/build-deploy-bundle.sh --version v9.9.9 --image "$BIMAGE" --out-dir dist 2>&1)"; then
    ok "bundle build exits 0"
else
    bad "bundle build exits 0"
    printf '%s\n' "$CASE_OUT" | sed 's/^/       | /' | tail -n 25
fi
assert_contains "manifest is schemaVersion 2" "$(cat "$BB/dist/manifest.json")" '"schemaVersion": 2'
assert_contains "manifest carries contractVersion" "$(cat "$BB/dist/manifest.json")" '"contractVersion": "2"'
assert_contains "manifest carries the passed digest" "$(cat "$BB/dist/manifest.json")" "\"app\": \"$BIMAGE\""
assert_contains "manifest carries the version pair" "$(cat "$BB/dist/manifest.json")" '"version": "9.9.9",'
assert_contains "manifest carries the tag" "$(cat "$BB/dist/manifest.json")" '"tag": "v9.9.9"'
BUNDLE_FILE="$BB/dist/$(product_bundle_prefix)-v9.9.9.tar.gz"
TARLIST="$(tar -tzf "$BUNDLE_FILE")"
assert_contains "bundle ships scripts/install.sh" "$TARLIST" "scripts/install.sh"
assert_contains "bundle ships scripts/update.sh" "$TARLIST" "scripts/update.sh"
assert_contains "bundle ships installer.json" "$TARLIST" "installer.json"
assert_contains "bundle ships backup helpers" "$TARLIST" "scripts/backup.sh"
assert_contains "bundle ships scripts/lib-family.sh" "$TARLIST" "scripts/lib-family.sh"
assert_contains "bundle ships scripts/lib-update.sh (the shared update core)" "$TARLIST" "scripts/lib-update.sh"
assert_contains "bundle ships scripts/lib-install.sh (the shared install core)" "$TARLIST" "scripts/lib-install.sh"
assert_contains "bundle ships docker/init-db.sh (study's first-boot role bootstrap)" "$TARLIST" "docker/init-db.sh"
if printf '%s\n' "$TARLIST" | grep -qE '\.env$'; then
    bad "bundle ships no generated .env"
else
    ok "bundle ships no generated .env"
fi
assert_not_contains "bundle ships no source tree" "$TARLIST" ".py"
MBYTES="$(python3 -c "import json; print(json.load(open('$BB/dist/manifest.json'))['bundle']['bytes'])")"
ACTUAL_BYTES="$(wc -c < "$BUNDLE_FILE" | tr -d ' ')"
assert_eq "manifest bundle.bytes matches" "$MBYTES" "$ACTUAL_BYTES"
MSHA="$(python3 -c "import json; print(json.load(open('$BB/dist/manifest.json'))['bundle']['sha256'])")"
assert_eq "manifest bundle.sha256 matches" "$MSHA" "$(sha256sum "$BUNDLE_FILE" | awk '{print $1}')"
INNER_SHA="$(python3 -c "import json; print(json.load(open('$BB/dist/manifest.json'))['sha256sums']['scripts/install.sh'])")"
EXTRACT="$HARNESS_WORK/bundle-extract" && mkdir -p "$EXTRACT"
tar -xzf "$BUNDLE_FILE" -C "$EXTRACT"
assert_eq "per-file sha256sums are real" "$INNER_SHA" "$(sha256sum "$EXTRACT/scripts/install.sh" | awk '{print $1}')"
if product_installer_assert "$EXTRACT/installer.json" >/dev/null 2>&1; then
    ok "the bundle ships the canonical installer.json"
else
    bad "the bundle ships the canonical installer.json"
    product_installer_assert "$EXTRACT/installer.json" 2>&1 | sed 's/^/       | /' | head -5
fi
VERIFIED="$(cd "$BB/dist" && sha256sum -c SHA256SUMS 2>&1)"
assert_contains "release SHA256SUMS verifies" "$VERIFIED" "OK"

# ── summary ──────────────────────────────────────────────────────────────────

# place_archived_env: writes beside the live file (never over it), mode 600.
say "${HARNESS_YELLOW}place_archived_env: --with-env safety${HARNESS_NC}"
PE="$(mktemp -d)"
mkdir -p "$PE/docker"
printf 'A=1\nB=old\n' > "$PE/.env"
printf 'A=1\nB=new\nC=3\n' > "$PE/env"
( source "$CORE/scripts/lib-docker.sh"; place_archived_env "$PE/env" "$PE" .env ) >/dev/null 2>&1
[ -f "$PE/.env.restored" ] && ok "archived env is written beside the live file" \
  || bad "archived env is written beside the live file"
[ "$(stat -c '%a' "$PE/.env.restored" 2>/dev/null)" = "600" ] \
  && ok "archived env is mode 600" || bad "archived env is mode 600"
grep -qx 'B=old' "$PE/.env" && ok "the live env is not overwritten" \
  || bad "the live env is not overwritten"
grep -qx 'C=3' "$PE/.env.restored" && ok "the archived env is complete" \
  || bad "the archived env is complete"
# An existing <env>.restored is the operator's to inspect: never overwrite it.
rm -f "$PE/.env.restored"
printf 'SENTINEL=keep\n' > "$PE/.env.restored"
if ( source "$CORE/scripts/lib-docker.sh"; place_archived_env "$PE/env" "$PE" .env ) >/dev/null 2>&1; then
  bad "an existing .restored file is refused"
else
  ok "an existing .restored file is refused"
fi
grep -qx 'SENTINEL=keep' "$PE/.env.restored" \
  && ok "the existing .restored file is not overwritten" \
  || bad "the existing .restored file is not overwritten"
# A symlink at <env>.restored must never be followed (no write outside root).
rm -f "$PE/.env.restored"
printf 'SENTINEL=target\n' > "$PE/keep-target"
ln -s "$PE/keep-target" "$PE/.env.restored"
if ( source "$CORE/scripts/lib-docker.sh"; place_archived_env "$PE/env" "$PE" .env ) >/dev/null 2>&1; then
  bad "a symlinked .restored path is refused"
else
  ok "a symlinked .restored path is refused"
fi
grep -qx 'SENTINEL=target' "$PE/keep-target" \
  && ok "the symlink target is never written through" \
  || bad "the symlink target is never written through"
rm -rf "$PE"

# safe_tar_extract: an archive member that escapes the destination is refused
# before anything is written; restore.sh uses this guard on the host.
say "${HARNESS_YELLOW}safe_tar_extract: refuses a ../ member${HARNESS_NC}"
STE="$(mktemp -d)"
mkdir -p "$STE/dest"
python3 - "$STE/escape.tar.gz" <<'PY'
import io
import sys
import tarfile

with tarfile.open(sys.argv[1], "w:gz") as archive:
    payload = b"pwned\n"
    member = tarfile.TarInfo("../escape")
    member.size = len(payload)
    archive.addfile(member, io.BytesIO(payload))
PY
if ( source "$CORE/scripts/lib-docker.sh"; safe_tar_extract "$STE/escape.tar.gz" "$STE/dest" ) >/dev/null 2>&1; then
  bad "safe_tar_extract refuses a ../ member"
else
  ok "safe_tar_extract refuses a ../ member"
fi
[ ! -e "$STE/escape" ] && [ -z "$(ls -A "$STE/dest")" ] \
  && ok "a refused archive writes nothing outside the destination" \
  || bad "a refused archive writes nothing outside the destination"
rm -rf "$STE"

say ""
}

harness_begin
product_cases
harness_end
