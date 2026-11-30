from test_ai_language import _gateway_with_capture, _model

from app.ai.language import apply_language, language_directive
from app.ai.language_profiles import (
    LANGUAGE_PROFILES,
    language_profile,
    language_profile_directive,
)
from app.ai.languages import SUPPORTED_LANGUAGES, LanguageSelection
from app.ai.types import Message


def test_shipped_locales_have_complete_profiles() -> None:
    assert {"de", "el", "es", "fr", "zh"} <= set(LANGUAGE_PROFILES)
    for tag, profile in LANGUAGE_PROFILES.items():
        assert tag in SUPPORTED_LANGUAGES
        assert profile.tag == tag
        assert profile.name
        assert len(profile.glossary) >= 15
        sources = [source for source, _ in profile.glossary]
        assert len(set(sources)) == len(sources)
        for source, target in profile.glossary:
            assert source.strip()
            assert target.strip()


def test_profile_lookup_normalises_and_skips_unknown() -> None:
    assert language_profile("es-419") is not None
    assert language_profile("ES") is not None
    # The UI locale is zh-Hans; the AI tag is zh and the lookup strips the
    # script/region subtag.
    assert language_profile("zh-Hans") is not None
    assert language_profile("zh-Hans") is LANGUAGE_PROFILES["zh"]
    assert language_profile("en") is None
    assert language_profile("ar") is None
    assert language_profile(None) is None


def test_profile_directive_carries_conventions_and_glossary() -> None:
    profile = LANGUAGE_PROFILES["es"]
    full = language_profile_directive(profile, short=False)
    assert "derivada" in full
    assert "dot-decimal" in full
    assert "usted" in full
    assert "25/11/2026" in full
    assert "final sigma" not in full

    short = language_profile_directive(profile, short=True)
    assert "derivada" in short
    assert "dot-decimal" in short
    assert "25/11/2026" not in short
    assert "Script:" not in short


def test_french_profile_conventions() -> None:
    profile = LANGUAGE_PROFILES["fr"]
    full = language_profile_directive(profile, short=False)
    assert "vous" in full
    assert "dérivée" in full
    assert "25/11/2026" in full
    assert "guillemets" in full or "«" in full


def test_chinese_profile_conventions() -> None:
    profile = LANGUAGE_PROFILES["zh"]
    full = language_profile_directive(profile, short=False)
    assert "您" in full
    assert "不要在全文中混用" in full
    assert "导数" in full
    assert "2026/11/25" in full
    assert "简体中文" in full
    short = language_profile_directive(profile, short=True)
    assert "2026/11/25" not in short
    assert "Script:" not in short


def test_zh_hans_ui_locale_selects_the_chinese_profile() -> None:
    directive = language_directive(LanguageSelection.fixed("zh-Hans", "request"), task="quizgen")
    assert "Language profile for Chinese (zh)" in directive
    assert "导数" in directive


def test_fixed_language_embeds_the_profile_and_auto_does_not() -> None:
    fixed = language_directive(LanguageSelection.fixed("es", "request"), task="quizgen")
    assert "Language profile for Spanish (es)" in fixed
    assert "derivada" in fixed

    auto = language_directive(LanguageSelection.auto(), task="quizgen")
    assert "Language profile" not in auto

    english = language_directive(LanguageSelection.fixed("en", "request"), task="quizgen")
    assert "Language profile" not in english


def test_profile_stays_within_its_prompt_budget() -> None:
    for profile in LANGUAGE_PROFILES.values():
        assert len(language_profile_directive(profile, short=False)) <= 1200


def test_chat_keeps_the_profile_in_the_second_system_message() -> None:
    messages = [
        Message(role="system", content="stable base"),
        Message(role="user", content="Explain limits"),
    ]
    applied = apply_language(
        messages,
        task="chat",
        language=LanguageSelection.fixed("es", "request"),
    )
    assert applied[0].content == "stable base"
    assert "derivada" in str(applied[1].content)
    assert "derivada" not in str(applied[2].content)


def test_gateway_sends_the_profile_only_for_a_fixed_language() -> None:
    captured: dict[str, object] = {}
    gateway = _gateway_with_capture(captured)
    gateway.generate_with_language(
        "quizgen",
        [Message(role="system", content="base"), Message(role="user", content="q")],
        language=LanguageSelection.fixed("de", "request"),
        model=_model(),
    )
    messages = captured["body"]["messages"]  # type: ignore[index]
    assert any("Ableitung" in str(entry.get("content")) for entry in messages)

    auto_captured: dict[str, object] = {}
    auto_gateway = _gateway_with_capture(auto_captured)
    auto_gateway.generate_with_language(
        "quizgen",
        [Message(role="system", content="base"), Message(role="user", content="q")],
        language=LanguageSelection.auto(),
        model=_model(),
    )
    auto_messages = auto_captured["body"]["messages"]  # type: ignore[index]
    assert all("Ableitung" not in str(entry.get("content")) for entry in auto_messages)
