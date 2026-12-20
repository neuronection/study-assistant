import hashlib
import os
import socket
import sqlite3
import tempfile
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

# Test boot context (study's equivalent of career's `.env.test`
# APP_ENV=test): the family boot guards (nx_auth.boot) otherwise assume
# production and demand pinned keys. Forced — tests must be hermetic;
# the boot-guard cases override per-Settings.
os.environ["SA_APP_ENV"] = "test"
# Chat tests poll /chat/sessions/{id}/messages at ~20 Hz while a turn runs.
# That path rides the per-minute AI bucket (default 30/min), so under
# full-suite load a wait can exceed it and turn an otherwise-fine poll into
# 429s (the turn itself is healthy). The suite tests chat behavior, not the
# AI bucket; the dedicated rate-limit tests build Settings with explicit
# ceilings. Keep the AI bucket off for the suite by default.
os.environ.setdefault("SA_RATELIMIT_AI", "0")
# Hermetic §8 key resolution: the at-rest cipher resolves its KeyRing
# through `get_settings()`, so without an explicit config dir the suite
# would read (or first-run generate!) `auth_keys.json` in the real user
# config dir. Every Settings-built-from-env points here instead;
# fixtures that pass an explicit tmp config_dir override it. Pair it with an
# isolated data dir: MAC keys are fail-closed when an existing sealed value
# cannot be opened under the current runtime key, so a previous run's real
# `~/.local/share/StudyAssistant/secrets.json` must never leak into a test.
os.environ.setdefault("SA_CONFIG_DIR", tempfile.mkdtemp(prefix="sa-test-config-"))
os.environ.setdefault("SA_DATA_DIR", tempfile.mkdtemp(prefix="sa-test-data-"))
# T3 stdio launches are allowlisted (plan 37 6.3); tests use common
# interpreter names so the hermetic MCP fixtures can spawn.
os.environ.setdefault("SA_MCP_STDIO_ALLOWED_COMMANDS", "python,python3,node,uvx,npx")

import fastapi.testclient as fastapi_testclient
import keyring
import pytest
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from filelock import FileLock
from keyring.backend import KeyringBackend
from nx_auth.instance import IdentityMode
from nx_auth.passwords import hash_password
from nx_auth.tokens import AuthMode, TokenKind, mint_token
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from starlette.testclient import WebSocketTestSession

import app.main as app_main
from alembic import command
from app.auth.stores import StudyUserStore
from app.core.config import Settings
from app.main import create_app
from app.storage.db import make_engine, make_session_factory


class TestKeyring(KeyringBackend):
    priority = 99

    def __init__(self) -> None:
        self._store: dict[tuple[str, str], str] = {}

    def set_password(self, service: str, username: str, password: str) -> None:
        self._store[(service, username)] = password

    def get_password(self, service: str, username: str) -> str | None:
        return self._store.get((service, username))

    def delete_password(self, service: str, username: str) -> None:
        self._store.pop((service, username), None)


keyring.set_keyring(TestKeyring())


@pytest.fixture(scope="session", autouse=True)
def _structlog_to_stdlib() -> None:
    import logging

    import structlog

    structlog.configure(
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.KeyValueRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING),
        cache_logger_on_first_use=True,
    )


@pytest.fixture(autouse=True)
def _reset_native_tools_degradation() -> Iterator[None]:
    from app.ai.chat_models import _NATIVE_TOOLS_DEGRADED

    _NATIVE_TOOLS_DEGRADED.clear()
    yield
    _NATIVE_TOOLS_DEGRADED.clear()


@pytest.fixture(autouse=True)
def _fresh_atrest_key_material() -> Iterator[None]:
    """Per-test at-rest key resolution (tests pin/rotate keys between
    cases; the underlying auth_keys.json in the scratch config dir is
    shared per process, so untouched tests see one stable key).

    Also restores the test keyring on both sides of every test: deployment
    tests re-resolve the keyring library to the null backend and a worker
    would otherwise keep that null backend for later tests."""
    from app.core import keys
    from app.core import secrets as app_secrets
    from app.services.platform import evidence as evidence_service

    keyring.set_keyring(TestKeyring())
    keys.reset_keyring_cache()
    app_secrets.reset_secret_caches()
    evidence_service.reset_request_mac_key_cache()
    yield
    keyring.set_keyring(TestKeyring())
    keys.reset_keyring_cache()
    app_secrets.reset_secret_caches()
    evidence_service.reset_request_mac_key_cache()


def uid(n: int) -> str:
    """Deterministic UUID-shaped id for synthetic fixtures: `uid(1)`."""
    return f"{n:032x}"


def dashed_uid(n: int) -> str:
    """Canonical dashed UUID for id-format-sensitive fixtures."""
    if n == 0:
        raise ValueError("dashed_uid must be non-nil")
    value = str(uuid.UUID(int=n))
    assert str(uuid.UUID(value)) == value
    return value


def _block_network() -> None:
    def _deny(*args: object, **kwargs: object) -> None:
        raise AssertionError("network access during tests is forbidden — inject an httpx transport")

    socket.socket.connect = _deny  # type: ignore[method-assign]
    socket.socket.connect_ex = _deny  # type: ignore[method-assign, assignment]
    socket.create_connection = _deny  # type: ignore[assignment]


@pytest.fixture(autouse=True, scope="session")
def _no_network() -> None:
    # Explicit, opt-in escape hatch for the env-gated object-storage smoke
    # (plan 55 P1). Every ordinary run still hard-blocks connects; the smoke
    # sets SA_TEST_ALLOW_NETWORK=1 and must also provide SA_TEST_S3_*.
    if os.environ.get("SA_TEST_ALLOW_NETWORK") == "1":
        return
    _block_network()


@pytest.fixture(autouse=True)
def _hermetic_fetch_resolver(monkeypatch: pytest.MonkeyPatch) -> None:
    """``perform_fetch``'s guard resolver never touches DNS in tests.

    The production path resolves before it connects (plan 37 §8 / 4.8);
    the suite pins that lookup to a public TEST-NET-free address unless a
    test passes ``resolver=`` itself. ``socket.getaddrinfo`` is not covered
    by ``_no_network`` (it only blocks connects), so without this a test
    would silently resolve on the wire.
    """
    from app.extensions.search import polite_fetch

    monkeypatch.setattr(polite_fetch, "system_resolver", lambda host: ["93.184.216.34"])


def _schema_fingerprint() -> str:
    """Content hash of everything that decides the migrated schema.

    The template cache is keyed on this hash, so a schema change can never
    be silently tested against an old template (the pre-squash "delete
    /tmp/pytest-of-*/migrated_template.db" ritual). Revisions decide the
    built shape; the models and the shared metadata/vocab declarations
    decide whether a revision is still model-first.
    """
    backend = Path(__file__).resolve().parents[1]
    paths = [
        *sorted((backend / "alembic" / "versions").glob("*.py")),
        *sorted((backend / "app" / "domain" / "models").glob("*.py")),
        backend / "app" / "core" / "vocab.py",
        backend / "app" / "domain" / "schema_contract.py",
        backend / "app" / "storage" / "db.py",
    ]
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


@pytest.fixture(scope="session")
def migrated_db_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    template = (
        tmp_path_factory.getbasetemp().parent / f"migrated_template_{_schema_fingerprint()}.db"
    )
    with FileLock(f"{template}.lock"):
        if not template.exists():
            # Build on a staging path and publish atomically: a reader must
            # never observe the template mid-migration (that produces
            # "no such table" copies), and the WAL is checkpointed so the
            # published file is complete on its own.
            staging = template.with_suffix(".building")
            alembic_cfg = Config("alembic.ini")
            alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{staging}")
            command.upgrade(alembic_cfg, "head")
            with sqlite3.connect(staging) as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            os.replace(staging, template)
    return template


def _clone_template(template: Path, database: str | Path) -> None:
    """Consistent snapshot of the migrated template (SQLite backup API).

    `shutil.copyfile` copies the main file only and truncates a WAL'd
    template — the backup API serializes page-by-page into the target.
    """
    src = sqlite3.connect(f"file:{template}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(str(database))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


@pytest.fixture(autouse=True)
def _fresh_test_db(migrated_db_template: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every app gets a migrated database (D6: `create_app` never migrates).

    SQLite: clone the migrated template when the DB file is missing (the
    old fast path). Other dialects: migrate the engine's database with a
    connection-scoped `alembic upgrade head` — parity with the pre-split
    behavior (PG tests that pre-migrate scratch DBs see a no-op).
    """
    real_make_engine = app_main.make_engine  # type: ignore[attr-defined]

    def make_engine_migrated(url: str) -> Engine:
        engine = real_make_engine(url)
        database = engine.url.database
        if engine.dialect.name == "sqlite" and database and not Path(database).exists():
            _clone_template(migrated_db_template, Path(database))
        elif engine.dialect.name != "sqlite":
            from app.local import run_migrations

            run_migrations(engine)
        return engine

    monkeypatch.setattr(app_main, "make_engine", make_engine_migrated)


@lru_cache(maxsize=1)
def _fixture_password_hash() -> str:
    """One bcrypt round per test session, not one per test."""
    return hash_password("fixture-password-study")


def mint_session(
    app: FastAPI,
    email: str = "session@study.local",
    *,
    is_admin: bool = True,
    family: bool = False,
) -> tuple[str, str, str]:
    """(cookie_header, csrf, profile_id) for an app — creates the fixture
    user directly (no HTTP register, one cached bcrypt hash); user creation
    auto-provisions the Default profile (§6).

    ``family=True`` creates a real session family so a step-up proof can
    bind to it (the password mechanism fails closed without `fid`); the
    authed test client opts in. The default keeps the pre-step-up session
    shape, so suites that swap the database file (backup restore) are not
    racing an extra session write.
    """
    import secrets

    from nx_auth.cookies import cookie_names

    from app.domain.models import AuthSession
    from app.services.platform.profiles import get_or_create_default

    factory = app.state.session_factory
    users = StudyUserStore(factory)
    user = users.get_by_email(email) or users.create(
        email=email, password_hash=_fixture_password_hash(), is_admin=is_admin
    )
    with factory() as session:
        profile_id = str(get_or_create_default(session, user.id).id)
        family_id: str | None = None
        if family:
            now = datetime.now(UTC)
            row = AuthSession(
                user_id=user.id,
                refresh_jti_hash=secrets.token_hex(32),
                expires_at=now + timedelta(days=1),
                absolute_expires_at=now + timedelta(days=7),
            )
            session.add(row)
            session.commit()
            family_id = str(row.id)
    kit = app.state.auth
    token = mint_token(
        kit.ring,
        kit.config,
        kind=TokenKind.SESSION,
        sub=user.id,
        ver=user.token_version,
        auth_mode=AuthMode.PASSWORD,
        family_id=family_id,
    )
    csrf = secrets.token_urlsafe(32)
    access_name = cookie_names(kit.config).access
    return f"{access_name}={token}; {cookie_names(kit.config).csrf}={csrf}", csrf, profile_id


def mint_binding_token(
    app: FastAPI,
    *,
    profile_id: str,
    client_id: str = "test-harness",
    client_kind: str = "harness",
    scopes: list[str] | None = None,
    allowed_course_ids: list[str] | None = None,
    allowed_node_ids: list[str] | None = None,
    stage_enabled: bool = False,
) -> tuple[str, str]:
    """Create a paired local binding via the service and return ``(token, id)``."""
    from app.domain.models import Profile
    from app.services.mcp import bindings as binding_service

    with app.state.session_factory() as session:
        profile = session.get(Profile, profile_id)
        assert profile is not None
        _row, code = binding_service.pair_client(
            session,
            user_id=profile.user_id,
            profile_id=profile_id,
            client_id=client_id,
            client_kind=client_kind,
            scopes=scopes or ["study.read"],
            allowed_course_ids=allowed_course_ids,
            allowed_node_ids=allowed_node_ids,
            stage_enabled=stage_enabled,
        )
        binding, token = binding_service.exchange_pairing_code(
            session,
            code=code,
            client_id=client_id,
            client_kind=client_kind,
            stage_enabled=stage_enabled,
        )
        session.commit()
        return token, str(binding.id)


def grant_step_up(app: FastAPI, cookie_header: str, actions: Sequence[str]) -> None:
    """Register proofs directly in the SQL store (no bcrypt round per test).

    `cookie_header` must be a family-bound session minted by `mint_session`
    (the default). Tests that exercise the challenge itself use a client
    without this helper.
    """
    import jwt
    from nx_auth.cookies import cookie_names
    from nx_auth.stepup import StepUpAction

    kit = app.state.auth
    access_name = cookie_names(kit.config).access
    token = next(
        part.split("=", 1)[1]
        for part in cookie_header.split("; ")
        if part.startswith(f"{access_name}=")
    )
    family_id = str(jwt.decode(token, options={"verify_signature": False})["fid"])
    now = datetime.now(UTC)
    for action in actions:
        kit.step_up_store.register(
            family_id=family_id,
            action=StepUpAction(action),
            methods=("password",),
            issued_at=now,
            expires_at=now + timedelta(minutes=10),
        )


class _ReentrantTestClient(TestClient):
    """TestClient whose lifespan is entered once per instance.

    Every conftest fixture already yields an *entered* client, but many tests
    also wrap it in ``with client:``. Stock Starlette overwrites
    ``self.exit_stack`` on re-entry: the inner exit closes the inner portal and
    lifespan, while the outer stack (portal + lifespan + checkpointer) is
    dropped and only later GC-closed — taking the event loop down under a live
    aiosqlite worker. Re-entering an entered client is therefore a no-op; the
    fixture that entered it owns the one shutdown.
    """

    _entered: bool = False

    def __enter__(self) -> "_ReentrantTestClient":
        if self._entered:
            return self
        try:
            super().__enter__()
        except BaseException:
            self._entered = False
            raise
        self._entered = True
        return self

    def __exit__(self, *args: Any) -> None:
        if not self._entered:
            return None
        self._entered = False
        super().__exit__(*args)


class AuthedTestClient(_ReentrantTestClient):
    """Session-injecting TestClient (S4b enforcement needs a cookie on
    every /api request; ~90 test files build clients via helpers).

    - `__init__` mints a session into the default headers unless the
      caller passes an explicit Cookie (anonymous/instance tests do);
    - WebSocket handshakes carry the same cookie (browsers cannot set
      WS headers — this mirrors how the SPA connects);
    - unauthenticated flows use `AnonymousTestClient` / `raw_client`.
    """

    session_cookie: str = ""

    def __init__(self, app: Any, **kwargs: Any) -> None:
        headers: dict[str, str] = dict(kwargs.pop("headers", None) or {})
        if (
            isinstance(app, FastAPI)
            and getattr(app.state, "auth", None) is not None
            and "Cookie" not in headers
        ):
            cookie, csrf, profile_id = mint_session(app, family=True)
            headers.setdefault("Cookie", cookie)
            headers.setdefault("X-CSRF-Token", csrf)
            headers.setdefault("X-Profile-Id", profile_id)
            self.session_cookie = cookie
        super().__init__(app, headers=headers, **kwargs)
        if self.session_cookie:
            # The default client is an admin already past re-authentication
            # for the two configuration surfaces study gates. Tests proving
            # the challenge use a proof-less client (raw_client/login).
            grant_step_up(app, self.session_cookie, ("ai_config", "persona_admin"))

    def websocket_connect(
        self, url: str, subprotocols: Sequence[str] | None = None, **kwargs: Any
    ) -> WebSocketTestSession:
        explicit = dict(kwargs.pop("headers", None) or {})
        if self.session_cookie and "Cookie" not in explicit:
            explicit["Cookie"] = self.session_cookie
        kwargs["headers"] = explicit
        return super().websocket_connect(url, subprotocols=subprotocols, **kwargs)


# conftest imports first: every test module's `from fastapi.testclient
# import TestClient` binds the re-entrant authorizing class. conftest's own
# anonymous alias is the same re-entrant client without session injection.
AnonymousTestClient = _ReentrantTestClient
fastapi_testclient.TestClient = AuthedTestClient  # type: ignore[misc, assignment]


TEST_SETUP_TOKEN = "test-setup-token"


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path,
        config_dir=tmp_path / "config",
        spa_dist=tmp_path / "no-spa",
        log_level="WARNING",
        app_env="test",
        # Plan 258: configured public origin for refresh Origin validation.
        public_url="http://testserver",
        # The suite creates extra accounts through /auth/register after the
        # first admin exists; production defaults to closed-after-setup
        # (plan 88a §4.3) and has its own test_bootstrap.py coverage.
        registration_closed_after_setup=False,
        # A fresh server instance now needs a one-time setup token for the
        # first claim (security fix B1). raw_client sends it below.
        setup_token=TEST_SETUP_TOKEN,
        setup_token_expires_at=datetime.now(UTC) + timedelta(days=1),
    )


@pytest.fixture
def raw_client(tmp_path: Path) -> Iterator[TestClient]:
    """Anonymous client — for auth-flow tests that must observe
    first-user-admin and unauthenticated states."""
    app = create_app(_settings(tmp_path))
    with AnonymousTestClient(app, headers={"X-Setup-Token": TEST_SETUP_TOKEN}) as test_client:
        yield test_client


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    """Auto-authorized client (session minted by AuthedTestClient)."""
    app = create_app(_settings(tmp_path))
    with AuthedTestClient(app) as authorized:
        yield authorized


@pytest.fixture
def desktop_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    # SA_SHELL=1 = the shell.py attachment flag; without it create_app
    # leaves the §11 gate unarmed (shell-less desktop dev, ADR-0023).
    monkeypatch.setenv("SA_SHELL", "1")
    settings = Settings(
        data_dir=tmp_path,
        config_dir=tmp_path / "config",
        spa_dist=tmp_path / "no-spa",
        log_level="WARNING",
        app_env="test",
        identity_mode=IdentityMode.DESKTOP,
        shell_secret="test-shell-secret",
    )
    app = create_app(settings)
    with AuthedTestClient(app) as desktop:
        kit = app.state.auth
        shell = kit.shell_bootstrap.shell_token_value
        marker = kit.shell_bootstrap.marker_token_value
        desktop_any: Any = desktop
        desktop.headers["Cookie"] = (
            f"{desktop_any.session_cookie}; sa_shell={shell}; sa_desktop_csp={marker}"
        )
        yield desktop


@pytest.fixture
def db_session(tmp_path: Path, migrated_db_template: Path) -> Iterator[Session]:
    db_path = tmp_path / "study.sqlite3"
    # Share the app's database (same data_dir file) — clone only when no
    # app has created it yet. Overwriting a live DB was always wrong: it
    # only ever "worked" because shutil.copyfile left the app's WAL
    # sidecar behind, which replayed the clobbered rows back in.
    if not db_path.exists():
        _clone_template(migrated_db_template, db_path)
    engine = make_engine(db_path)
    factory = make_session_factory(engine)
    with factory() as session:
        yield session
    engine.dispose()


@pytest.fixture
def owner(db_session: Session) -> Any:
    """A user row for direct-ORM tests (profiles FK to users — §5)."""
    from uuid import uuid4

    from app.domain.models import User

    row = User(id=str(uuid4()), email="owner@test.local", password_hash=None)
    db_session.add(row)
    db_session.commit()
    return row


@pytest.fixture
def profile_id(client: TestClient) -> str:
    """The fixture user's auto-provisioned Default profile id (§6) —
    use this instead of hardcoded ids when seeding rows directly."""
    listed = client.get("/api/v1/profiles")
    assert listed.status_code == 200, listed.text
    profiles = listed.json()
    assert profiles, "the fixture user must have an auto-provisioned profile"
    return str(profiles[0]["id"])
