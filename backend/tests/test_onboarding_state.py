from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_state_fresh_install_is_all_false(client: TestClient) -> None:
    with client:
        body = client.get("/api/v1/onboarding/state").json()
        assert body == {
            "has_provider": False,
            "has_enabled_model": False,
            "defaults_set": [],
            "has_course": False,
            "has_material": False,
            "has_system_ai": False,
        }


def test_state_ignores_the_hidden_scratchpad_course(client: TestClient) -> None:
    with client:
        scratch = client.get("/api/v1/courses/scratchpad").json()
        assert scratch["course"]["origin"] == "scratch"

        body = client.get("/api/v1/onboarding/state").json()
        assert body["has_course"] is False
        assert body["has_material"] is False

        course = client.post("/api/v1/courses", json={"title": "Calculus I"})
        assert course.status_code == 201, course.text
        body = client.get("/api/v1/onboarding/state").json()
        assert body["has_course"] is True


def test_state_and_sample_are_profile_scoped(client: TestClient) -> None:
    with client:
        created = client.post("/api/v1/profiles", json={"name": "Second"})
        assert created.status_code in (200, 201), created.text
        second_id = str(created.json()["id"])
        second_headers = {"X-Profile-Id": second_id}

        first_state = client.get("/api/v1/onboarding/state").json()
        second_state = client.get("/api/v1/onboarding/state", headers=second_headers).json()
        assert first_state["has_course"] is False
        assert second_state["has_course"] is False

        sample = client.post("/api/v1/onboarding/sample", headers=second_headers)
        assert sample.status_code == 201, sample.text
        assert sample.json()["created"] is True

        assert client.get("/api/v1/onboarding/state").json()["has_course"] is False
        second_after = client.get("/api/v1/onboarding/state", headers=second_headers).json()
        assert second_after["has_course"] is True
        assert second_after["has_material"] is True

        # The sample is idempotent per profile, not global.
        again = client.post("/api/v1/onboarding/sample", headers=second_headers)
        assert again.status_code == 201
        assert again.json()["created"] is False


def test_state_reflects_provider_model_defaults_course_material(client: TestClient) -> None:
    from sqlalchemy import select

    from app.domain.models import AiModel, Provider, User, UserDefaultTaskAssignment

    with client:
        created = client.post(
            "/api/v1/providers",
            json={
                "name": "Local",
                "type": "openai_compatible",
                "base_url": "http://localhost:11434/v1",
            },
        )
        assert created.status_code == 201, created.text

        body = client.get("/api/v1/onboarding/state").json()
        assert body["has_provider"] is False
        assert body["has_system_ai"] is True

        app = client.app
        assert isinstance(app, FastAPI)
        with app.state.session_factory() as session:
            user = session.scalars(select(User).where(User.email == "session@study.local")).one()
            provider = Provider(
                name="Mine",
                type="openai_compatible",
                base_url="http://localhost:11434/v1",
                keyring_ref="pending",
                scope="user",
                user_id=user.id,
            )
            session.add(provider)
            session.flush()
            provider.keyring_ref = f"user:{user.id}:provider:{provider.id}"
            model = AiModel(
                provider_id=provider.id,
                external_id="qwen3",
                label="qwen3",
                caps=["text"],
                enabled=True,
            )
            session.add(model)
            session.flush()
            session.add(
                UserDefaultTaskAssignment(
                    user_id=user.id,
                    requires="text",
                    model_id=model.id,
                )
            )
            session.commit()

        body = client.get("/api/v1/onboarding/state").json()
        assert body["has_provider"] is True
        assert body["has_enabled_model"] is True
        assert body["defaults_set"] == ["text"]
        assert body["has_system_ai"] is True

        course = client.post("/api/v1/courses", json={"title": "Calculus I"})
        assert course.status_code == 201, course.text
        body = client.get("/api/v1/onboarding/state").json()
        assert body["has_course"] is True
        assert body["has_material"] is False

        upload = client.post(
            "/api/v1/materials",
            params={"course_id": course.json()["id"]},
            files={"file": ("notes.md", b"# notes", "text/markdown")},
        )
        assert upload.status_code in (200, 201), upload.text
        body = client.get("/api/v1/onboarding/state").json()
        assert body["has_material"] is True
