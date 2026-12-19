from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from test_chat_api import NoDescriber, NoEmbedder, ScriptedGateway, wait_for_assistant

from app.ai.gateway import StreamChunk
from app.ai.types import Message as AIMessage
from app.ai.types import ResolvedModel
from app.core.config import Settings
from app.domain.models import (
    ChatMessage,
    ChatMessageEvidence,
    ChatSession,
    Chunk,
    Concept,
    Extraction,
    Material,
    MaterialLink,
    NodeConcept,
    Note,
    StudyEvidence,
)
from app.main import create_app
from app.services.knowledge.context import ContextResolver
from app.services.platform.evidence import (
    EVIDENCE_BEGIN_MARKER,
    EVIDENCE_END_MARKER,
    EVIDENCE_ISOLATED_RULE,
    EVIDENCE_SYSTEM_INSTRUCTION,
)
from app.services.platform.evidence_approvals import (
    THEORY_MAX_PASSAGES,
    THEORY_MAX_QUERY_CHARS,
)
from app.services.platform.skills import SkillService
from app.storage.fts import sync_material_fts


class RecordingGateway(ScriptedGateway):
    def __init__(self, responses: list[str]) -> None:
        super().__init__(responses)
        self.bound_history: list[frozenset[str] | None] = []

    def resolve(
        self, task: str, course_id: str | None = None, *, owner_user_id: str | None = None
    ) -> ResolvedModel:
        return ResolvedModel(
            provider_id="1",
            provider_type="openai_compatible",
            base_url="http://localhost/v1",
            external_id="fake-chat",
            label="fake-chat",
            caps=["text", "tools"],
            api_key=None,
        )

    def resolve_chain(
        self, task: str, course_id: str | None = None, *, owner_user_id: str | None = None
    ) -> list[ResolvedModel]:
        return [self.resolve(task, course_id)]

    def stream_events(
        self,
        task: str,
        messages: list[AIMessage],
        model: Any = None,
        course_id: str | None = None,
        bound_tool_keys: frozenset[str] | None = None,
        *,
        owner_user_id: str | None = None,
    ) -> Iterator[StreamChunk]:
        self.bound_history.append(bound_tool_keys)
        text = self.generate(task, messages, model)
        for index in range(0, len(text), 8):
            yield StreamChunk("text", text[index : index + 8])


class ForbiddenEmbedder:
    def __init__(self, *, return_none: bool = False) -> None:
        self.calls = 0
        self.return_none = return_none

    def embed(self, texts: list[str]) -> tuple[str, list[list[float]]] | None:
        self.calls += 1
        if self.return_none:
            return None
        raise AssertionError("embedder must not be called")


def _make_client(
    tmp_path: Path, responses: list[str], *, embedder: Any | None = None
) -> tuple[TestClient, RecordingGateway, Any]:
    gateway = RecordingGateway(responses)
    app = create_app(
        Settings(
            data_dir=tmp_path,
            config_dir=tmp_path / "config",
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
        ),
        gateway=gateway,
        embedder=embedder if embedder is not None else NoEmbedder(),  # type: ignore[arg-type]
        describer=NoDescriber(),  # type: ignore[arg-type]
    )
    return TestClient(app), gateway, app


def _factory(client: TestClient) -> Any:
    return cast(Any, client.app).state.session_factory


def _profile_id(client: TestClient) -> str:
    return str(client.get("/api/v1/profiles").json()[0]["id"])


def _disable_embeddings(client: TestClient) -> None:
    response = client.put("/api/v1/profiles/preferences", json={"use_embeddings": False})
    assert response.status_code == 200, response.text


def _seed_nodes(client: TestClient, course_id: str) -> tuple[str, str]:
    from app.services.knowledge.tree import TreeService

    with _factory(client)() as db:
        tree = TreeService(db)
        root = tree.ensure_root(course_id)
        chapter = tree.create_node(course_id, root.id, "Derivatives", summary="Rates of change")
        other = tree.create_node(course_id, root.id, "Limits", summary="Approach values")
        db.commit()
        return chapter.id, other.id


def _seed_material(
    client: TestClient,
    *,
    profile_id: str,
    course_id: str,
    title: str,
    markdown: str,
    chunk_texts: list[str] | None = None,
    node_id: str | None = None,
    concepts: list[str] | None = None,
) -> dict[str, Any]:
    with _factory(client)() as db:
        material = Material(
            profile_id=profile_id,
            course_id=course_id,
            kind="pdf",
            title=title,
            filename=f"{title[:40]}.pdf",
            status="ready",
        )
        db.add(material)
        db.flush()
        extraction = Extraction(
            material_id=material.id, extractor="test", markdown=markdown, blocks=[]
        )
        db.add(extraction)
        db.flush()
        chunks: list[Chunk] = []
        for ordinal, text in enumerate(chunk_texts or [markdown]):
            chunk = Chunk(extraction_id=extraction.id, ordinal=ordinal, text=text)
            db.add(chunk)
            chunks.append(chunk)
        if node_id is not None:
            db.add(
                MaterialLink(
                    course_id=course_id,
                    node_id=node_id,
                    material_id=material.id,
                )
            )
            for name in concepts or []:
                concept = db.scalar(
                    select(Concept).where(Concept.course_id == course_id, Concept.name == name)
                )
                if concept is None:
                    concept = Concept(course_id=course_id, name=name)
                    db.add(concept)
                    db.flush()
                db.add(NodeConcept(node_id=node_id, concept_id=concept.id))
        sync_material_fts(db, material, markdown)
        db.commit()
        return {
            "material_id": material.id,
            "extraction_id": extraction.id,
            "chunk_ids": [chunk.id for chunk in chunks],
        }


def _setup_course(
    client: TestClient,
    *,
    title: str = "Calculus",
    node_scoped: bool = False,
    disable_embeddings: bool = True,
) -> dict[str, Any]:
    course = client.post("/api/v1/courses", json={"title": title}).json()
    chapter_id, other_id = _seed_nodes(client, course["id"])
    if disable_embeddings:
        _disable_embeddings(client)
    session_payload: dict[str, Any] = {"course_id": course["id"]}
    if node_scoped:
        session_payload["node_id"] = chapter_id
    session = client.post("/api/v1/chat/sessions", json=session_payload).json()
    return {
        "course_id": course["id"],
        "chapter_id": chapter_id,
        "other_id": other_id,
        "session_id": session["id"],
    }


def _preview_theory(
    client: TestClient,
    session_id: str,
    *,
    text: str = "derivative",
    question: str = "Explain derivative",
    mode: str = "fresh",
    exclude_chunk_ids: list[str] | None = None,
) -> Any:
    return client.post(
        "/api/v1/evidence/preview",
        json={
            "chat_session_id": session_id,
            "mode": mode,
            "intent": "theory",
            "input": {"kind": "text", "text": text, "label": "Selection"},
            "retention": "excerpt",
            "question": question,
            "exclude_chunk_ids": exclude_chunk_ids or [],
        },
    )


def _send_theory(
    client: TestClient,
    session_id: str,
    *,
    token: str,
    text: str = "derivative",
    question: str = "Explain derivative",
    mode: str = "fresh",
) -> Any:
    return client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        json={
            "content": question,
            "mode": mode,
            "intent": "theory",
            "input": {"kind": "text", "text": text, "label": "Selection"},
            "retention": "excerpt",
            "approval_token": token,
        },
    )


def test_theory_preview_scope_links_and_approval_binding(tmp_path: Path) -> None:
    client, _gateway, _app = _make_client(tmp_path, ["Theory answer [1]"])
    with client:
        setup = _setup_course(client, node_scoped=True)
        profile_id = _profile_id(client)
        inside = _seed_material(
            client,
            profile_id=profile_id,
            course_id=setup["course_id"],
            title="Derivative rules",
            markdown="derivative chain rule explanation unique-theory-passage",
            node_id=setup["chapter_id"],
            concepts=["Chain rule", "Derivative"],
        )
        outside = _seed_material(
            client,
            profile_id=profile_id,
            course_id=setup["course_id"],
            title="Outside node",
            markdown="derivative outside node should not appear",
            node_id=setup["other_id"],
        )
        response = _preview_theory(client, setup["session_id"])
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["approval_token"]
        assert body["course_id"] == setup["course_id"]
        assert body["node_id"] == setup["chapter_id"]
        theory = body["theory"]
        assert theory["retrieval_status"] == "ok"
        assert theory["degraded_reason"] is None
        assert theory["excluded_count"] == 0
        assert theory["omitted_due_to_budget"] == 0
        assert 1 <= len(theory["passages"]) <= THEORY_MAX_PASSAGES
        passage = theory["passages"][0]
        assert passage["handle"] == "p1"
        assert passage["chunk_id"] in inside["chunk_ids"]
        assert passage["material_id"] == inside["material_id"]
        assert passage["title"] == "Derivative rules"
        assert passage["locator"] == {
            "coordinate_space": "chunk",
            "chunk_id": passage["chunk_id"],
        }
        assert "unique-theory-passage" in passage["excerpt"]
        assert passage["truncated"] is False
        assert passage["verification_state"] == "exact"
        assert {entry["title"] for entry in passage["linked_nodes"]} == {"Derivatives"}
        assert {entry["name"] for entry in passage["linked_concepts"]} == {
            "Chain rule",
            "Derivative",
        }
        assert outside["material_id"] not in {entry["material_id"] for entry in theory["passages"]}
        record = cast(Any, client.app).state.evidence_approvals.peek(body["approval_token"])
        assert record.intent == "theory"
        assert record.theory_passages
        assert record.theory_set_digest


def test_theory_foreign_course_hidden_404(tmp_path: Path) -> None:
    client, _gateway, _app = _make_client(tmp_path, ["answer"])
    with client:
        setup = _setup_course(client, node_scoped=False)
        second_profile = client.post("/api/v1/profiles", json={"name": "Other"}).json()
        foreign_course = client.post(
            "/api/v1/courses",
            headers={"X-Profile-Id": second_profile["id"]},
            json={"title": "Foreign"},
        ).json()
        with _factory(client)() as db:
            chat_session = db.get(ChatSession, setup["session_id"])
            assert chat_session is not None
            chat_session.course_id = foreign_course["id"]
            chat_session.node_id = None
            db.commit()
        response = _preview_theory(client, setup["session_id"])
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "course_not_found"


def test_theory_query_is_bounded_to_500_code_points(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _gateway, _app = _make_client(tmp_path, ["answer"])
    with client:
        setup = _setup_course(client)
        profile_id = _profile_id(client)
        _seed_material(
            client,
            profile_id=profile_id,
            course_id=setup["course_id"],
            title="Derivative",
            markdown="derivative chain rule",
        )
        captured: dict[str, Any] = {}
        original = ContextResolver.resolve

        def spy(self: Any, spec: Any, *args: Any, **kwargs: Any) -> Any:
            captured["query"] = spec.query
            captured["max_chunks"] = spec.max_chunks
            return original(self, spec, *args, **kwargs)

        monkeypatch.setattr(ContextResolver, "resolve", spy)
        long_text = "derivative " + "word " * 900
        response = _preview_theory(
            client,
            setup["session_id"],
            text=long_text,
            question="question " * 400,
            exclude_chunk_ids=["a", "b", "c"],
        )
        assert response.status_code == 200
        query = captured["query"]
        assert isinstance(query, str)
        assert len(query) <= THEORY_MAX_QUERY_CHARS
        assert query == query[:500]
        assert captured["max_chunks"] == min(32, 6 + 3)


def test_theory_empty_unavailable_and_exclusions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _gateway, _app = _make_client(tmp_path, ["answer"])
    with client:
        setup = _setup_course(client)
        profile_id = _profile_id(client)
        empty = _preview_theory(client, setup["session_id"])
        assert empty.status_code == 200
        body = empty.json()
        assert body["approval_token"] is None
        assert body["theory"]["retrieval_status"] == "empty"
        assert body["theory"]["passages"] == []
        assert body["theory"]["degraded_reason"] is None

        inside = _seed_material(
            client,
            profile_id=profile_id,
            course_id=setup["course_id"],
            title="Derivative rules",
            markdown="derivative chain rule explanation",
        )
        excluded = _preview_theory(
            client,
            setup["session_id"],
            exclude_chunk_ids=inside["chunk_ids"],
        )
        assert excluded.status_code == 200
        excluded_body = excluded.json()
        assert excluded_body["theory"]["excluded_count"] == 1
        assert excluded_body["theory"]["passages"] == []
        assert excluded_body["approval_token"] is None
        unknown_exclude = _preview_theory(
            client,
            setup["session_id"],
            exclude_chunk_ids=["00000000-0000-0000-0000-000000000000"],
        )
        assert unknown_exclude.status_code == 200
        assert unknown_exclude.json()["theory"]["excluded_count"] == 0
        assert unknown_exclude.json()["theory"]["retrieval_status"] == "ok"

        def raise_storage(self: Any, spec: Any, *args: Any, **kwargs: Any) -> Any:
            raise SQLAlchemyError("index unavailable")

        with monkeypatch.context() as patch:
            patch.setattr(ContextResolver, "resolve", raise_storage)
            unavailable = _preview_theory(client, setup["session_id"])
        assert unavailable.status_code == 200
        assert unavailable.json()["approval_token"] is None
        assert unavailable.json()["theory"]["retrieval_status"] == "unavailable"
        assert unavailable.json()["theory"]["degraded_reason"] == "retrieval_unavailable"

        import app.services.knowledge.context as context_module

        def fts_failed(
            session: Any,
            query: str,
            embed_query: Any,
            **kwargs: Any,
        ) -> list[dict[str, Any]]:
            diagnostics = kwargs.get("diagnostics")
            if diagnostics is not None:
                diagnostics["fts_failed"] = True
            return []

        with monkeypatch.context() as patch:
            patch.setattr(context_module, "retrieve_chunks_hybrid", fts_failed)
            broken = _preview_theory(client, setup["session_id"])
        assert broken.status_code == 200
        assert broken.json()["theory"]["retrieval_status"] == "unavailable"
        assert broken.json()["theory"]["degraded_reason"] == "keyword_index_unavailable"
        assert broken.json()["approval_token"] is None
        assert THEORY_MAX_PASSAGES == 6


def test_theory_embedding_warning_classification(tmp_path: Path) -> None:
    embedder = ForbiddenEmbedder(return_none=True)
    client, _gateway, _app = _make_client(tmp_path, ["answer"], embedder=embedder)
    with client:
        setup = _setup_course(client, disable_embeddings=False)
        profile_id = _profile_id(client)
        response = _preview_theory(client, setup["session_id"])
        assert response.status_code == 200
        assert response.json()["theory"]["retrieval_status"] == "empty"
        assert response.json()["theory"]["degraded_reason"] is None
        _seed_material(
            client,
            profile_id=profile_id,
            course_id=setup["course_id"],
            title="Derivative rules",
            markdown="derivative chain rule explanation",
        )
        response2 = _preview_theory(client, setup["session_id"])
        assert response2.status_code == 200
        theory = response2.json()["theory"]
        assert embedder.calls >= 1
        assert theory["retrieval_status"] == "ok"
        assert theory["degraded_reason"] == "embeddings_unavailable"
        assert response2.json()["approval_token"]
        empty_warning = _preview_theory(
            client,
            setup["session_id"],
            text="unmatchedword",
            question="unmatchedword",
        )
        assert empty_warning.status_code == 200
        assert empty_warning.json()["theory"]["retrieval_status"] == "empty"
        assert empty_warning.json()["theory"]["degraded_reason"] == "embeddings_unavailable"


def test_theory_passage_cap_and_safe_labels_and_truncation(tmp_path: Path) -> None:
    client, _gateway, _app = _make_client(tmp_path, ["answer"])
    with client:
        setup = _setup_course(client)
        profile_id = _profile_id(client)
        normal_chunks = []
        for index in range(7):
            seeded = _seed_material(
                client,
                profile_id=profile_id,
                course_id=setup["course_id"],
                title=f"Derivative {index}",
                markdown=f"derivative material {index}",
            )
            normal_chunks.extend(seeded["chunk_ids"])
        capped = _preview_theory(client, setup["session_id"])
        assert capped.status_code == 200
        passages = capped.json()["theory"]["passages"]
        assert len(passages) <= THEORY_MAX_PASSAGES
        assert len(passages) == THEORY_MAX_PASSAGES
        assert [entry["handle"] for entry in passages] == [
            f"p{index}" for index in range(1, len(passages) + 1)
        ]
        # Basic linked node/concept absent when unbounded and no rows.
        assert all(entry["linked_nodes"] == [] for entry in passages)
        assert all(entry["linked_concepts"] == [] for entry in passages)

    client2, _gw2, _app2 = _make_client(tmp_path / "labels", ["answer"])
    with client2:
        setup = _setup_course(client2)
        profile_id = _profile_id(client2)
        unsafe = _seed_material(
            client2,
            profile_id=profile_id,
            course_id=setup["course_id"],
            title="\u202e\x00\ufeff" + "x" * 400,
            markdown="derivative unsafe title " + "y" * 20000,
            chunk_texts=["derivative unsafe title " + "y" * 20000],
        )
        response = _preview_theory(client2, setup["session_id"])
        assert response.status_code == 200
        passage = response.json()["theory"]["passages"][0]
        assert len(passage["safe_label"]) <= 300
        assert "\u202e" not in passage["safe_label"]
        assert "\x00" not in passage["safe_label"]
        assert passage["truncated"] is True
        assert passage["verification_state"] == "normalized"
        assert len(passage["excerpt"]) <= 1200
        stored = (
            cast(Any, client2.app)
            .state.evidence_approvals.peek(response.json()["approval_token"])
            .theory_passages[0]
        )
        assert len(stored["text"].encode("utf-8")) <= 16000
        assert stored["verification_state"] == "normalized"
        assert stored["chunk_id"] == unsafe["chunk_ids"][0]

        fallback = _seed_material(
            client2,
            profile_id=profile_id,
            course_id=setup["course_id"],
            title="\u202e\x00",
            markdown="derivative fallback title",
        )
        response2 = _preview_theory(
            client2,
            setup["session_id"],
            text="derivative fallback",
            question="fallback",
            exclude_chunk_ids=unsafe["chunk_ids"],
        )
        assert response2.status_code == 200
        titles = {entry["title"] for entry in response2.json()["theory"]["passages"]}
        assert "Course passage" in titles
        assert fallback["material_id"] in {
            entry["material_id"] for entry in response2.json()["theory"]["passages"]
        }


def test_theory_send_persists_passages_prompt_once_and_citations(tmp_path: Path) -> None:
    client, gateway, _app = _make_client(tmp_path, ["Theory answer citing [1] and the selection."])
    with client:
        setup = _setup_course(client)
        profile_id = _profile_id(client)
        seeded = _seed_material(
            client,
            profile_id=profile_id,
            course_id=setup["course_id"],
            title="Derivative rules",
            markdown="derivative unique-theory-passage-text",
            node_id=setup["chapter_id"],
            concepts=["Chain rule"],
        )
        preview = _preview_theory(client, setup["session_id"])
        assert preview.status_code == 200, preview.text
        preview_body = preview.json()
        token = preview_body["approval_token"]
        assert token
        sent = _send_theory(client, setup["session_id"], token=token)
        assert sent.status_code == 200, sent.text
        message_body = sent.json()["user_message"]
        message_id = message_body["id"]
        assert [link["handle"] for link in message_body["evidence"]] == ["sel", "p1"]
        passage_link = message_body["evidence"][1]
        assert passage_link["evidence"]["evidence_kind"] == "material"
        assert passage_link["evidence"]["material_id"] == seeded["material_id"]
        assert passage_link["evidence"]["verification_state"] == "exact"
        assert "quote_mac" not in passage_link["evidence"]
        messages = wait_for_assistant(client, setup["session_id"])
        assistant = messages[-1]
        assert assistant["citations"]
        citation = assistant["citations"][0]
        assert citation["index"] == 1
        assert citation["handle"] == "p1"
        assert citation["evidence_id"] == passage_link["evidence"]["id"]

        prompt_text = "\n".join(str(message.content) for message in gateway.calls[0])
        system_text = next(
            str(message.content) for message in gateway.calls[0] if message.role == "system"
        )
        assert prompt_text.count("unique-theory-passage-text") == 1
        assert prompt_text.count("Selection") >= 1
        assert "derivative" in prompt_text
        assert prompt_text.count("[1]") >= 1
        assert EVIDENCE_BEGIN_MARKER in prompt_text
        assert EVIDENCE_END_MARKER in prompt_text
        assert EVIDENCE_ISOLATED_RULE in system_text
        assert EVIDENCE_SYSTEM_INSTRUCTION in system_text
        assert gateway.bound_history == [frozenset()]

        with _factory(client)() as db:
            rows = list(db.scalars(select(StudyEvidence)))
            assert len(rows) == 2
            kinds = {row.evidence_kind for row in rows}
            assert kinds == {"paste", "material"}
            material_row = next(row for row in rows if row.evidence_kind == "material")
            assert material_row.material_id == seeded["material_id"]
            assert material_row.locator == {
                "coordinate_space": "chunk",
                "chunk_id": seeded["chunk_ids"][0],
            }
            assert material_row.verification_state == "exact"
            assert material_row.quote_mac is not None
            stored_message = db.get(ChatMessage, message_id)
            assert stored_message is not None
            assert stored_message.turn_mode == "fresh"
            assert stored_message.intent == "theory"
            assert stored_message.approved_provider_digest
            links = list(
                db.scalars(
                    select(ChatMessageEvidence)
                    .where(ChatMessageEvidence.message_id == message_id)
                    .order_by(ChatMessageEvidence.ordinal)
                )
            )
            assert [link.handle for link in links] == ["sel", "p1"]


def test_theory_source_change_at_send_is_stale_and_token_not_consumed(
    tmp_path: Path,
) -> None:
    client, _gateway, _app = _make_client(tmp_path, ["Theory answer [1]", "Theory answer [1]"])
    with client:
        setup = _setup_course(client)
        profile_id = _profile_id(client)
        seeded = _seed_material(
            client,
            profile_id=profile_id,
            course_id=setup["course_id"],
            title="Derivative rules",
            markdown="derivative original theory text",
        )
        preview = _preview_theory(client, setup["session_id"])
        token = preview.json()["approval_token"]
        assert token
        with _factory(client)() as db:
            chunk = db.get(Chunk, seeded["chunk_ids"][0])
            assert chunk is not None
            chunk.text = "derivative changed theory text"
            db.commit()
        stale = _send_theory(client, setup["session_id"], token=token)
        assert stale.status_code == 409
        assert stale.json()["detail"]["code"] == "approval_stale"
        with _factory(client)() as db:
            chunk = db.get(Chunk, seeded["chunk_ids"][0])
            assert chunk is not None
            chunk.text = "derivative original theory text"
            db.commit()
        ok = _send_theory(client, setup["session_id"], token=token)
        assert ok.status_code == 200, ok.text
        wait_for_assistant(client, setup["session_id"])

        second = _preview_theory(client, setup["session_id"])
        token2 = second.json()["approval_token"]
        assert token2
        with _factory(client)() as db:
            material = db.get(Material, seeded["material_id"])
            assert material is not None
            material.title = "Changed title"
            db.commit()
        stale_title = _send_theory(client, setup["session_id"], token=token2)
        assert stale_title.status_code == 409
        assert stale_title.json()["detail"]["code"] == "approval_stale"


def test_theory_budget_discloses_truncation_and_omission_and_job_stays_bounded(
    tmp_path: Path,
) -> None:
    client, gateway, app = _make_client(tmp_path, ["Bounded answer [1]"])
    with client:
        setup = _setup_course(client)
        profile_id = _profile_id(client)
        titles: dict[int, str] = {}
        texts: dict[int, str] = {}
        for index in range(6):
            prefix = f"budgettheory PASSAGE-{index} "
            chunk_text = prefix + "z" * (16000 - len(prefix))
            title = f"BUDGETTITLE-{index} " + "😀" * 290
            titles[index] = title
            texts[index] = chunk_text
            _seed_material(
                client,
                profile_id=profile_id,
                course_id=setup["course_id"],
                title=title,
                markdown=chunk_text,
                chunk_texts=[chunk_text],
            )
        selection = "budgettheory " + "s" * (65536 - len("budgettheory "))
        response = _preview_theory(
            client,
            setup["session_id"],
            text=selection,
            question="budgettheory question",
        )
        assert response.status_code == 200, response.text
        body = response.json()
        theory = body["theory"]
        budget = body["budget"]
        assert budget["prompt_allocated_bytes"] <= 32768
        assert budget["truncated_selection"] is True
        assert theory["retrieval_status"] == "ok"
        included = theory["passages"]
        assert 1 <= len(included) < 6
        assert theory["omitted_due_to_budget"] == 6 - len(included)
        assert theory["omitted_due_to_budget"] > 0
        assert budget["prompt_omitted"] is True
        assert budget["prompt_omitted_count"] == theory["omitted_due_to_budget"]
        assert [passage["handle"] for passage in included] == [
            f"p{index}" for index in range(1, len(included) + 1)
        ]
        included_titles = {passage["title"] for passage in included}
        index_by_key = {f"BUDGETTITLE-{index}": index for index in titles}
        included_keys = {passage["title"].split()[0] for passage in included}
        included_indices = [index_by_key[key] for key in included_keys]
        omitted_rows = [
            (index, title, texts[index])
            for index, title in titles.items()
            if f"BUDGETTITLE-{index}" not in included_keys
        ]
        assert len(omitted_rows) == theory["omitted_due_to_budget"]
        token = body["approval_token"]
        assert token
        record = app.state.evidence_approvals.peek(token)
        assert [passage["handle"] for passage in record.theory_passages] == [
            f"p{index}" for index in range(1, len(included) + 1)
        ]
        record_titles = {passage["title"] for passage in record.theory_passages}
        assert record_titles == included_titles
        for _index, title, _text in omitted_rows:
            assert title not in record_titles
        sent = _send_theory(
            client,
            setup["session_id"],
            token=token,
            text=selection,
            question="budgettheory question",
        )
        assert sent.status_code == 200, sent.text
        messages = wait_for_assistant(client, setup["session_id"])
        assert not (messages[-1].get("state") or {}).get("turn_failed")
        prompt_text = "\n".join(str(message.content) for message in gateway.calls[0])
        assert "[excerpt truncated:" in prompt_text
        assert prompt_text.count("budgettheory") >= 1
        assert len(prompt_text.encode("utf-8")) <= 65536
        for index in included_indices:
            assert f"PASSAGE-{index}" in prompt_text
        for index, _title, _text in omitted_rows:
            assert f"PASSAGE-{index}" not in prompt_text


def test_theory_continue_includes_history_but_stays_isolated(tmp_path: Path) -> None:
    client, gateway, _app = _make_client(tmp_path, ["Continue theory answer [1]"])
    with client:
        setup = _setup_course(client)
        profile_id = _profile_id(client)
        _seed_material(
            client,
            profile_id=profile_id,
            course_id=setup["course_id"],
            title="Derivative rules",
            markdown="derivative continue theory passage",
        )
        with _factory(client)() as db:
            session_row = db.get(ChatSession, setup["session_id"])
            assert session_row is not None
            previous_user = ChatMessage(
                session_id=setup["session_id"],
                profile_id=profile_id,
                role="user",
                blocks=[{"type": "text", "md": "OLD-THEORY-HISTORY-USER"}],
            )
            db.add(previous_user)
            db.flush()
            previous_assistant = ChatMessage(
                session_id=setup["session_id"],
                profile_id=profile_id,
                role="assistant",
                blocks=[{"type": "text", "md": "OLD-THEORY-HISTORY-ASSISTANT"}],
                parent_id=previous_user.id,
            )
            db.add(previous_assistant)
            db.flush()
            previous_user.active_child_id = previous_assistant.id
            session_row.active_root_id = previous_user.id
            db.add(
                Note(
                    profile_id=profile_id,
                    course_id=setup["course_id"],
                    title="THEORY-SECRET-NOTE",
                    body=[{"type": "text", "md": "THEORY-SECRET-NOTE-BODY"}],
                )
            )
            db.commit()
            previous_assistant_id = previous_assistant.id
        preview = _preview_theory(client, setup["session_id"], mode="continue")
        assert preview.status_code == 200
        token = preview.json()["approval_token"]
        assert token
        sent = _send_theory(client, setup["session_id"], token=token, mode="continue")
        assert sent.status_code == 200, sent.text
        deadline = time.monotonic() + 5
        messages: list[dict[str, Any]] = []
        while time.monotonic() < deadline:
            messages = client.get(f"/api/v1/chat/sessions/{setup['session_id']}/messages").json()
            if (
                messages
                and messages[-1]["role"] == "assistant"
                and messages[-1]["id"] != previous_assistant_id
            ):
                break
            time.sleep(0.05)
        prompt_text = "\n".join(str(message.content) for message in gateway.calls[-1])
        assert "OLD-THEORY-HISTORY-USER" in prompt_text
        assert "OLD-THEORY-HISTORY-ASSISTANT" in prompt_text
        assert "continue theory passage" in prompt_text
        assert "THEORY-SECRET-NOTE" not in prompt_text
        assert gateway.bound_history == [frozenset()]


def test_theory_refills_valid_passages_after_stale_candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from app.services.platform.evidence_turns import retrieve_theory_passages

    client, _gateway, _app = _make_client(tmp_path, ["answer"])
    with client:
        setup = _setup_course(client)
        profile_id = _profile_id(client)
        chunk_ids: list[str] = []
        for index in range(6):
            seeded = _seed_material(
                client,
                profile_id=profile_id,
                course_id=setup["course_id"],
                title=f"Rule {index}",
                markdown=f"derivative refill passage number {index}",
            )
            chunk_ids.append(seeded["chunk_ids"][0])
        stale_chunk_id = "00000000-0000-4000-8000-000000000123"
        captured: dict[str, Any] = {}

        def fake_resolve(self: Any, spec: Any, *args: Any, **kwargs: Any) -> Any:
            captured["max_chunks"] = spec.max_chunks
            return SimpleNamespace(
                materials=[object()],
                chunks=[{"chunk_id": stale_chunk_id}]
                + [{"chunk_id": chunk_id} for chunk_id in chunk_ids],
            )

        monkeypatch.setattr(ContextResolver, "resolve", fake_resolve)
        with _factory(client)() as db:
            result = retrieve_theory_passages(
                db,
                profile_id=profile_id,
                course_id=setup["course_id"],
                node_id=None,
                query="derivative",
                exclude_chunk_ids=["unknown-exclude"],
                embedder=ForbiddenEmbedder(),
                use_embeddings=False,
            )
        assert captured["max_chunks"] == min(32, 6 + 1)
        assert result.retrieval_status == "ok"
        assert [passage.handle for passage in result.passages] == [
            f"p{index}" for index in range(1, 7)
        ]
        assert {passage.chunk_id for passage in result.passages} == set(chunk_ids)


def test_custom_chat_skill_cannot_disable_isolated_citation_validation(
    tmp_path: Path,
) -> None:
    client, gateway, _app = _make_client(
        tmp_path,
        ["Uncited theory answer.", "Grounded theory [1].", "Bad fresh [1].", "Clean fresh."],
    )
    with client:
        setup = _setup_course(client)
        profile_id = _profile_id(client)
        _seed_material(
            client,
            profile_id=profile_id,
            course_id=setup["course_id"],
            title="Derivative rules",
            markdown="derivative custom skill citation passage",
        )
        with _factory(client)() as db:
            SkillService(db).save_version(
                "chat.answer",
                scope_type="course",
                scope_ref=setup["course_id"],
                system_template="Custom isolated answer.",
                contract={"citation_if_context": False},
            )
            db.commit()
        preview = _preview_theory(client, setup["session_id"])
        assert preview.status_code == 200, preview.text
        token = preview.json()["approval_token"]
        assert token
        sent = _send_theory(client, setup["session_id"], token=token)
        assert sent.status_code == 200, sent.text
        theory_messages = wait_for_assistant(client, setup["session_id"])
        theory_assistant = theory_messages[-1]
        assert theory_assistant["blocks"][0]["md"] == "Grounded theory [1]."
        assert theory_assistant["trace"]["repair_rounds"] == 1

        fresh_preview_response = client.post(
            "/api/v1/evidence/preview",
            json={
                "chat_session_id": setup["session_id"],
                "mode": "fresh",
                "intent": "ask",
                "input": {
                    "kind": "text",
                    "text": "Fresh selection text",
                    "label": "Selection",
                },
                "retention": "excerpt",
                "question": "Fresh question",
            },
        )
        assert fresh_preview_response.status_code == 200, fresh_preview_response.text
        fresh_token = fresh_preview_response.json()["approval_token"]
        assert fresh_token
        fresh_sent = client.post(
            f"/api/v1/chat/sessions/{setup['session_id']}/messages",
            json={
                "content": "Fresh question",
                "mode": "fresh",
                "intent": "ask",
                "input": {"kind": "text", "text": "Fresh selection text", "label": "Selection"},
                "retention": "excerpt",
                "approval_token": fresh_token,
            },
        )
        assert fresh_sent.status_code == 200, fresh_sent.text
        previous_assistant = theory_assistant["id"]
        deadline = time.monotonic() + 5
        fresh_messages: list[dict[str, Any]] = []
        while time.monotonic() < deadline:
            fresh_messages = client.get(
                f"/api/v1/chat/sessions/{setup['session_id']}/messages"
            ).json()
            if (
                fresh_messages
                and fresh_messages[-1]["role"] == "assistant"
                and fresh_messages[-1]["id"] != previous_assistant
            ):
                break
            time.sleep(0.05)
        fresh_assistant = fresh_messages[-1]
        assert fresh_assistant["blocks"][0]["md"] == "Clean fresh."
        assert fresh_assistant["trace"]["repair_rounds"] == 1
        assert len(gateway.calls) == 4


def test_theory_chunk_and_material_removal_at_send_is_stale(tmp_path: Path) -> None:
    client, _gateway, app = _make_client(tmp_path, ["Theory answer [1]", "Another [1]"])
    with client:
        setup = _setup_course(client)
        profile_id = _profile_id(client)
        seeded = _seed_material(
            client,
            profile_id=profile_id,
            course_id=setup["course_id"],
            title="Removal material",
            markdown="derivative removal stale passage",
        )
        first = _preview_theory(client, setup["session_id"])
        token = first.json()["approval_token"]
        assert token
        with _factory(client)() as db:
            chunk = db.get(Chunk, seeded["chunk_ids"][0])
            assert chunk is not None
            db.delete(chunk)
            db.commit()
        stale = _send_theory(client, setup["session_id"], token=token)
        assert stale.status_code == 409
        assert stale.json()["detail"]["code"] == "approval_stale"
        assert app.state.evidence_approvals.peek(token).state == "pending"

        seeded_two = _seed_material(
            client,
            profile_id=profile_id,
            course_id=setup["course_id"],
            title="Removal material two",
            markdown="derivative removal second passage",
        )
        second = _preview_theory(client, setup["session_id"])
        token2 = second.json()["approval_token"]
        assert token2
        with _factory(client)() as db:
            material = db.get(Material, seeded_two["material_id"])
            assert material is not None
            db.delete(material)
            db.commit()
        stale_material = _send_theory(client, setup["session_id"], token=token2)
        assert stale_material.status_code == 409
        assert stale_material.json()["detail"]["code"] == "approval_stale"
        assert app.state.evidence_approvals.peek(token2).state == "pending"
