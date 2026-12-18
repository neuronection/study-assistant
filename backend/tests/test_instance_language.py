from pathlib import Path
from typing import Any, cast

import pytest
from conftest import AuthedTestClient
from nx_auth.instance import IdentityMode
from pydantic import ValidationError
from sqlalchemy import select

from app.auth.stores import StudyProfileStore
from app.core.config import Settings
from app.core.profile_context import (
    reset_content_language_seed,
    set_content_language_seed,
)
from app.domain.models import Profile, User
from app.main import create_app
from app.services.platform.profiles import create_profile


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "data_dir": tmp_path,
        "config_dir": tmp_path / "config",
        "spa_dist": tmp_path / "no-spa",
        "log_level": "WARNING",
        "app_env": "test",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def _profile_prefs(app: Any, profile_id: str) -> dict[str, object] | None:
    factory = app.state.session_factory
    with factory() as session:
        row = session.get(Profile, profile_id)
        assert row is not None
        return cast(dict[str, object] | None, row.preferences)


def test_default_content_language_setting_normalises_and_rejects() -> None:
    assert Settings(default_content_language="ES").default_content_language == "es"
    assert Settings(default_content_language="").default_content_language is None
    assert Settings(default_content_language="auto").default_content_language is None
    assert Settings(default_content_language="es").content_language_seed == "es"
    desktop = Settings(identity_mode=IdentityMode.DESKTOP, default_content_language="es")
    assert desktop.content_language_seed is None
    for value in ("zz", "ar", "not a tag"):
        with pytest.raises(ValidationError):
            Settings(default_content_language=value)


def test_request_scoped_creation_seeds_the_instance_language(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, default_content_language="es"))
    with AuthedTestClient(app) as client:
        assert client.get("/api/v1/profiles").status_code == 200
        with app.state.session_factory() as session:
            user = session.scalars(select(User).limit(1)).one()
            token = set_content_language_seed(app.state.settings.content_language_seed)
            try:
                seeded = create_profile(session, user.id, "Seeded")
                explicit = create_profile(session, user.id, "Explicit", language="de")
                session.commit()
            finally:
                reset_content_language_seed(token)
        assert _profile_prefs(app, seeded.id) == {"ai_language": "es"}
        assert _profile_prefs(app, explicit.id) == {"ai_language": "de"}


def test_kit_provisioning_seeds_and_keeps_explicit_preferences(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    with AuthedTestClient(app) as client:
        assert client.get("/api/v1/profiles").status_code == 200
        with app.state.session_factory() as session:
            user = session.scalars(select(User).limit(1)).one()
            seeded = StudyProfileStore(app.state.session_factory, language_seed="es").create(
                user_id=user.id, name="Seeded", is_default=False
            )
            explicit = StudyProfileStore(app.state.session_factory, language_seed="es").create(
                user_id=user.id,
                name="Explicit",
                is_default=False,
                preferences={"ai_language": "de"},
            )
        assert _profile_prefs(app, seeded) == {"ai_language": "es"}
        assert _profile_prefs(app, explicit) == {"ai_language": "de"}


def test_real_user_creation_seeds_the_default_profile(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, default_content_language="es"))
    kit = app.state.auth
    user = kit.users.create(email="seed@test.local", password_hash=None)
    with app.state.session_factory() as session:
        profile = session.scalars(select(Profile).where(Profile.user_id == user.id)).one()
        assert profile.preferences == {"ai_language": "es"}


def test_new_profiles_via_api_seed_and_existing_profiles_stay(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, default_content_language="es"))
    with AuthedTestClient(app) as client:
        existing_id = client.get("/api/v1/profiles").json()[0]["id"]
        client.put("/api/v1/profiles/preferences", json={"ai_language": "de"})
        assert (_profile_prefs(app, existing_id) or {}).get("ai_language") == "de"

        second = client.post("/api/v1/profiles", json={"name": "Second"}).json()
        assert _profile_prefs(app, second["id"]) == {"ai_language": "es"}
        assert (_profile_prefs(app, existing_id) or {}).get("ai_language") == "de"


def test_desktop_ignores_the_instance_seed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SA_SHELL", "1")
    settings = _settings(
        tmp_path,
        identity_mode=IdentityMode.DESKTOP,
        shell_secret="test-shell-secret",
        default_content_language="es",
    )
    assert settings.content_language_seed is None
    app = create_app(settings)
    with AuthedTestClient(app) as client:
        client_any = cast(Any, client)
        kit = app.state.auth
        client.headers["Cookie"] = (
            f"{client_any.session_cookie}; sa_shell={kit.shell_bootstrap.shell_token_value}; "
            f"sa_desktop_csp={kit.shell_bootstrap.marker_token_value}"
        )
        default_id = client.get("/api/v1/profiles").json()[0]["id"]
        prefs = _profile_prefs(app, default_id) or {}
        assert prefs.get("ai_language") is None


def test_reprovisioned_default_is_seeded(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, default_content_language="es"))
    with AuthedTestClient(app) as client:
        default_id = client.get("/api/v1/profiles").json()[0]["id"]
        assert client.delete(f"/api/v1/profiles/{default_id}").status_code == 204
        remaining = client.get("/api/v1/profiles").json()
        assert remaining and remaining[0]["is_default"] is True
        assert _profile_prefs(app, remaining[0]["id"]) == {"ai_language": "es"}
