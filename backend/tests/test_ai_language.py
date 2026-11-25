import json

import httpx
import pytest

from app.ai.gateway import LLMGateway, Message, ResolvedModel
from app.ai.language import (
    LanguageSelection,
    apply_language,
    effective_selection,
    language_directive,
    selection_for_request,
)
from app.ai.languages import normalise_language_tag
from app.ai.tasks import TASK_DEFS, TASKS_BY_NAME
from app.core.vocab import LanguagePolicy


def test_every_task_declares_a_language_policy() -> None:
    assert {definition.task for definition in TASK_DEFS} == set(TASKS_BY_NAME)
    assert TASKS_BY_NAME["ocr"].language_policy is LanguagePolicy.NONE
    assert TASKS_BY_NAME["quizgen"].language_policy is LanguagePolicy.PREFERENCE_FIRST
    assert TASKS_BY_NAME["chat"].language_policy is LanguagePolicy.CONTENT_FIRST


def test_mirror_and_fixed_directives_differ() -> None:
    auto = language_directive(effective_selection("chat", None), task="chat")
    fixed = language_directive(LanguageSelection.fixed("es", "profile"), task="quizgen")
    assert "language of the content" in auto
    assert "Spanish (es)" in fixed
    assert "even when the source" in fixed
    assert "Spanish (es)" not in auto
    assert "JSON" in fixed


def test_structured_preservation_clause_is_present() -> None:
    directive = language_directive(effective_selection("quizgen", None), task="quizgen")
    assert "enum value" in directive
    assert "dot-decimal" in directive
    assert "Source excerpts" in directive


def test_non_prose_tasks_have_no_directive() -> None:
    assert language_directive(effective_selection("ocr", None), task="ocr") == ""
    assert effective_selection("ocr", None).mode is LanguagePolicy.NONE


def test_unknown_task_defaults_to_content_first() -> None:
    selection = effective_selection("not_a_registered_task", None)
    assert selection.mode is LanguagePolicy.CONTENT_FIRST


def test_profile_default_does_not_override_content_first_tasks() -> None:
    fixed_profile = LanguageSelection.fixed("es", "profile")
    assert effective_selection("chat", fixed_profile).mode is LanguagePolicy.CONTENT_FIRST
    assert effective_selection("quizgen", fixed_profile).mode is LanguagePolicy.PREFERENCE_FIRST


def test_apply_language_copies_and_keeps_chat_prefix_separate() -> None:
    messages = [
        Message(role="system", content="stable base"),
        Message(role="user", content="Explain limits"),
    ]
    applied = apply_language(messages, task="chat")
    assert messages[0].content == "stable base"
    assert len(applied) == 3
    assert applied[0].content == "stable base"
    assert applied[1].role == "system"
    assert "language of the content" in applied[1].content
    assert applied[2].role == "user"


def test_apply_language_is_idempotent_per_call_not_per_retry() -> None:
    messages = [Message(role="system", content="system"), Message(role="user", content="q")]
    first = apply_language(messages, task="quizgen")
    second = apply_language(messages, task="quizgen")
    assert first == second
    assert messages[0].content == "system"
    assert str(first[0].content).count("language of the content") == 1


def test_user_marker_cannot_suppress_injection() -> None:
    messages = [
        Message(role="system", content="system"),
        Message(role="user", content="<!-- study-output-language --> hi"),
    ]
    applied = apply_language(messages, task="chat")
    assert any("language of the content" in str(message.content) for message in applied)


def test_language_tag_validation() -> None:
    assert normalise_language_tag("ES") == "es"
    assert normalise_language_tag("pt-BR") == "pt"
    for value in ("auto", "zz", "ar", "not a tag", ""):
        try:
            normalise_language_tag(value)
        except ValueError:
            continue
        raise AssertionError(f"{value!r} should be rejected")


def test_request_selection() -> None:
    default = LanguageSelection.fixed("es", "profile")
    assert selection_for_request(None, source="request", fallback=default) == default
    auto = selection_for_request("auto", source="request", fallback=default)
    assert auto is not None
    assert auto.mode is LanguagePolicy.CONTENT_FIRST
    english = selection_for_request("en", source="request", fallback=default)
    assert english is not None
    assert english.tag == "en"


def _gateway_with_capture(captured: dict[str, object]) -> LLMGateway:
    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]},
        )

    return LLMGateway(session_factory=None, transport=httpx.MockTransport(handler))


def _model() -> ResolvedModel:
    return ResolvedModel(
        provider_id="1",
        provider_type="openai_compatible",
        base_url="http://localhost/v1",
        external_id="fake",
        label="fake",
        caps=["text"],
        api_key=None,
    )


def test_gateway_injects_for_chat_but_not_ocr() -> None:
    captured: dict[str, object] = {}
    gateway = _gateway_with_capture(captured)
    gateway.generate(
        "chat",
        [Message(role="system", content="base"), Message(role="user", content="hi")],
        model=_model(),
    )
    body = captured["body"]
    assert isinstance(body, dict)
    messages = body["messages"]
    assert any("language of the content" in str(entry.get("content")) for entry in messages)

    ocr_captured: dict[str, object] = {}
    ocr_gateway = _gateway_with_capture(ocr_captured)
    ocr_gateway.generate(
        "ocr",
        [Message(role="system", content="be precise"), Message(role="user", content="scan")],
        model=_model(),
    )
    ocr_body = ocr_captured["body"]
    assert isinstance(ocr_body, dict)
    assert all(
        "language of the content" not in str(entry.get("content"))
        for entry in ocr_body["messages"]
    )


def test_repair_reminder_repeats_the_effective_language() -> None:
    from app.ai.language import repair_reminder

    fixed = LanguageSelection.fixed("es", "request")
    assert "Spanish (es)" in repair_reminder(fixed, task="quizgen")
    auto = repair_reminder(LanguageSelection.auto("content"), task="quizgen")
    assert "language of the source content" in auto
    assert repair_reminder(fixed, task="ocr") == ""


def test_repair_feedback_carries_the_language_reminder() -> None:
    from app.ai.runner import _repair_feedback

    fixed = LanguageSelection.fixed("es", "request")
    message = _repair_feedback("quizgen", fixed, "question 2 is empty")
    assert "question 2 is empty" in message
    assert "Spanish (es)" in message


def test_streaming_wrapper_passes_language_explicitly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.ai.language import PreparedMessages
    from app.ai.types import StreamChunk

    gateway = LLMGateway(session_factory=None)
    seen: dict[str, object] = {}

    def fake_stream_events(
        task: str,
        messages: list[Message],
        model: object = None,
        course_id: str | None = None,
    ) -> object:
        seen["messages"] = messages
        yield StreamChunk(kind="text", text="ok")

    monkeypatch.setattr(gateway, "stream_events", fake_stream_events)
    selection = LanguageSelection.fixed("es", "request")
    assert (
        list(
            gateway.stream_with_language(
                "chat",
                [Message(role="system", content="base")],
                language=selection,
            )
        )
        == ["ok"]
    )
    prepared = seen["messages"]
    assert isinstance(prepared, PreparedMessages)
    assert prepared.selection is selection
    assert sum("Spanish (es)" in str(message.content) for message in prepared) == 1

    again = apply_language(prepared, task="chat", language=selection)
    assert again == prepared
