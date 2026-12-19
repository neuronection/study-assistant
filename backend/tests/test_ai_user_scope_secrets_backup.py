"""Personal credential cleanup and backup/restore fail-closed rules."""

from __future__ import annotations

import io
import sqlite3
import subprocess
import tempfile
import zipfile
from pathlib import Path

import pytest
from conftest import AnonymousTestClient, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.ai.providers import RemoteModel
from app.auth.stores import StudyUserStore
from app.core import secrets as app_secrets
from app.domain.models import Profile, Provider, User
from app.services.platform.backup import DB_NAME, MANIFEST_NAME, read_archive

FAKE_MODELS = [
    RemoteModel(external_id="gpt-6.1-sol", caps=("text", "vision", "tools")),
]


@pytest.fixture(autouse=True)
def fake_remote(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.ai.providers import setup as setup_module

    monkeypatch.setattr(
        setup_module,
        "fetch_remote_models",
        lambda provider_type, base_url, api_key, transport=None: list(FAKE_MODELS),
    )


def plain_client(app: FastAPI, email: str) -> TestClient:
    cookie, csrf, profile = mint_session(app, email=email, is_admin=False)
    return AnonymousTestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
    )


def setup_personal(client: TestClient, key: str) -> tuple[str, str]:
    response = client.post("/api/v1/me/ai/providers/openai/setup", json={"api_key": key})
    assert response.status_code == 200, response.text
    app = client.app
    assert isinstance(app, FastAPI)
    provider_id = response.json()["provider"]["id"]
    with app.state.session_factory() as session:
        row = session.get(Provider, provider_id)
        assert row is not None
        return provider_id, row.keyring_ref


def test_provider_delete_secret_cleanup_after_commit_and_failure_logging(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    owner = plain_client(app, "secret-owner@study.local")
    provider_id, ref = setup_personal(owner, "sk-delete-me-secret")
    assert app_secrets.get_secret(ref) == "sk-delete-me-secret"

    # A rolled-back transaction keeps the secret (cleanup runs only after
    # the DB commit).
    with app.state.session_factory() as session:
        provider = session.get(Provider, provider_id)
        assert provider is not None
        from app.ai.providers import ProvidersService

        service = ProvidersService(session)
        # Wrong-owner delete is rejected.
        assert service.delete(provider_id, scope="system") is False
        assert service.delete(provider_id, scope="user", user_id=str(provider.user_id))
        session.rollback()
    assert app_secrets.get_secret(ref) == "sk-delete-me-secret"

    # Delete via API commits then removes the secret; keyring delete failure
    # is swallowed and logged without secret material.
    from app.ai import scope as scope_module

    original_delete = scope_module.secrets.delete_secret

    def failing_delete(ref_value: str) -> None:
        raise RuntimeError("keyring unavailable")

    monkeypatch.setattr(scope_module.secrets, "delete_secret", failing_delete)
    deleted = owner.delete(f"/api/v1/me/ai/providers/{provider_id}")
    assert deleted.status_code == 204
    # Secret remains because deletion failed, but the failure never leaked.
    assert app_secrets.get_secret(ref) == "sk-delete-me-secret"
    monkeypatch.setattr(scope_module.secrets, "delete_secret", original_delete)
    with app.state.session_factory() as session:
        assert session.get(Provider, provider_id) is None
    app_secrets.delete_secret(ref)
    assert app_secrets.get_secret(ref) is None

    # Successful API delete and direct service commit both remove the secret
    # after the DB transaction commits.
    provider_id2, ref2 = setup_personal(owner, "sk-delete-success")
    deleted2 = owner.delete(f"/api/v1/me/ai/providers/{provider_id2}")
    assert deleted2.status_code == 204
    assert app_secrets.get_secret(ref2) is None

    provider_id3, ref3 = setup_personal(owner, "sk-delete-commit")
    with app.state.session_factory() as session:
        from app.ai.providers import ProvidersService
        from app.domain.models import User as UserRow

        user_id = session.scalars(
            select(UserRow.id).where(UserRow.email == "secret-owner@study.local")
        ).one()
        service = ProvidersService(session)
        assert service.delete(provider_id3, scope="user", user_id=str(user_id))
        assert app_secrets.get_secret(ref3) == "sk-delete-commit"
        session.commit()
    assert app_secrets.get_secret(ref3) is None


def test_user_delete_removes_personal_secrets_profile_delete_does_not(
    client: TestClient,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    owner = plain_client(app, "user-erase@study.local")
    provider_id, ref = setup_personal(owner, "sk-erase-user-secret")
    with app.state.session_factory() as session:
        user = session.scalars(select(User).where(User.email == "user-erase@study.local")).one()
        user_id = user.id
        session.add(Profile(user_id=user_id, name="Extra profile", is_default=False))
        session.commit()
        profiles = list(session.scalars(select(Profile).where(Profile.user_id == user_id)))
        # Delete a profile row directly: personal resources are account-level.
        extra = next(profile for profile in profiles if profile.name == "Extra profile")
        session.delete(extra)
        session.commit()
    assert app_secrets.get_secret(ref) == "sk-erase-user-secret"
    StudyUserStore(app.state.session_factory).delete(user_id)
    assert app_secrets.get_secret(ref) is None
    with app.state.session_factory() as session:
        assert session.get(Provider, provider_id) is None


def test_backup_excludes_secrets_and_restore_fails_closed_when_missing_or_forged(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    owner = plain_client(app, "backup-owner@study.local")
    provider_id, ref = setup_personal(owner, "sk-backup-secret-value")
    exported = client.get("/api/v1/backup/export")
    assert exported.status_code == 200, exported.text
    package = exported.content
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        names = archive.namelist()
        assert MANIFEST_NAME in names and DB_NAME in names
        assert not any("secret" in name.lower() for name in names)
        for name in names:
            assert b"sk-backup-secret-value" not in archive.read(name)

    # Missing credential on the host: restore fails closed.
    app_secrets.delete_secret(ref)
    missing = client.post(
        "/api/v1/backup/restore",
        files={"file": ("backup.zip", package, "application/zip")},
    )
    assert missing.status_code == 422, missing.text
    assert "credential" in missing.text.lower()
    # The live DB was untouched (provider still present).
    with app.state.session_factory() as session:
        assert session.get(Provider, provider_id) is not None

    # Restore is allowed once the credential is present again, and it
    # invalidates the decision-resolution cache.
    app_secrets.set_secret(ref, "sk-backup-secret-value")
    from app.ai import decide as decide_module

    cleared: list[int] = []
    monkeypatch.setattr(decide_module, "clear_decision_resolution_cache", lambda: cleared.append(1))
    ok = client.post(
        "/api/v1/backup/restore",
        files={"file": ("backup.zip", package, "application/zip")},
    )
    assert ok.status_code == 200, ok.text
    assert cleared
    # Restore swaps the database; mint a fresh admin session before continuing.
    cookie, csrf, profile = mint_session(app, "session@study.local", is_admin=True)
    client.headers["Cookie"] = cookie
    client.headers["X-CSRF-Token"] = csrf
    client.headers["X-Profile-Id"] = profile

    # Forge the keyring reference inside the archive database: fail closed.
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    database = read_archive(package)[0].data
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as handle:
        handle.write(database)
        db_path = Path(handle.name)
    try:
        raw = sqlite3.connect(db_path)
        raw.execute(
            "UPDATE providers SET keyring_ref = ? WHERE id = ?",
            ("user:foreign-account:provider:wrong", provider_id.replace("-", "")),
        )
        raw.commit()
        raw.close()
        forged_db = db_path.read_bytes()
    finally:
        db_path.unlink(missing_ok=True)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, forged_db if name == DB_NAME else data)
    forged = client.post(
        "/api/v1/backup/restore",
        files={"file": ("forged.zip", buffer.getvalue(), "application/zip")},
    )
    assert forged.status_code == 422, forged.text
    assert "credential" in forged.text.lower() or "provider" in forged.text.lower()
    with app.state.session_factory() as session:
        row = session.get(Provider, provider_id)
        assert row is not None
        assert row.keyring_ref == ref


def test_pg_restore_copy_parser_validates_provider_rows_without_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from app.api import backup as backup_api
    from app.services.platform.backup import BackupError

    user_id = "00000000-0000-0000-0000-000000000001"
    provider_id = "00000000-0000-0000-0000-000000000002"
    keyring_ref = f"user:{user_id}:provider:{provider_id}"
    output = (
        "SET statement_timeout = 0;\n"
        "COPY public.users (id, email) FROM stdin;\n"
        f"{user_id}\towner@example.test\n"
        "\\.\n"
        "COPY public.providers (id, scope, user_id, keyring_ref, is_local, base_url) FROM stdin;\n"
        f"{provider_id}\tuser\t{user_id}\t{keyring_ref}\tt\thttps://local.example.test/v1\n"
        "\\.\n"
    ).encode()
    calls: list[list[str]] = []

    def fake_run(args: list[str], **kwargs: object) -> SimpleNamespace:
        calls.append(list(args))
        return SimpleNamespace(returncode=0, stdout=output)

    monkeypatch.setattr(subprocess, "run", fake_run)
    backup_api._validate_restored_provider_refs_pg(b"dump")
    assert calls and "--data-only" in calls[0]
    assert "--file=-" in calls[0]

    assert backup_api._unescape_pg_copy(r"a\tb\n\101") == "a\tb\nA"
    assert backup_api._unescape_pg_copy(r"\N") is None
    assert backup_api._unescape_pg_copy(r"\\") == "\\"

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0,
            stdout=(
                f"COPY public.users (id, email) FROM stdin;\n{user_id}\towner@example.test\n\\.\n"
            ).encode(),
        ),
    )
    with pytest.raises(BackupError, match="missing metadata"):
        backup_api._validate_restored_provider_refs_pg(b"dump")
