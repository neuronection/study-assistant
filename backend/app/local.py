"""Local (desktop) profile bootstrap: data dir, env, migrations.

Imported by the `studyassistant` entrypoint — the env defaults must be
set **before** `get_settings()` is first called so plain environment
variables carry the desktop profile into `Settings` (family reference
shape: career-assistant's `app/local.py`; plan 20 Phase 4).

Migrations are an entrypoint/CLI responsibility (D6): `run_migrations()`
is called here for desktop/mcp boots, by the docker `migrate` service
for servers, by `scripts/run-dev.sh` in dev, and by test fixtures —
never by `create_app`.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import MutableMapping
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

ENV_FILE = "env"


class DatabaseVersionError(RuntimeError):
    """The datastore was created by an incompatible (pre-squash) release."""


class BrowserEntrypointError(RuntimeError):
    """A browser/dev entrypoint cannot boot the current desktop profile."""


def configure_browser_entrypoint(
    environ: MutableMapping[str, str] | None = None,
) -> None:
    """Default a fresh browser/dev profile to a loginable desktop mode.

    Browser and shell-less dev entrypoints have no pywebview bridge, so
    an open desktop profile's password-less implicit owner cannot be
    booted there. A fresh profile therefore initializes as authenticated
    (first-user registration/login). Real OS env values still win; an
    existing profile's stored auth_mode is init-only and is checked by the
    read-only `preflight_browser_entrypoint` before any boot mutation.
    """
    env = os.environ if environ is None else environ
    if not env.get("SA_AUTH_MODE"):
        env["SA_AUTH_MODE"] = "authenticated"
    env["SA_BROWSER_ENTRYPOINT"] = "1"


def browser_entrypoint_enabled(environ: MutableMapping[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    return env.get("SA_BROWSER_ENTRYPOINT") == "1"


def ensure_browser_profile_loginable(auth_mode: str) -> None:
    if auth_mode != "open":
        return
    raise BrowserEntrypointError(
        "Browser/dev mode cannot open an existing 'open' desktop profile: "
        "the retired URL shell secret is gone and a browser has no pywebview "
        "bridge to exchange a one-time desktop code. Open the desktop app "
        "(`pnpm app`) to sign in and enable login (Settings → Users → Require "
        "login), or reset a fresh loginable profile with "
        "`python -m studyassistant reset --yes` (or `pnpm webapp --reset`) "
        "and relaunch. Refused before migrations, startup seeds, boot "
        "maintenance or any database/file write; existing data was not modified."
    )


def _fresh_open_profile_error() -> BrowserEntrypointError:
    return BrowserEntrypointError(
        "Browser/dev mode cannot start a fresh 'open' desktop profile "
        "(SA_AUTH_MODE=open): the retired URL shell secret is gone and a "
        "browser has no pywebview bridge to exchange a one-time desktop code. "
        "Use the desktop app (`pnpm app`) for an open desktop profile, or "
        "unset SA_AUTH_MODE / set SA_AUTH_MODE=authenticated to boot the fresh "
        "profile in login/register mode. Refused before migrations, startup "
        "seeds, boot maintenance or any database/file write; no data was created."
    )


def _read_stored_auth_mode(db_url: str) -> str | None:
    """Read `instance_settings.auth_mode` without creating or writing files."""
    if not db_url:
        return None
    try:
        from sqlalchemy.engine import make_url

        parsed = make_url(db_url)
    except Exception:
        return None
    if parsed.get_backend_name() == "sqlite":
        database = parsed.database
        if not database or database == ":memory:":
            return None
        db_path = Path(database)
        try:
            if not db_path.exists() or db_path.stat().st_size == 0:
                return None
        except OSError:
            return None
        import sqlite3

        try:
            sqlite_connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        except sqlite3.DatabaseError:
            return None
        try:
            try:
                row = sqlite_connection.execute(
                    "SELECT value FROM instance_settings WHERE key = 'auth_mode'"
                ).fetchone()
            except sqlite3.DatabaseError:
                return None
            return str(row[0]) if row else None
        finally:
            sqlite_connection.close()
    try:
        from sqlalchemy import create_engine, text

        engine = create_engine(db_url)
        try:
            with engine.connect() as sqlalchemy_connection:
                try:
                    db_row = sqlalchemy_connection.execute(
                        text("SELECT value FROM instance_settings WHERE key = 'auth_mode'")
                    ).first()
                except Exception:
                    sqlalchemy_connection.rollback()
                    return None
                return str(db_row[0]) if db_row else None
        finally:
            engine.dispose()
    except Exception:
        return None


def preflight_browser_entrypoint(
    *,
    settings: Any | None = None,
    environ: MutableMapping[str, str] | None = None,
) -> None:
    """Read-only refusal for browser/dev entrypoints before any boot mutation.

    Runs before migrations, `run_startup_seeds`, boot-integrity writes and
    `initialize_instance`: an existing stored `open` desktop profile and an
    explicit fresh `SA_AUTH_MODE=open` are both refused without creating the
    data directory, migrating, seeding, pruning trash, writing scan/recovery
    files or writing instance settings.
    """
    env = os.environ if environ is None else environ
    if not browser_entrypoint_enabled(env):
        return
    if settings is not None:
        raw_identity = getattr(settings, "identity_mode", "")
        identity = getattr(raw_identity, "value", str(raw_identity)).strip().lower()
        db_url = str(settings.db_url)
        auth_mode_env = str(getattr(settings, "auth_mode", "") or "")
    else:
        raw_identity = env.get("SA_IDENTITY_MODE")
        if raw_identity is None or not raw_identity.strip():
            # `bootstrap_environment` defaults the CLI desktop entrypoints
            # to desktop identity; mirror that without creating directories.
            identity = "desktop"
        else:
            identity = "desktop" if raw_identity.strip().lower() == "desktop" else "server"
        data_dir = default_data_dir(env)
        raw_db_url = env.get("SA_DATABASE_URL")
        db_url = (
            raw_db_url.strip()
            if raw_db_url and raw_db_url.strip()
            else f"sqlite:///{data_dir / 'study.sqlite3'}"
        )
        auth_mode_env = env.get("SA_AUTH_MODE", "") or ""
    if identity != "desktop":
        return
    stored = _read_stored_auth_mode(db_url)
    if stored is not None:
        if stored.strip().lower() == "open":
            ensure_browser_profile_loginable("open")
        return
    if auth_mode_env.strip().lower() == "open":
        raise _fresh_open_profile_error()


def _preflight_cli() -> int:
    configure_browser_entrypoint()
    try:
        preflight_browser_entrypoint()
    except BrowserEntrypointError as error:
        sys.stderr.write(f"\n{error}\n")
        return 2
    return 0


def default_data_dir(environ: MutableMapping[str, str] | None = None) -> Path:
    """Effective data directory (matches Settings.data_dir): `SA_DATA_DIR`
    when set, else the override-aware platform default."""
    from .core.config import resolve_data_dir

    env = os.environ if environ is None else environ
    if env.get("SA_DATA_DIR"):
        return Path(env["SA_DATA_DIR"]).expanduser()
    return resolve_data_dir()


def bootstrap_environment(
    data_dir: Path, environ: MutableMapping[str, str] | None = None
) -> MutableMapping[str, str]:
    """Set desktop defaults via setdefault — real env vars still win."""
    env = os.environ if environ is None else environ
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "blobs").mkdir(exist_ok=True)
    (data_dir / "logs").mkdir(exist_ok=True)

    env.setdefault("SA_DATA_DIR", str(data_dir))
    env.setdefault("SA_DATABASE_URL", f"sqlite:///{data_dir / 'study.sqlite3'}")
    env.setdefault("SA_ENV_FILE", str(data_dir / ENV_FILE))  # optional user overrides
    # Entrypoint half of the instance-mode matrix (identity-auth §4):
    # `python -m studyassistant` is the desktop entrypoint.
    env.setdefault("SA_IDENTITY_MODE", "desktop")
    # Per-instance keys (identity-auth §8) are NOT seeded here: the
    # auth-kit KeyRing persists a generated 0600 auth_keys.json in the
    # config dir (nx_auth.keys.KeyRing.load_for).
    return env


def find_alembic_ini() -> Path:
    """Locate alembic.ini in the checkout or a frozen bundle."""
    candidates = []
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        candidates.append(Path(bundled) / "alembic.ini")
    candidates.append(Path(__file__).resolve().parents[1] / "alembic.ini")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise RuntimeError("alembic.ini not found; cannot run migrations")


def _config() -> Any:
    from alembic.config import Config

    ini = find_alembic_ini()
    config = Config(str(ini))
    config.set_main_option("script_location", str(ini.parent / "alembic"))
    return config


def _known_revisions(config: Any) -> frozenset[str]:
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(config)
    return frozenset(revision.revision for revision in script.walk_revisions())


def known_revisions() -> frozenset[str]:
    """Every revision id in this release's chain (for restore/upgrade guards)."""
    return _known_revisions(_config())


def head_revision() -> str:
    """The single head this release expects."""
    from alembic.script import ScriptDirectory

    head = ScriptDirectory.from_config(_config()).get_current_head()
    if head is None:
        raise RuntimeError("alembic chain has no head")
    return head


def _current_revision(engine: Any | None) -> str | None:
    from sqlalchemy import text

    if engine is not None:
        try:
            with engine.connect() as connection:
                row = connection.execute(text("SELECT version_num FROM alembic_version")).first()
        except Exception:
            return None
        return str(row[0]) if row else None

    from sqlalchemy import create_engine

    from .core.config import get_settings

    created = create_engine(get_settings().db_url)
    try:
        return _current_revision(created)
    except Exception:
        return None
    finally:
        created.dispose()


def _incompatible_message(current: str, head: str) -> str:
    from .core.config import get_settings

    settings = get_settings()
    return (
        "This study database was created by an earlier release and cannot be upgraded.\n"
        f"  datastore revision: {current}\n"
        f"  this release needs: {head}\n\n"
        "The 0.13 schema is a deliberate break: there is no migration path.\n"
        "Your data is still on disk. To start fresh, move the old datastore aside or run\n"
        "  python -m studyassistant reset --all\n"
        "(packaged app: StudyAssistant reset; add --all to remove backups too),\n"
        f"then relaunch. Datastore: {settings.db_path}"
    )


def ensure_compatible_database(engine: Any | None = None) -> None:
    """Refuse a datastore whose stamped revision is not in this chain."""
    config = _config()
    current = _current_revision(engine)
    if current is None:
        return
    known = _known_revisions(config)
    if current not in known:
        raise DatabaseVersionError(_incompatible_message(current, head_revision()))


def run_migrations(engine: Any | None = None) -> None:
    """Apply pending migrations (D6: entrypoint/ops-owned, never `create_app`).

    With `engine`, the upgrade runs connection-scoped against that
    engine's database (restore flows, test fixtures); without, alembic
    resolves the URL from `Settings` (entrypoint boots).
    """
    from alembic import command

    config = _config()
    ensure_compatible_database(engine)
    if engine is not None:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
    else:
        command.upgrade(config, "head")
    logger.info("Migrations applied (%s)", find_alembic_ini())


def migrate_datastore(url: str) -> None:
    """Apply migrations to a specific datastore URL (the deploy/ops path).

    The docker `migrate` mode connects as the owner role (ADR-0064), so it
    hands the owner URL here instead of mutating `Settings`. Same
    connection-scoped path as `run_migrations(engine)` — `app.local` stays
    the single migration home (reference-architecture §4).
    """
    from sqlalchemy import create_engine

    engine = create_engine(url)
    try:
        run_migrations(engine)
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(_preflight_cli())
