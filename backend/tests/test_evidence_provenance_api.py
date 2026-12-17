from __future__ import annotations

import uuid
from typing import Any, cast

import pytest
from conftest import AnonymousTestClient
from fastapi.testclient import TestClient
from sqlalchemy import Column, Integer, MetaData, String, Table, Uuid, select
from sqlalchemy.orm import registry as orm_registry

from app.domain.models import NoteEvidence, StudyEvidence
from app.services.platform import evidence as evidence_service
from app.services.platform.evidence import EvidenceLinkTable, load_owner_evidence_links


def _factory(client: TestClient) -> Any:
    return cast(Any, client.app).state.session_factory


def _course(
    client: TestClient, title: str = "Provenance", headers: dict[str, str] | None = None
) -> str:
    response = client.post("/api/v1/courses", json={"title": title}, headers=headers)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _evidence(
    client: TestClient,
    text: str,
    *,
    label: str | None = None,
    retention: str | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"text": text}
    if label is not None:
        payload["label"] = label
    if retention is not None:
        payload["retention"] = retention
    response = client.post("/api/v1/evidence", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


def _note(
    client: TestClient,
    course_id: str,
    evidence_ids: list[str] | None = None,
    *,
    headers: dict[str, str] | None = None,
) -> str:
    payload: dict[str, Any] = {
        "title": "Provenance note",
        "body_md": "Body",
        "course_id": course_id,
    }
    if evidence_ids is not None:
        payload["evidence_ids"] = evidence_ids
    response = client.post("/api/v1/notes", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _card(
    client: TestClient,
    course_id: str,
    evidence_ids: list[str] | None = None,
    *,
    headers: dict[str, str] | None = None,
) -> str:
    payload: dict[str, Any] = {
        "kind": "card_basic",
        "front_md": "Provenance front",
        "back_md": "Provenance back",
        "course_id": course_id,
    }
    if evidence_ids is not None:
        payload["evidence_ids"] = evidence_ids
    response = client.post("/api/v1/flashcards", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _assert_no_mac(payload: Any) -> None:
    if isinstance(payload, dict):
        assert "quote_mac" not in payload
        assert "mac_key_version" not in payload
        for value in payload.values():
            _assert_no_mac(value)
    elif isinstance(payload, list):
        for value in payload:
            _assert_no_mac(value)


def test_note_and_card_provenance_links_shape_order_preview_and_masking(
    client: TestClient,
) -> None:
    course_id = _course(client)
    long_quote = "PROVENANCE-QUOTE-SENTINEL-" + "a" * 5000
    excerpt = _evidence(client, long_quote, label="Long excerpt")
    reference = _evidence(
        client, "Reference retained text", label="Reference label", retention="reference_only"
    )
    redacted = _evidence(client, "Redacted secret", label="Redacted label", retention="redacted")
    with _factory(client)() as session:
        reference_row = session.get(StudyEvidence, reference["id"])
        assert reference_row is not None
        reference_row.locator = {"coordinate_space": "chunk", "chunk_id": str(uuid.uuid4())}
        session.commit()

    note_id = _note(client, course_id, [excerpt["id"], reference["id"], redacted["id"]])
    assert client.get(f"/api/v1/notes/{note_id}/evidence").status_code == 200
    note_links = client.get(
        f"/api/v1/notes/{note_id}/evidence",
        headers={"X-Request-ID": "req-note-provenance"},
    )
    assert note_links.status_code == 200, note_links.text
    assert note_links.headers["cache-control"] == "no-store"
    assert note_links.headers["pragma"] == "no-cache"
    assert note_links.headers["x-request-id"] == "req-note-provenance"
    body = note_links.json()
    assert list(body) == ["links"]
    assert [(link["handle"], link["ordinal"]) for link in body["links"]] == [
        ("e0", 0),
        ("e1", 1),
        ("e2", 2),
    ]
    assert [link["evidence"]["id"] for link in body["links"]] == [
        excerpt["id"],
        reference["id"],
        redacted["id"],
    ]
    excerpt_public = body["links"][0]["evidence"]
    assert set(excerpt_public) == set(excerpt)
    assert excerpt_public["retention"] == "excerpt"
    assert excerpt_public["quote_truncated"] is True
    assert excerpt_public["quote_bytes"] == len(long_quote.encode("utf-8"))
    assert len(excerpt_public["quote"].encode("utf-8")) <= 4096
    assert long_quote.startswith(excerpt_public["quote"])
    reference_public = body["links"][1]["evidence"]
    assert reference_public["retention"] == "reference_only"
    assert reference_public["quote"] is None
    assert reference_public["quote_truncated"] is False
    assert reference_public["quote_bytes"] == 0
    assert reference_public["locator"] is not None
    redacted_public = body["links"][2]["evidence"]
    assert redacted_public["retention"] == "redacted"
    assert redacted_public["quote"] is None
    assert redacted_public["locator"] is None
    _assert_no_mac(body)
    assert "PROVENANCE-QUOTE-SENTINEL" not in str(body["links"][1]["evidence"])
    assert "Redacted secret" not in note_links.text

    full = client.get(f"/api/v1/evidence/{excerpt['id']}")
    assert full.status_code == 200
    assert full.json()["quote"] == long_quote
    assert full.json()["quote_truncated"] is False
    assert full.json()["quote_bytes"] == len(long_quote.encode("utf-8"))
    _assert_no_mac(full.json())

    card_id = _card(client, course_id, [excerpt["id"], reference["id"]])
    card_links = client.get(
        f"/api/v1/flashcards/{card_id}/evidence",
        headers={"X-Request-ID": "req-card-provenance"},
    )
    assert card_links.status_code == 200, card_links.text
    assert card_links.headers["cache-control"] == "no-store"
    assert card_links.headers["pragma"] == "no-cache"
    assert card_links.headers["x-request-id"] == "req-card-provenance"
    card_body = card_links.json()
    assert [(link["handle"], link["ordinal"]) for link in card_body["links"]] == [
        ("e0", 0),
        ("e1", 1),
    ]
    assert [link["evidence"]["id"] for link in card_body["links"]] == [
        excerpt["id"],
        reference["id"],
    ]
    assert card_body["links"][0]["evidence"]["quote_truncated"] is True
    assert len(card_body["links"][0]["evidence"]["quote"].encode("utf-8")) <= 4096
    assert card_body["links"][1]["evidence"]["quote"] is None
    _assert_no_mac(card_body)


def test_provenance_empty_owned_entity_and_ordering(client: TestClient) -> None:
    course_id = _course(client)
    empty_note = _note(client, course_id)
    empty_note_links = client.get(f"/api/v1/notes/{empty_note}/evidence")
    assert empty_note_links.status_code == 200
    assert empty_note_links.json() == {"links": []}
    assert empty_note_links.headers["cache-control"] == "no-store"

    empty_card = _card(client, course_id)
    empty_card_links = client.get(f"/api/v1/flashcards/{empty_card}/evidence")
    assert empty_card_links.status_code == 200
    assert empty_card_links.json() == {"links": []}

    first = _evidence(client, "First ordered evidence")
    second = _evidence(client, "Second ordered evidence")
    ordered_note = _note(client, course_id, [first["id"], second["id"]])
    with _factory(client)() as session:
        rows = list(
            session.scalars(select(NoteEvidence).where(NoteEvidence.note_id == ordered_note))
        )
        by_evidence = {row.evidence_id: row for row in rows}
        by_evidence[first["id"]].ordinal = 5
        by_evidence[first["id"]].handle = "e5"
        by_evidence[second["id"]].ordinal = 1
        by_evidence[second["id"]].handle = "e1"
        session.commit()
    reordered = client.get(f"/api/v1/notes/{ordered_note}/evidence")
    assert reordered.status_code == 200, reordered.text
    assert [(link["handle"], link["ordinal"]) for link in reordered.json()["links"]] == [
        ("e1", 1),
        ("e5", 5),
    ]
    assert [link["evidence"]["id"] for link in reordered.json()["links"]] == [
        second["id"],
        first["id"],
    ]


def test_provenance_helper_registry_owner_column_and_future_table(client: TestClient) -> None:
    assert all(entry.owner_column for entry in evidence_service.EVIDENCE_LINK_TABLES)
    _course(client)
    evidence = _evidence(client, "Future owner-column evidence")
    profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
    engine = cast(Any, client.app).state.engine
    metadata = MetaData()
    future_table = Table(
        "future_question_evidence",
        metadata,
        Column("id", Uuid(as_uuid=False), primary_key=True),
        Column("profile_id", Uuid(as_uuid=False), nullable=False),
        Column("question_id", Uuid(as_uuid=False), nullable=False),
        Column("evidence_id", Uuid(as_uuid=False), nullable=False),
        Column("ordinal", Integer, nullable=False),
        Column("handle", String(64), nullable=False),
    )
    future_table.create(bind=engine, checkfirst=True)
    mapper_registry = orm_registry()
    future_model = type("FutureQuestionEvidence", (), {})
    mapper_registry.map_imperatively(future_model, future_table)
    entry = EvidenceLinkTable(model=future_model, owner_column="question_id")
    owner_id = str(uuid.uuid4())
    with _factory(client)() as session:
        session.execute(
            future_table.insert().values(
                id=str(uuid.uuid4()),
                profile_id=profile_id,
                question_id=owner_id,
                evidence_id=evidence["id"],
                ordinal=3,
                handle="custom",
            )
        )
        session.commit()
        rows = load_owner_evidence_links(
            session,
            link_table=entry,
            owner_id=owner_id,
            profile_id=profile_id,
        )
        assert len(rows) == 1
        link, evidence_row = rows[0]
        assert link.handle == "custom"
        assert link.ordinal == 3
        assert evidence_row.id == evidence["id"]
        assert (
            load_owner_evidence_links(
                session,
                link_table=entry,
                owner_id=owner_id,
                profile_id=str(uuid.uuid4()),
            )
            == []
        )
        with pytest.raises(evidence_service.EvidenceError):
            load_owner_evidence_links(
                session,
                link_table=EvidenceLinkTable(model=future_model),
                owner_id=owner_id,
                profile_id=profile_id,
            )


def test_provenance_profile_isolation_hidden_not_found_and_auth(
    client: TestClient,
) -> None:
    course_id = _course(client)
    own_evidence = _evidence(client, "Own provenance evidence")
    own_note = _note(client, course_id, [own_evidence["id"]])
    own_card = _card(client, course_id, [own_evidence["id"]])

    second_profile = client.post("/api/v1/profiles", json={"name": "Second"}).json()["id"]
    second_headers = {"X-Profile-Id": second_profile}
    foreign_course = _course(client, "Foreign", headers=second_headers)
    foreign_evidence = _evidence(client, "Foreign provenance", headers=second_headers)
    foreign_note = _note(client, foreign_course, [foreign_evidence["id"]], headers=second_headers)
    foreign_card = _card(client, foreign_course, [foreign_evidence["id"]], headers=second_headers)

    sentinel = "PROVENANCE-HIDDEN-404-SENTINEL"
    for target in (foreign_note, sentinel, "x" * 200, "not-a-uuid", str(uuid.uuid4())):
        response = client.get(
            f"/api/v1/notes/{target}/evidence",
            headers={"X-Request-ID": "req-provenance-note-missing"},
        )
        assert response.status_code == 404, (target, response.text)
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-request-id"] == "req-provenance-note-missing"
        detail = response.json()["detail"]
        assert detail["code"] == "note_not_found"
        assert detail["request_id"] == "req-provenance-note-missing"
        assert sentinel not in response.text

    for target in (foreign_card, sentinel, "x" * 200, "not-a-uuid", str(uuid.uuid4())):
        response = client.get(
            f"/api/v1/flashcards/{target}/evidence",
            headers={"X-Request-ID": "req-provenance-card-missing"},
        )
        assert response.status_code == 404, (target, response.text)
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-request-id"] == "req-provenance-card-missing"
        detail = response.json()["detail"]
        assert detail["code"] == "card_not_found"
        assert detail["request_id"] == "req-provenance-card-missing"
        assert sentinel not in response.text

    # Foreign owner sees only its own links; default profile never sees them.
    hidden_note = client.get(f"/api/v1/notes/{foreign_note}/evidence", headers=second_headers)
    assert hidden_note.status_code == 200, hidden_note.text
    assert [link["evidence"]["id"] for link in hidden_note.json()["links"]] == [
        foreign_evidence["id"]
    ]
    hidden_card = client.get(f"/api/v1/flashcards/{foreign_card}/evidence", headers=second_headers)
    assert hidden_card.status_code == 200, hidden_card.text
    assert [link["evidence"]["id"] for link in hidden_card.json()["links"]] == [
        foreign_evidence["id"]
    ]
    own_note_links = client.get(f"/api/v1/notes/{own_note}/evidence")
    assert [link["evidence"]["id"] for link in own_note_links.json()["links"]] == [
        own_evidence["id"]
    ]
    own_card_links = client.get(f"/api/v1/flashcards/{own_card}/evidence")
    assert [link["evidence"]["id"] for link in own_card_links.json()["links"]] == [
        own_evidence["id"]
    ]

    saved_profile = client.headers.pop("X-Profile-Id")
    try:
        missing_profile = client.get(f"/api/v1/notes/{own_note}/evidence")
    finally:
        client.headers["X-Profile-Id"] = saved_profile
    assert missing_profile.status_code == 400
    wrong_profile = client.get(
        f"/api/v1/flashcards/{own_card}/evidence",
        headers={"X-Profile-Id": str(uuid.uuid4())},
    )
    assert wrong_profile.status_code == 403

    anonymous = AnonymousTestClient(cast(Any, client.app))
    assert anonymous.get(f"/api/v1/notes/{own_note}/evidence").status_code == 401
    assert anonymous.get(f"/api/v1/flashcards/{own_card}/evidence").status_code == 401
