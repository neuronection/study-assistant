import argparse
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

FRONTEND_DIR = Path(__file__).resolve().parents[1]

KEYRING_BACKEND = "keyring.backends.null.Keyring"
KEY_PIN_ENV_KEYS = {
    "sa_session_key",
    "sa_refresh_key",
    "sa_data_key",
    "sa_data_key_previous",
}
RATELIMIT_ENV_KEYS = ("SA_RATELIMIT_ENABLED", "SA_RATELIMIT_AI")
SOURCE_FORMAT_ENV_KEYS = ("SA_SOURCE_CODE_ENABLED", "SA_SOURCE_NOTEBOOK_ENABLED")


def _require_under(parent: Path, candidate: Path, label: str) -> None:
    try:
        relative = candidate.relative_to(parent)
    except ValueError:
        raise SystemExit(f"{label} {candidate} must live under {parent}") from None
    if relative == Path("."):
        raise SystemExit(f"{label} {candidate} must be a child of {parent}")


def _lexical_path(candidate: str | Path) -> Path:
    """Normalize a path lexically (no symlink resolution, no filesystem reads)."""
    return Path(os.path.abspath(os.path.expanduser(os.fspath(candidate))))


def _resolve_contained(
    lexical_parent: Path,
    real_parent: Path,
    candidate: str | Path,
    label: str,
) -> Path:
    """Validate containment lexically and by realpath before any path read."""
    raw = Path(os.path.expanduser(os.fspath(candidate)))
    lexical = _lexical_path(raw)
    _require_under(lexical_parent, lexical, label)
    if raw.is_symlink():
        raise SystemExit(
            f"{label} {raw} must live under {real_parent} (symlinks are rejected)"
        )
    resolved = raw.resolve()
    _require_under(real_parent, resolved, label)
    return resolved


def _validate_isolated_env(
    env_file: str,
    data_dir: Path,
    config_dir: Path,
    database_url: str,
) -> None:
    """Fail closed unless the process was launched with an isolated test env."""
    env = os.environ
    if env.get("SA_APP_ENV") != "test":
        raise SystemExit("e2e backend requires SA_APP_ENV=test")
    pinned = sorted(key for key in env if key.lower() in KEY_PIN_ENV_KEYS)
    if pinned:
        raise SystemExit(
            "e2e backend rejects pinned key env vars: " + ", ".join(pinned)
        )
    if env.get("PYTHON_KEYRING_BACKEND") != KEYRING_BACKEND:
        raise SystemExit(
            f"e2e backend requires PYTHON_KEYRING_BACKEND={KEYRING_BACKEND}"
        )

    # Temp-root trust boundary: Python's tempfile.gettempdir() and Node's
    # os.tmpdir() both honor TMPDIR. Playwright always creates a fresh run root
    # under it; standalone invocations must pass a non-empty, contained root.
    tmp_lexical = _lexical_path(tempfile.gettempdir())
    tmp_root = tmp_lexical.resolve()
    run_dir_raw = env.get("E2E_RUN_DIR", "")
    if not run_dir_raw:
        raise SystemExit(
            "e2e backend requires a non-empty E2E_RUN_DIR under the temp root"
        )
    run_dir_path = Path(os.path.expanduser(run_dir_raw))
    run_dir_lexical = _lexical_path(run_dir_path)
    _require_under(tmp_lexical, run_dir_lexical, "E2E_RUN_DIR")
    if run_dir_path.is_symlink():
        raise SystemExit(
            f"E2E_RUN_DIR {run_dir_path} must live under {tmp_root} "
            "(symlinks are rejected)"
        )
    run_root = run_dir_path.resolve()
    _require_under(tmp_root, run_root, "E2E_RUN_DIR")

    configured_config = env.get("SA_CONFIG_DIR", "")
    configured_data = env.get("SA_DATA_DIR", "")
    if not configured_data:
        raise SystemExit(
            "e2e backend requires SA_DATA_DIR to equal --data-dir "
            f"({configured_data!r} != '')"
        )
    data_env_real = _resolve_contained(
        run_dir_lexical, run_root, configured_data, "SA_DATA_DIR"
    )
    if not configured_config:
        raise SystemExit(
            "e2e backend requires SA_CONFIG_DIR to equal --config-dir "
            f"({configured_config!r} != '')"
        )
    config_env_real = _resolve_contained(
        run_dir_lexical, run_root, configured_config, "SA_CONFIG_DIR"
    )
    data_real = _resolve_contained(run_dir_lexical, run_root, data_dir, "--data-dir")
    config_real = _resolve_contained(
        run_dir_lexical, run_root, config_dir, "--config-dir"
    )
    if not env_file:
        raise SystemExit(
            "e2e backend requires an empty SA_ENV_FILE to block .env discovery"
        )
    env_path = _resolve_contained(run_dir_lexical, run_root, env_file, "SA_ENV_FILE")

    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        raise SystemExit("e2e backend requires a sqlite:/// SA_DATABASE_URL")
    if env.get("SA_DATABASE_URL", "") != database_url:
        raise SystemExit("e2e backend requires SA_DATABASE_URL to match --database-url")
    database_file = _resolve_contained(
        run_dir_lexical,
        run_root,
        Path(database_url[len(prefix):]).expanduser(),
        "SA_DATABASE_URL",
    )
    if database_file.parent != data_real:
        raise SystemExit(f"e2e database {database_file} must live in {data_real}")

    # Containment for all four paths is complete; only now touch the paths.
    if not run_root.is_dir():
        raise SystemExit(f"e2e E2E_RUN_DIR does not exist: {run_root}")
    if not data_real.is_dir():
        raise SystemExit(f"e2e data dir does not exist: {data_real}")
    if not config_real.is_dir():
        raise SystemExit(f"e2e config dir does not exist: {config_real}")
    if data_env_real != data_real:
        raise SystemExit(
            "e2e backend requires SA_DATA_DIR to equal --data-dir "
            f"({configured_data!r} != {str(data_real)!r})"
        )
    if config_env_real != config_real:
        raise SystemExit(
            "e2e backend requires SA_CONFIG_DIR to equal --config-dir "
            f"({configured_config!r} != {str(config_real)!r})"
        )
    if not env_path.is_file() or env_path.read_text(encoding="utf-8") != "":
        raise SystemExit(
            "e2e backend requires an empty SA_ENV_FILE to block .env discovery"
        )
    if database_file.exists() or database_file.is_symlink():
        raise SystemExit(
            f"e2e backend requires a fresh SQLite database: {database_file}"
        )


def _sanitize_process_env(
    env_file: str,
    data_dir: Path,
    config_dir: Path,
    database_url: str,
) -> None:
    """Drop inherited SA_* case-insensitively, then re-apply validated values."""
    preserved_ratelimit = {
        key: os.environ[key] for key in RATELIMIT_ENV_KEYS if key in os.environ
    }
    preserved_source_formats = {
        key: os.environ[key] for key in SOURCE_FORMAT_ENV_KEYS if key in os.environ
    }
    for key in list(os.environ):
        lower = key.lower()
        if lower.startswith("sa_") or lower == "python_keyring_backend":
            del os.environ[key]
    os.environ["SA_APP_ENV"] = "test"
    os.environ["SA_ENV_FILE"] = str(Path(env_file).expanduser().resolve())
    os.environ["SA_DATA_DIR"] = str(data_dir.expanduser().resolve())
    os.environ["SA_CONFIG_DIR"] = str(config_dir.expanduser().resolve())
    os.environ["SA_DATABASE_URL"] = database_url
    os.environ["PYTHON_KEYRING_BACKEND"] = KEYRING_BACKEND
    os.environ.update(preserved_ratelimit)
    os.environ.update(preserved_source_formats)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--config-dir", required=True)
    parser.add_argument("--database-url", required=True)
    args = parser.parse_args()

    data_dir_arg = Path(args.data_dir).expanduser()
    config_dir_arg = Path(args.config_dir).expanduser()
    env_file = os.environ.get("SA_ENV_FILE", "")
    _validate_isolated_env(env_file, data_dir_arg, config_dir_arg, args.database_url)
    data_dir = data_dir_arg.resolve()
    config_dir = config_dir_arg.resolve()
    _sanitize_process_env(env_file, data_dir, config_dir, args.database_url)

    import uvicorn
    from app.core.config import Settings
    from app.local import run_migrations
    from app.main import create_app
    from app.storage.db import make_engine

    settings = Settings(
        data_dir=data_dir,
        config_dir=config_dir,
        database_url=args.database_url,
        spa_dist=FRONTEND_DIR / "dist",
        log_level="INFO",
        app_env="test",
    )
    if settings.app_env != "test" or settings.db_url != args.database_url:
        raise SystemExit("e2e backend settings did not resolve to the isolated test database")
    if (
        settings.data_dir.expanduser().resolve() != data_dir
        or settings.config_dir.expanduser().resolve() != config_dir
    ):
        raise SystemExit("e2e backend settings did not keep the isolated dirs")
    if any(
        getattr(settings, field) is not None
        for field in ("session_key", "refresh_key", "data_key", "data_key_previous")
    ):
        raise SystemExit("e2e backend settings must not carry pinned keys")
    engine = make_engine(settings.db_url)
    run_migrations(engine)
    engine.dispose()
    app = create_app(settings)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
