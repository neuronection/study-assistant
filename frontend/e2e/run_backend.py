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


def _require_under(parent: Path, candidate: Path, label: str) -> None:
    try:
        relative = candidate.relative_to(parent)
    except ValueError:
        raise SystemExit(f"{label} {candidate} must live under {parent}") from None
    if relative == Path("."):
        raise SystemExit(f"{label} {candidate} must be a child of {parent}")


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
    env_path = Path(env_file).expanduser()
    if not env_path.is_file() or env_path.read_text(encoding="utf-8") != "":
        raise SystemExit(
            "e2e backend requires an empty SA_ENV_FILE to block .env discovery"
        )
    env_path = env_path.resolve()

    data_real = data_dir.expanduser().resolve()
    config_real = config_dir.expanduser().resolve()
    if not data_real.is_dir():
        raise SystemExit(f"e2e data dir does not exist: {data_real}")
    if not config_real.is_dir():
        raise SystemExit(f"e2e config dir does not exist: {config_real}")

    configured_config = env.get("SA_CONFIG_DIR", "")
    if (
        not configured_config
        or Path(configured_config).expanduser().resolve() != config_real
    ):
        raise SystemExit(
            "e2e backend requires SA_CONFIG_DIR to equal --config-dir "
            f"({configured_config!r} != {str(config_real)!r})"
        )
    configured_data = env.get("SA_DATA_DIR", "")
    if not configured_data or Path(configured_data).expanduser().resolve() != data_real:
        raise SystemExit(
            "e2e backend requires SA_DATA_DIR to equal --data-dir "
            f"({configured_data!r} != {str(data_real)!r})"
        )

    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        raise SystemExit("e2e backend requires a sqlite:/// SA_DATABASE_URL")
    if env.get("SA_DATABASE_URL", "") != database_url:
        raise SystemExit("e2e backend requires SA_DATABASE_URL to match --database-url")
    database_file = Path(database_url[len(prefix):]).expanduser().resolve()
    if database_file.parent != data_real:
        raise SystemExit(f"e2e database {database_file} must live in {data_real}")
    if database_file.exists() or database_file.is_symlink():
        raise SystemExit(
            f"e2e backend requires a fresh SQLite database: {database_file}"
        )

    tmp_root = Path(tempfile.gettempdir()).resolve()
    container = tmp_root
    run_dir = env.get("E2E_RUN_DIR")
    if run_dir:
        run_root = Path(run_dir).expanduser().resolve()
        _require_under(tmp_root, run_root, "E2E_RUN_DIR")
        container = run_root
    for label, path in (
        ("SA_DATA_DIR", data_real),
        ("SA_CONFIG_DIR", config_real),
        ("SA_ENV_FILE", env_path),
        ("SA_DATABASE_URL", database_file),
    ):
        _require_under(container, path, label)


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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--config-dir", required=True)
    parser.add_argument("--database-url", required=True)
    args = parser.parse_args()

    data_dir = Path(args.data_dir).expanduser().resolve()
    config_dir = Path(args.config_dir).expanduser().resolve()
    env_file = os.environ.get("SA_ENV_FILE", "")
    _validate_isolated_env(env_file, data_dir, config_dir, args.database_url)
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
