from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.domain.models import NoteEvidence
from app.services.platform import evidence as evidence_service
from app.services.platform.evidence import NOTE_EVIDENCE_MAX_LINKS


def _factory(client: TestClient) -> Any:
    return cast(Any, client.app).state.session_factory


def _course(
    client: TestClient, title: str = "Course", headers: dict[str, str] | None = None
) -> str:
    response = client.post("/api/v1/courses", json={"title": title}, headers=headers)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _note(
    client: TestClient,
    course_id: str | None = None,
    title: str = "Note",
    headers: dict[str, str] | None = None,
) -> str:
    course = course_id or _course(client, title=f"{title} course", headers=headers)
    response = client.post(
        "/api/v1/notes",
        json={"title": title, "body_md": "Body", "course_id": course},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _evidence(
    client: TestClient,
    text: str = "Excerpt text",
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    response = client.post("/api/v1/evidence", json={"text": text}, headers=headers)
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


def _links(client: TestClient, note_id: str) -> list[NoteEvidence]:
    with _factory(client)() as session:
        return list(
            session.scalars(
                select(NoteEvidence)
                .where(NoteEvidence.note_id == note_id)
                .order_by(NoteEvidence.ordinal)
            )
        )


def _link_note(
    client: TestClient,
    note_id: str,
    evidence_ids: list[str],
    headers: dict[str, str] | None = None,
) -> Any:
    return client.post(
        f"/api/v1/notes/{note_id}/evidence",
        json={"evidence_ids": evidence_ids},
        headers=headers,
    )


def test_note_evidence_append_idempotent_and_order(client: TestClient) -> None:
    profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
    note_id = _note(client)
    first = _evidence(client, "First excerpt")
    second = _evidence(client, "Second excerpt")
    third = _evidence(client, "Third excerpt")
    fourth = _evidence(client, "Fourth excerpt")

    created = _link_note(client, note_id, [first["id"], second["id"]])
    assert created.status_code == 201, created.text
    assert created.headers["cache-control"] == "no-store"
    assert created.json() == {
        "note_id": note_id,
        "created": 2,
        "links": [
            {"evidence_id": first["id"], "handle": "e0", "ordinal": 0},
            {"evidence_id": second["id"], "handle": "e1", "ordinal": 1},
        ],
    }

    appended = _link_note(client, note_id, [third["id"]])
    assert appended.status_code == 201, appended.text
    assert appended.json() == {
        "note_id": note_id,
        "created": 1,
        "links": [{"evidence_id": third["id"], "handle": "e2", "ordinal": 2}],
    }

    replay = _link_note(client, note_id, [third["id"], first["id"]])
    assert replay.status_code == 200, replay.text
    assert replay.json() == {
        "note_id": note_id,
        "created": 0,
        "links": [
            {"evidence_id": first["id"], "handle": "e0", "ordinal": 0},
            {"evidence_id": third["id"], "handle": "e2", "ordinal": 2},
        ],
    }

    mixed = _link_note(client, note_id, [second["id"], fourth["id"]])
    assert mixed.status_code == 201, mixed.text
    assert mixed.json() == {
        "note_id": note_id,
        "created": 1,
        "links": [
            {"evidence_id": second["id"], "handle": "e1", "ordinal": 1},
            {"evidence_id": fourth["id"], "handle": "e3", "ordinal": 3},
        ],
    }

    all_existing = _link_note(
        client,
        note_id,
        [fourth["id"], third["id"], second["id"], first["id"]],
    )
    assert all_existing.status_code == 200, all_existing.text
    assert all_existing.json()["created"] == 0
    assert all_existing.json()["links"] == [
        {"evidence_id": first["id"], "handle": "e0", "ordinal": 0},
        {"evidence_id": second["id"], "handle": "e1", "ordinal": 1},
        {"evidence_id": third["id"], "handle": "e2", "ordinal": 2},
        {"evidence_id": fourth["id"], "handle": "e3", "ordinal": 3},
    ]

    rows = _links(client, note_id)
    assert [(row.evidence_id, row.handle, row.ordinal) for row in rows] == [
        (first["id"], "e0", 0),
        (second["id"], "e1", 1),
        (third["id"], "e2", 2),
        (fourth["id"], "e3", 3),
    ]
    assert all(row.profile_id == profile_id for row in rows)


def test_note_evidence_preserves_existing_handles_and_ordinals(client: TestClient) -> None:
    first = _evidence(client, "Existing excerpt")
    second = _evidence(client, "New excerpt")
    seeded = client.post(
        "/api/v1/notes",
        json={
            "title": "Seeded",
            "body_md": "Body",
            "course_id": _course(client, "Seeded course"),
            "evidence_ids": [first["id"]],
        },
    )
    assert seeded.status_code == 201, seeded.text
    seeded_note = seeded.json()["id"]
    with _factory(client)() as session:
        row = session.scalar(select(NoteEvidence).where(NoteEvidence.note_id == seeded_note))
        assert row is not None
        row.handle = "legacy-handle"
        session.commit()

    appended = _link_note(client, seeded_note, [second["id"]])
    assert appended.status_code == 201, appended.text
    assert appended.json()["links"] == [{"evidence_id": second["id"], "handle": "e1", "ordinal": 1}]
    rows = _links(client, seeded_note)
    assert [(row.evidence_id, row.handle, row.ordinal) for row in rows] == [
        (first["id"], "legacy-handle", 0),
        (second["id"], "e1", 1),
    ]

    gap_note = _note(client, title="Gap")
    gap_evidence = _evidence(client, "Gap excerpt")
    with _factory(client)() as session:
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        session.add(
            NoteEvidence(
                profile_id=profile_id,
                note_id=gap_note,
                evidence_id=gap_evidence["id"],
                ordinal=4,
                handle="custom",
            )
        )
        session.commit()
    another = _evidence(client, "After gap")
    after_gap = _link_note(client, gap_note, [another["id"]])
    assert after_gap.status_code == 201, after_gap.text
    assert after_gap.json()["links"] == [
        {"evidence_id": another["id"], "handle": "e5", "ordinal": 5}
    ]


def test_note_evidence_validation_contract(client: TestClient) -> None:
    note_id = _note(client)
    evidence = _evidence(client, "Valid excerpt")
    sentinel = "VALIDATION-ECHO-SENTINEL-Z3"
    too_many = [str(uuid.uuid4()) for _ in range(11)]
    cases: list[dict[str, Any]] = [
        {},
        {"evidence_ids": []},
        {"evidence_ids": too_many},
        {"evidence_ids": [evidence["id"], evidence["id"]]},
        {"evidence_ids": [evidence["id"], str(uuid.UUID(evidence["id"])).upper()]},
        {"evidence_ids": [sentinel + "x" * 65]},
        {"evidence_ids": [""]},
        {"evidence_ids": [evidence["id"]], "unexpected": sentinel},
        {"evidence_ids": evidence["id"]},
    ]
    for payload in cases:
        response = client.post(
            f"/api/v1/notes/{note_id}/evidence",
            json=payload,
            headers={"X-Request-ID": "req-note-evidence-validation"},
        )
        assert response.status_code == 422, (payload, response.text)
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-request-id"] == "req-note-evidence-validation"
        assert sentinel not in response.text
        body = response.json()
        assert body["request_id"] == "req-note-evidence-validation"
        assert body["detail"]["code"] == "validation_error"
        assert body["detail"]["message"] == "request validation failed"
        assert body["detail"]["request_id"] == "req-note-evidence-validation"
        assert all(sentinel not in str(error) for error in body["detail"]["errors"])
    assert _links(client, note_id) == []


def test_note_evidence_hidden_not_found_and_ownership(client: TestClient) -> None:
    own_note = _note(client, title="Own note")
    own_evidence = _evidence(client, "Own excerpt")
    second_profile = str(client.post("/api/v1/profiles", json={"name": "Second"}).json()["id"])
    second_headers = {"X-Profile-Id": second_profile}
    foreign_note = _note(client, title="Foreign note", headers=second_headers)
    foreign_evidence = _evidence(client, "Foreign excerpt", headers=second_headers)

    cases = [
        ("not-a-uuid", [own_evidence["id"]], "note_not_found"),
        (str(uuid.uuid4()), [own_evidence["id"]], "note_not_found"),
        (foreign_note, [own_evidence["id"]], "note_not_found"),
        ("not-a-uuid", ["not-a-uuid"], "note_not_found"),
        (foreign_note, ["not-a-uuid"], "note_not_found"),
        (own_note, ["not-a-uuid"], "evidence_not_found"),
        (own_note, [str(uuid.uuid4())], "evidence_not_found"),
        (own_note, [foreign_evidence["id"]], "evidence_not_found"),
    ]
    for note_id, evidence_ids, code in cases:
        response = client.post(
            f"/api/v1/notes/{note_id}/evidence",
            json={"evidence_ids": evidence_ids},
            headers={"X-Request-ID": f"req-{code}"},
        )
        assert response.status_code == 404, (note_id, evidence_ids, response.text)
        assert response.headers["x-request-id"] == f"req-{code}"
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["detail"]["code"] == code
        assert body["detail"]["request_id"] == f"req-{code}"
        assert "not-a-uuid" not in response.text
        assert "message" in body["detail"]
    assert _links(client, own_note) == []
    assert _links(client, foreign_note) == []

    second_link = _link_note(
        client,
        foreign_note,
        [foreign_evidence["id"]],
        headers=second_headers,
    )
    assert second_link.status_code == 201, second_link.text
    assert second_link.json()["links"] == [
        {"evidence_id": foreign_evidence["id"], "handle": "e0", "ordinal": 0}
    ]
    hidden_success = _link_note(client, foreign_note, [own_evidence["id"]])
    assert hidden_success.status_code == 404
    assert hidden_success.json()["detail"]["code"] == "note_not_found"
    rows = _links(client, foreign_note)
    assert [row.evidence_id for row in rows] == [foreign_evidence["id"]]
    assert all(row.profile_id == second_profile for row in rows)


def test_note_evidence_cap_and_idempotent_at_cap(client: TestClient) -> None:
    note_id = _note(client)
    evidence_ids = [_evidence(client, f"Excerpt {index}")["id"] for index in range(51)]
    for batch in range(5):
        response = _link_note(client, note_id, evidence_ids[batch * 10 : batch * 10 + 10])
        assert response.status_code == 201, response.text
        assert response.json()["created"] == 10
    assert len(_links(client, note_id)) == NOTE_EVIDENCE_MAX_LINKS

    at_cap_repeat = _link_note(client, note_id, [evidence_ids[0]])
    assert at_cap_repeat.status_code == 200, at_cap_repeat.text
    assert at_cap_repeat.headers["cache-control"] == "no-store"
    assert at_cap_repeat.json() == {
        "note_id": note_id,
        "created": 0,
        "links": [{"evidence_id": evidence_ids[0], "handle": "e0", "ordinal": 0}],
    }

    over_cap = _link_note(client, note_id, [evidence_ids[50]])
    assert over_cap.status_code == 409, over_cap.text
    assert over_cap.headers["cache-control"] == "no-store"
    assert over_cap.json()["detail"]["code"] == "note_evidence_limit"
    assert evidence_ids[50] not in over_cap.text
    assert len(_links(client, note_id)) == NOTE_EVIDENCE_MAX_LINKS

    mixed_over_cap = _link_note(client, note_id, [evidence_ids[0], evidence_ids[50]])
    assert mixed_over_cap.status_code == 409
    assert mixed_over_cap.headers["cache-control"] == "no-store"
    assert mixed_over_cap.json()["detail"]["code"] == "note_evidence_limit"
    assert len(_links(client, note_id)) == NOTE_EVIDENCE_MAX_LINKS


def test_note_evidence_concurrent_requests(client: TestClient) -> None:
    note_id = _note(client)
    shared = _evidence(client, "Shared concurrent excerpt")
    statuses: list[int] = []
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def link_same() -> None:
        barrier.wait()
        response = _link_note(client, note_id, [shared["id"]])
        with lock:
            statuses.append(response.status_code)
            assert response.status_code in (200, 201), response.text
            assert response.json()["links"] == [
                {"evidence_id": shared["id"], "handle": "e0", "ordinal": 0}
            ]

    threads = [threading.Thread(target=link_same) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
        assert not thread.is_alive()
    assert sorted(statuses) == [200, 201]
    rows = _links(client, note_id)
    assert [(row.evidence_id, row.handle, row.ordinal) for row in rows] == [(shared["id"], "e0", 0)]

    second_note = _note(client, title="Concurrent note")
    first = _evidence(client, "Concurrent one")
    second = _evidence(client, "Concurrent two")
    created_statuses: list[int] = []
    created_bodies: list[dict[str, Any]] = []
    barrier_two = threading.Barrier(2)

    def link_distinct(evidence_id: str) -> None:
        barrier_two.wait()
        response = _link_note(client, second_note, [evidence_id])
        with lock:
            assert response.status_code == 201, response.text
            created_statuses.append(response.status_code)
            created_bodies.append(cast(dict[str, Any], response.json()))

    threads = [
        threading.Thread(target=link_distinct, args=(first["id"],)),
        threading.Thread(target=link_distinct, args=(second["id"],)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
        assert not thread.is_alive()
    assert created_statuses == [201, 201]
    assert all(body["created"] == 1 for body in created_bodies)
    rows = _links(client, second_note)
    assert {row.evidence_id for row in rows} == {first["id"], second["id"]}
    assert {row.ordinal for row in rows} == {0, 1}
    assert {row.handle for row in rows} == {"e0", "e1"}


def test_note_evidence_concurrent_cap_boundary(client: TestClient) -> None:
    note_id = _note(client, title="Cap race")
    evidence_ids = [_evidence(client, f"Cap race {index}")["id"] for index in range(51)]
    for batch in range(4):
        response = _link_note(client, note_id, evidence_ids[batch * 10 : batch * 10 + 10])
        assert response.status_code == 201, response.text
    ninth = _link_note(client, note_id, evidence_ids[40:49])
    assert ninth.status_code == 201, ninth.text
    assert ninth.json()["created"] == 9
    assert len(_links(client, note_id)) == 49

    results: list[tuple[int, str | None, Any, str]] = []
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def link_remaining(evidence_id: str) -> None:
        barrier.wait()
        response = _link_note(client, note_id, [evidence_id])
        with lock:
            results.append(
                (
                    response.status_code,
                    response.headers.get("cache-control"),
                    response.json(),
                    response.text,
                )
            )

    threads = [
        threading.Thread(target=link_remaining, args=(evidence_ids[49],)),
        threading.Thread(target=link_remaining, args=(evidence_ids[50],)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
        assert not thread.is_alive()
    assert sorted(code for code, _cache, _body, _text in results) == [201, 409], results
    for code, cache_control, body, _text in results:
        assert cache_control == "no-store"
        if code == 409:
            assert body["detail"]["code"] == "note_evidence_limit"
    rows = _links(client, note_id)
    assert len(rows) == NOTE_EVIDENCE_MAX_LINKS
    assert rows[-1].ordinal == NOTE_EVIDENCE_MAX_LINKS - 1
    assert rows[-1].handle == f"e{NOTE_EVIDENCE_MAX_LINKS - 1}"
    assert rows[-1].evidence_id in {evidence_ids[49], evidence_ids[50]}


def test_note_evidence_unique_race_retries_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    note_id = _note(client)
    evidence = _evidence(client, "Race excerpt")
    initial = _link_note(client, note_id, [evidence["id"]])
    assert initial.status_code == 201

    original = evidence_service._load_note_evidence_links
    calls = {"count": 0}

    def miss_once(session: Any, *, note_id: str, profile_id: str) -> list[NoteEvidence]:
        calls["count"] += 1
        if calls["count"] == 1:
            return []
        return original(session, note_id=note_id, profile_id=profile_id)

    monkeypatch.setattr(evidence_service, "_load_note_evidence_links", miss_once)
    replay = _link_note(client, note_id, [evidence["id"]])
    assert replay.status_code == 200, replay.text
    assert calls["count"] == 2
    assert replay.json() == {
        "note_id": note_id,
        "created": 0,
        "links": [{"evidence_id": evidence["id"], "handle": "e0", "ordinal": 0}],
    }
    rows = _links(client, note_id)
    assert [(row.evidence_id, row.handle, row.ordinal) for row in rows] == [
        (evidence["id"], "e0", 0)
    ]


def test_note_evidence_atomic_rollback_and_link_constraints(client: TestClient) -> None:
    profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
    note_id = _note(client)
    first = _evidence(client, "First")
    second = _evidence(client, "Second")

    rejected = _link_note(client, note_id, [first["id"], str(uuid.uuid4())])
    assert rejected.status_code == 404
    assert rejected.json()["detail"]["code"] == "evidence_not_found"
    assert _links(client, note_id) == []

    linked = _link_note(client, note_id, [first["id"], second["id"]])
    assert linked.status_code == 201
    third = _evidence(client, "Third")
    second_profile = str(client.post("/api/v1/profiles", json={"name": "Other"}).json()["id"])
    foreign_evidence = _evidence(
        client,
        "Foreign",
        headers={"X-Profile-Id": second_profile},
    )

    duplicates = [
        NoteEvidence(
            profile_id=profile_id,
            note_id=note_id,
            evidence_id=third["id"],
            ordinal=0,
            handle="x0",
        ),
        NoteEvidence(
            profile_id=profile_id,
            note_id=note_id,
            evidence_id=first["id"],
            ordinal=7,
            handle="x7",
        ),
        NoteEvidence(
            profile_id=profile_id,
            note_id=note_id,
            evidence_id=third["id"],
            ordinal=8,
            handle="e0",
        ),
        NoteEvidence(
            profile_id=profile_id,
            note_id=note_id,
            evidence_id=foreign_evidence["id"],
            ordinal=9,
            handle="x9",
        ),
        NoteEvidence(
            profile_id=second_profile,
            note_id=note_id,
            evidence_id=first["id"],
            ordinal=9,
            handle="x9",
        ),
    ]
    for row in duplicates:
        with _factory(client)() as session:
            session.add(row)
            with pytest.raises(IntegrityError):
                session.flush()
            session.rollback()
    assert len(_links(client, note_id)) == 2


def test_note_evidence_auth_csrf_profile_and_body_cap(client: TestClient) -> None:
    note_id = _note(client)
    evidence = _evidence(client, "Auth excerpt")

    saved_csrf = client.headers.pop("X-CSRF-Token")
    try:
        missing_csrf = _link_note(client, note_id, [evidence["id"]])
    finally:
        client.headers["X-CSRF-Token"] = saved_csrf
    assert missing_csrf.status_code == 403
    assert missing_csrf.headers["x-request-id"]

    wrong_csrf = client.post(
        f"/api/v1/notes/{note_id}/evidence",
        json={"evidence_ids": [evidence["id"]]},
        headers={"X-CSRF-Token": "wrong-csrf-token"},
    )
    assert wrong_csrf.status_code == 403
    assert wrong_csrf.headers["x-request-id"]

    saved_profile = client.headers.pop("X-Profile-Id")
    try:
        missing_profile = _link_note(client, note_id, [evidence["id"]])
    finally:
        client.headers["X-Profile-Id"] = saved_profile
    assert missing_profile.status_code == 400
    assert missing_profile.headers["x-request-id"]

    wrong_profile = _link_note(
        client,
        note_id,
        [evidence["id"]],
        headers={"X-Profile-Id": "00000000-0000-0000-0000-000000000000"},
    )
    assert wrong_profile.status_code == 403
    assert wrong_profile.headers["x-request-id"]

    oversized_sentinel = "BODY-CAP-ECHO-SENTINEL"
    oversized = client.post(
        f"/api/v1/notes/{note_id}/evidence",
        json={"evidence_ids": [oversized_sentinel + "x" * 600_000]},
        headers={"X-Request-ID": "req-note-evidence-cap"},
    )
    assert oversized.status_code == 413, oversized.text
    assert oversized.headers["x-request-id"] == "req-note-evidence-cap"
    assert oversized.headers["cache-control"] == "no-store"
    assert oversized.json()["detail"]["code"] == "payload_too_large"
    assert oversized.json()["detail"]["request_id"] == "req-note-evidence-cap"
    assert oversized_sentinel not in oversized.text
    assert _links(client, note_id) == []

    def chunked_body() -> Iterator[bytes]:
        yield b'{"evidence_ids":["'
        for _ in range(10):
            yield b"a" * 65536
        yield b'"]}'

    chunked = client.post(
        f"/api/v1/notes/{note_id}/evidence",
        content=chunked_body(),
        headers={
            "Content-Type": "application/json",
            "X-Request-ID": "req-note-evidence-chunked-cap",
        },
    )
    assert chunked.status_code == 413, chunked.text
    assert chunked.headers["x-request-id"] == "req-note-evidence-chunked-cap"
    assert chunked.headers["cache-control"] == "no-store"
    assert chunked.json()["detail"]["code"] == "payload_too_large"
    assert chunked.json()["detail"]["request_id"] == "req-note-evidence-chunked-cap"
    assert "a" * 100 not in chunked.text
    assert _links(client, note_id) == []

    accepted = _link_note(client, note_id, [evidence["id"]])
    assert accepted.status_code == 201
    assert accepted.headers["cache-control"] == "no-store"


def test_note_evidence_unauthenticated_is_401(raw_client: TestClient) -> None:
    response = raw_client.post(
        f"/api/v1/notes/{uuid.uuid4()}/evidence",
        json={"evidence_ids": [str(uuid.uuid4())]},
    )
    assert response.status_code == 401
    assert response.headers["x-request-id"]
