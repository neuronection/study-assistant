"""Conversation persona pin/switch, pending HITL, regenerate and attribution."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import _settings, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from persona_helpers import enable_personas
from sqlalchemy import select
from test_chat_api import NoDescriber, NoEmbedder, ScriptedGateway

from app.domain.models import AiInteraction, ChatMessage, ChatProposal, Job
from app.main import create_app


def wait_for_assistant(client: TestClient, session_id: str, count: int = 1) -> list[dict[str, Any]]:
    deadline = time.monotonic() + 30
    messages: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        messages = client.get(f"/api/v1/chat/sessions/{session_id}/messages").json()
        if sum(1 for row in messages if row["role"] == "assistant") >= count:
            return messages
        time.sleep(0.05)
    raise AssertionError(f"assistant never replied; messages={messages!r}")


def enabled_client(tmp_path: Path, responses: list[str]) -> TestClient:
    gateway = ScriptedGateway(list(responses))
    app = create_app(
        _settings(tmp_path),
        gateway=gateway,
        embedder=NoEmbedder(),  # type: ignore[arg-type]
        describer=NoDescriber(),  # type: ignore[arg-type]
    )
    client = TestClient(app)
    with app.state.session_factory() as session:  # type: ignore[attr-defined]
        enable_personas(session)
    return client


def create_persona(client: TestClient, name: str, prompt: str = "Be brief.") -> dict[str, Any]:
    response = client.post(
        "/api/v1/personas",
        json={
            "name": name,
            "prompt_template": prompt,
            "response_language": "auto",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def switch(client: TestClient, session_id: str, persona_id: str) -> Any:
    return client.post(
        f"/api/v1/chat/sessions/{session_id}/persona",
        json={"persona_id": persona_id},
    )


def test_switch_applies_next_send_and_records_attribution(tmp_path: Path) -> None:
    client = enabled_client(tmp_path, ["First answer.", "Second answer."])
    with client:
        persona = create_persona(client, "Switch target")
        session_id = client.post("/api/v1/chat/sessions", json={}).json()["id"]
        switched = switch(client, session_id, persona["id"])
        assert switched.status_code == 200, switched.text
        assert switched.json()["persona_id"] == persona["id"]

        sent = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "Hello"},
        )
        assert sent.status_code == 200, sent.text
        messages = wait_for_assistant(client, session_id)
        trace = messages[-1]["trace"]["persona"]
        assert trace["id"] == persona["id"]
        assert trace["version_id"] == persona["current_version"]["id"]
        assert trace["prompt_hash"]

        app = client.app
        assert isinstance(app, FastAPI)
        with app.state.session_factory() as session:  # type: ignore[attr-defined]
            interaction = session.scalars(
                select(AiInteraction)
                .where(AiInteraction.context_id == session_id)
                .order_by(AiInteraction.created_at.desc())
            ).first()
            assert interaction is not None
            assert interaction.persona_id == persona["id"]
            assert interaction.persona_version_id == persona["current_version"]["id"]
            assert interaction.prompt_hash
            assert interaction.bound_tool_keys is not None
            assert interaction.tool_policy_hash
            assert interaction.skill_version_ids
            assert interaction.model == "fake-chat"


def test_regenerate_keeps_the_turn_version_after_a_publish(tmp_path: Path) -> None:
    client = enabled_client(tmp_path, ["Original answer.", "Regenerated answer."])
    with client:
        persona = create_persona(client, "Versioned", prompt="v1 overlay")
        session_id = client.post("/api/v1/chat/sessions", json={}).json()["id"]
        assert switch(client, session_id, persona["id"]).status_code == 200
        client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "First question"},
        )
        messages = wait_for_assistant(client, session_id)
        user_message_id = messages[0]["id"]
        original_version = messages[-1]["trace"]["persona"]["version_id"]

        published = client.patch(
            f"/api/v1/personas/{persona['id']}",
            json={"prompt_template": "v2 overlay"},
        )
        assert published.status_code == 200, published.text
        assert published.json()["current_version"]["id"] != original_version

        regenerated = client.post(f"/api/v1/chat/messages/{user_message_id}/regenerate")
        assert regenerated.status_code == 200, regenerated.text
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            messages = client.get(
                f"/api/v1/chat/sessions/{session_id}/messages"
            ).json()
            if messages and messages[-1]["markdown"] == "Regenerated answer.":
                break
            time.sleep(0.05)
        else:
            raise AssertionError(f"regenerated answer missing: {messages!r}")
        assert messages[-1]["trace"]["persona"]["version_id"] == original_version

        app = client.app
        assert isinstance(app, FastAPI)
        with app.state.session_factory() as session:  # type: ignore[attr-defined]
            job = session.scalars(
                select(Job).where(Job.type == "chat_turn").order_by(Job.created_at.desc())
            ).first()
            assert job is not None
            assert job.payload["persona_override"] == persona["id"]
            assert job.payload["persona_override_version"] == original_version


def test_regenerate_reuses_the_frozen_variable_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.platform import personas as persona_service

    first_now = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
    later_now = datetime(2026, 6, 1, 18, 30, tzinfo=UTC)
    monkeypatch.setattr(persona_service, "utcnow", lambda: first_now)

    client = enabled_client(tmp_path, ["First clock answer.", "Regenerated answer."])
    with client:
        created = client.post(
            "/api/v1/personas",
            json={
                "name": "Clock persona",
                "prompt_template": "It is {{now}}.",
                "variables_schema": {"now": {}},
            },
        )
        assert created.status_code == 201, created.text
        persona = created.json()
        session_id = client.post("/api/v1/chat/sessions", json={}).json()["id"]
        assert switch(client, session_id, persona["id"]).status_code == 200
        client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "What time?"},
        )
        messages = wait_for_assistant(client, session_id)
        first_trace = messages[-1]["trace"]["persona"]
        user_message_id = messages[0]["id"]
        assert first_trace["variable_snapshot"]["now"] == first_now.isoformat(
            timespec="seconds"
        )

        monkeypatch.setattr(persona_service, "utcnow", lambda: later_now)
        regenerated = client.post(f"/api/v1/chat/messages/{user_message_id}/regenerate")
        assert regenerated.status_code == 200, regenerated.text
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            messages = client.get(
                f"/api/v1/chat/sessions/{session_id}/messages"
            ).json()
            if messages and messages[-1]["markdown"] == "Regenerated answer.":
                break
            time.sleep(0.05)
        else:
            raise AssertionError(f"regenerated answer missing: {messages!r}")

        replay_trace = messages[-1]["trace"]["persona"]
        assert replay_trace["prompt_hash"] == first_trace["prompt_hash"]
        assert replay_trace["variable_snapshot"]["now"] == first_trace[
            "variable_snapshot"
        ]["now"]


def test_proposal_replay_uses_the_frozen_snapshot(tmp_path: Path) -> None:
    from app.domain.models import AiPersonaVersion
    from app.services.platform.personas import proposal_persona_replay

    client = enabled_client(tmp_path, ["ok"])
    with client:
        persona = create_persona(client, "Proposal persona")
        chat_session_id = client.post("/api/v1/chat/sessions", json={}).json()["id"]
        app = client.app
        assert isinstance(app, FastAPI)
        with app.state.session_factory() as session:  # type: ignore[attr-defined]
            version = session.get(AiPersonaVersion, persona["current_version"]["id"])
            assert version is not None
            message = ChatMessage(
                session_id=chat_session_id,
                role="assistant",
                blocks=[{"type": "text", "md": "host"}],
            )
            session.add(message)
            session.flush()
            proposal = ChatProposal(
                message_id=message.id,
                action="create_note",
                payload={"title": "x", "body_md": "y"},
                persona_version_id=version.id,
                persona_locale="en",
                variable_snapshot={"now": "2026-01-01T09:00:00+00:00"},
                bound_tool_keys=["CALC"],
            )
            session.add(proposal)
            session.commit()
            replay = proposal_persona_replay(session, proposal)
        assert replay["persona_override"] == persona["id"]
        assert replay["persona_override_version"] == persona["current_version"]["id"]
        assert replay["persona_override_snapshot"] == {
            "now": "2026-01-01T09:00:00+00:00"
        }


def test_pending_hitl_blocks_switch_until_resolved(tmp_path: Path) -> None:
    client = enabled_client(tmp_path, ["ok"])
    with client:
        first = create_persona(client, "First")
        second = create_persona(client, "Second")
        session_id = client.post("/api/v1/chat/sessions", json={}).json()["id"]
        assert switch(client, session_id, first["id"]).status_code == 200

        app = client.app
        assert isinstance(app, FastAPI)
        with app.state.session_factory() as session:  # type: ignore[attr-defined]
            message = ChatMessage(
                session_id=session_id,
                role="assistant",
                blocks=[{"type": "text", "md": "card host"}],
            )
            session.add(message)
            session.flush()
            proposal = ChatProposal(
                message_id=message.id,
                action="create_note",
                payload={"title": "Pending", "body_md": "body"},
                status="proposed",
            )
            session.add(proposal)
            session.commit()
            proposal_id = proposal.id

        blocked = switch(client, session_id, second["id"])
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["detail"]["code"] == "pending_hitl"

        with app.state.session_factory() as session:  # type: ignore[attr-defined]
            row = session.get(ChatProposal, proposal_id)
            assert row is not None
            row.status = "dismissed"
            session.commit()
        assert switch(client, session_id, second["id"]).status_code == 200


def test_deleted_persona_blocks_switch_and_send(tmp_path: Path) -> None:
    client = enabled_client(tmp_path, ["ignored"])
    with client:
        persona = create_persona(client, "Doomed")
        session_id = client.post("/api/v1/chat/sessions", json={}).json()["id"]
        assert switch(client, session_id, persona["id"]).status_code == 200
        assert client.delete(f"/api/v1/personas/{persona['id']}").status_code == 204

        blocked = switch(client, session_id, persona["id"])
        assert blocked.status_code == 409
        assert blocked.json()["detail"]["code"] == "persona_unavailable"

        send = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "still there?"},
        )
        assert send.status_code == 409, send.text
        assert send.json()["detail"]["code"] == "persona_unavailable"


def test_foreign_profile_cannot_be_pinned(tmp_path: Path) -> None:
    client = enabled_client(tmp_path, ["ok"])
    with client:
        app = client.app
        assert isinstance(app, FastAPI)
        cookie, csrf, profile = mint_session(app, email="peer@study.local", is_admin=False)
        peer = TestClient(
            app,
            headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
        )
        peer_persona = create_persona(peer, "Peer private")
        session_id = client.post("/api/v1/chat/sessions", json={}).json()["id"]
        response = switch(client, session_id, peer_persona["id"])
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "persona_not_found"


