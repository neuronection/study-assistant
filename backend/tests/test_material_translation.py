from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from conftest import AuthedTestClient
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_quiz_api import NoAI, QuizGateway

from app.ai.gateway import BudgetExceeded, Message, TaskUnassigned
from app.core.config import Settings
from app.domain.models import Chunk, Extraction, Job, Material
from app.main import create_app
from app.services.content.materials import MaterialsService
from app.services.platform.profiles import ensure_default_profile
from app.services.search import retrieve_chunks_hybrid

TRANSLATION = "# Límites\n\nUn límite describe cómo se acerca una función a un valor. El valor 42."


class TranslateGateway(QuizGateway):
    def __init__(self, response: str = TRANSLATION) -> None:
        super().__init__([])
        self.calls: list[list[Message]] = []
        self.response = response

    def generate(
        self,
        task: str,
        messages: list[Message],
        model: Any = None,
        course_id: str | None = None,
        *,
        owner_user_id: str | None = None,
    ) -> str:
        self.calls.append(messages)
        return self.response


class UnassignedGateway(TranslateGateway):
    def generate(
        self,
        task: str,
        messages: list[Message],
        model: Any = None,
        course_id: str | None = None,
        *,
        owner_user_id: str | None = None,
    ) -> str:
        raise TaskUnassigned(task)


class BudgetGateway(TranslateGateway):
    def generate(
        self,
        task: str,
        messages: list[Message],
        model: Any = None,
        course_id: str | None = None,
        *,
        owner_user_id: str | None = None,
    ) -> str:
        raise BudgetExceeded(task, 10.0, 5.0)


@pytest.fixture
def translate_client(tmp_path: Path) -> Iterator[tuple[TestClient, TranslateGateway]]:
    gateway = TranslateGateway()
    app = create_app(
        Settings(
            data_dir=tmp_path,
            config_dir=tmp_path / "config",
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
        ),
        gateway=gateway,
        embedder=NoAI(),  # type: ignore[arg-type]
        describer=NoAI(),  # type: ignore[arg-type]
    )
    with AuthedTestClient(app) as client:
        yield client, gateway


def _seed_material(
    client: TestClient,
    *,
    extraction: bool = True,
    markdown: str = "# Limits\n\nA limit describes approach. The value 42.",
) -> str:
    course = client.post("/api/v1/courses", json={"title": "Limits"}).json()
    app = cast(Any, client.app)
    with app.state.session_factory() as session:
        profile = ensure_default_profile(session)
        service = MaterialsService(session, app.state.blobs)
        material, _ = service.create_text(
            profile_id=profile.id,
            course_id=course["id"],
            filename="limits.md",
            content="# Limits\n\nA limit describes approach.",
        )
        if extraction:
            service.edit_extraction(material, markdown)
        session.commit()
        return str(material.id)


def test_translate_creates_a_reviewable_version_with_provenance(
    translate_client: tuple[TestClient, TranslateGateway],
) -> None:
    client, gateway = translate_client
    material_id = _seed_material(client)
    response = client.post(f"/api/v1/materials/{material_id}/translate", json={"language": "es"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["language"] == "es"
    assert body["provenance"]["needs_review"] is True
    assert body["provenance"]["language"] == "es"
    assert body["provenance"]["translated_from"] == {
        "material_id": material_id,
        "version": 1,
        "language": None,
    }

    detail = client.get(f"/api/v1/materials/{material_id}").json()
    assert detail["extraction"]["version"] == 2
    assert detail["extraction"]["markdown"] == TRANSLATION

    app = cast(Any, client.app)
    with app.state.session_factory() as session:
        versions = list(
            session.scalars(
                select(Extraction)
                .where(Extraction.material_id == material_id)
                .order_by(Extraction.version)
            )
        )
        assert [entry.version for entry in versions] == [1, 2]
        assert versions[0].markdown == "# Limits\n\nA limit describes approach. The value 42."
        assert versions[1].reviewed is False
        assert versions[1].edited_by_user is False
        assert versions[1].language == "es"
        chunks = list(session.scalars(select(Chunk).where(Chunk.extraction_id == versions[1].id)))
        assert chunks
        job = session.scalars(
            select(Job).where(Job.type == "postprocess").order_by(Job.created_at.desc())
        ).first()
        assert job is not None
        payload = job.payload or {}
        assert payload.get("material_id") == material_id
        assert payload.get("extraction_id") == versions[1].id
        assert payload.get("replaced_chunk_ids")
        new_ids = {str(chunk.id) for chunk in chunks}
        hits = retrieve_chunks_hybrid(
            session,
            "42",
            lambda query: None,
            course_id=str(body["course_id"]),
            limit=5,
        )
        assert hits
        assert {str(hit["chunk_id"]) for hit in hits} <= new_ids
    capture = gateway.calls[0]
    assert any("Spanish (es)" in str(message.content) for message in capture)


def test_review_completes_a_translation(
    translate_client: tuple[TestClient, TranslateGateway],
) -> None:
    client, _ = translate_client
    material_id = _seed_material(client)
    translated = client.post(f"/api/v1/materials/{material_id}/translate", json={"language": "es"})
    assert translated.status_code == 200, translated.text
    reviewed = client.post(f"/api/v1/materials/{material_id}/extraction/review")
    assert reviewed.status_code == 200, reviewed.text
    provenance = reviewed.json()["provenance"] or {}
    assert "needs_review" not in provenance

    app = cast(Any, client.app)
    with app.state.session_factory() as session:
        latest = session.scalars(
            select(Extraction)
            .where(Extraction.material_id == material_id)
            .order_by(Extraction.version.desc())
        ).first()
        assert latest is not None
        assert latest.reviewed is True

    again = client.post(f"/api/v1/materials/{material_id}/extraction/review")
    assert again.status_code == 200, again.text


def test_review_requires_an_extraction(
    translate_client: tuple[TestClient, TranslateGateway],
) -> None:
    client, _ = translate_client
    material_id = _seed_material(client, extraction=False)
    response = client.post(f"/api/v1/materials/{material_id}/extraction/review")
    assert response.status_code == 422, response.text


def test_translate_rejects_unsupported_targets(
    translate_client: tuple[TestClient, TranslateGateway],
) -> None:
    client, _ = translate_client
    material_id = _seed_material(client)
    for value in ("auto", "inherit", "zz", "ar", "not a tag"):
        response = client.post(
            f"/api/v1/materials/{material_id}/translate", json={"language": value}
        )
        assert response.status_code == 422, (value, response.text)


def test_translate_rejects_a_truncated_output(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            data_dir=tmp_path,
            config_dir=tmp_path / "config",
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
        ),
        gateway=TranslateGateway("ok"),
        embedder=NoAI(),  # type: ignore[arg-type]
        describer=NoAI(),  # type: ignore[arg-type]
    )
    with AuthedTestClient(app) as client:
        material_id = _seed_material(client)
        response = client.post(
            f"/api/v1/materials/{material_id}/translate", json={"language": "es"}
        )
        assert response.status_code == 422, response.text
        assert "truncated" in response.text


def test_translate_rejects_a_dropped_reference(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            data_dir=tmp_path,
            config_dir=tmp_path / "config",
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
        ),
        gateway=TranslateGateway("## Límites\n\nSin referencia. El valor 42."),
        embedder=NoAI(),  # type: ignore[arg-type]
        describer=NoAI(),  # type: ignore[arg-type]
    )
    with AuthedTestClient(app) as client:
        material_id = _seed_material(
            client,
            markdown=(
                "![plot](sa-image://abc)\n\n# Limits\n\nA limit describes approach. The value 42."
            ),
        )
        response = client.post(
            f"/api/v1/materials/{material_id}/translate", json={"language": "es"}
        )
        assert response.status_code == 422, response.text
        assert "reference" in response.text


def test_translate_reports_budget_exhaustion(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            data_dir=tmp_path,
            config_dir=tmp_path / "config",
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
        ),
        gateway=BudgetGateway(),
        embedder=NoAI(),  # type: ignore[arg-type]
        describer=NoAI(),  # type: ignore[arg-type]
    )
    with AuthedTestClient(app) as client:
        material_id = _seed_material(client)
        response = client.post(
            f"/api/v1/materials/{material_id}/translate", json={"language": "es"}
        )
        assert response.status_code == 429, response.text


def test_translate_requires_text(
    translate_client: tuple[TestClient, TranslateGateway],
) -> None:
    client, _ = translate_client
    material_id = _seed_material(client, extraction=False)
    response = client.post(f"/api/v1/materials/{material_id}/translate", json={"language": "es"})
    assert response.status_code == 422, response.text


def test_translate_hides_unknown_materials(
    translate_client: tuple[TestClient, TranslateGateway],
) -> None:
    client, _ = translate_client
    response = client.post(
        "/api/v1/materials/00000000-0000-4000-8000-00000000beef/translate",
        json={"language": "es"},
    )
    assert response.status_code == 404, response.text


def test_translate_reports_an_unassigned_model(tmp_path: Path) -> None:
    gateway = UnassignedGateway()
    app = create_app(
        Settings(
            data_dir=tmp_path,
            config_dir=tmp_path / "config",
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
        ),
        gateway=gateway,
        embedder=NoAI(),  # type: ignore[arg-type]
        describer=NoAI(),  # type: ignore[arg-type]
    )
    with AuthedTestClient(app) as client:
        material_id = _seed_material(client)
        response = client.post(
            f"/api/v1/materials/{material_id}/translate", json={"language": "es"}
        )
        assert response.status_code == 502, response.text
        with app.state.session_factory() as session:
            material = session.get(Material, material_id)
            assert material is not None
            versions = list(
                session.scalars(select(Extraction).where(Extraction.material_id == material_id))
            )
            assert [entry.version for entry in versions] == [1]
