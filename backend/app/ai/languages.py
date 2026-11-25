from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from ..core.vocab import LanguagePolicy

LANGUAGE_NAMES: Final[dict[str, str]] = {
    "ar": "Arabic",
    "bg": "Bulgarian",
    "bn": "Bangla",
    "ca": "Catalan",
    "cs": "Czech",
    "da": "Danish",
    "de": "German",
    "el": "Greek",
    "en": "English",
    "es": "Spanish",
    "fa": "Persian",
    "fi": "Finnish",
    "fr": "French",
    "he": "Hebrew",
    "hi": "Hindi",
    "hr": "Croatian",
    "hu": "Hungarian",
    "id": "Indonesian",
    "is": "Icelandic",
    "it": "Italian",
    "ja": "Japanese",
    "ko": "Korean",
    "ms": "Malay",
    "nb": "Norwegian Bokmål",
    "nl": "Dutch",
    "nn": "Norwegian Nynorsk",
    "no": "Norwegian",
    "pl": "Polish",
    "pt": "Portuguese",
    "ro": "Romanian",
    "ru": "Russian",
    "sk": "Slovak",
    "sl": "Slovenian",
    "sr": "Serbian",
    "sv": "Swedish",
    "sw": "Swahili",
    "ta": "Tamil",
    "th": "Thai",
    "tr": "Turkish",
    "uk": "Ukrainian",
    "ur": "Urdu",
    "vi": "Vietnamese",
    "zh": "Chinese",
}

RTL_LANGUAGES: Final[frozenset[str]] = frozenset({"ar", "fa", "he", "ur"})
SUPPORTED_LANGUAGES: Final[frozenset[str]] = frozenset(LANGUAGE_NAMES)
_LANGUAGE_TAG_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{2,8})?$")


@dataclass(frozen=True)
class LanguageSelection:
    mode: LanguagePolicy
    tag: str | None
    source: str
    display_name: str | None = None
    allow_profile_fixed: bool = False

    @classmethod
    def auto(cls, source: str = "content") -> LanguageSelection:
        return cls(LanguagePolicy.CONTENT_FIRST, None, source)

    @classmethod
    def fixed(
        cls, tag: str, source: str, *, allow_profile_fixed: bool = False
    ) -> LanguageSelection:
        normalised = normalise_language_tag(tag)
        return cls(
            LanguagePolicy.PREFERENCE_FIRST,
            normalised,
            source,
            LANGUAGE_NAMES[normalised],
            allow_profile_fixed,
        )

    @classmethod
    def none(cls, source: str = "exempt") -> LanguageSelection:
        return cls(LanguagePolicy.NONE, None, source)

    @property
    def audit_value(self) -> str:
        return self.tag or ("none" if self.mode is LanguagePolicy.NONE else "auto")


def normalise_language_tag(value: str) -> str:
    candidate = value.strip().lower()
    if not candidate or candidate == "auto":
        raise ValueError("language tag is empty or auto")
    if not _LANGUAGE_TAG_RE.match(candidate):
        raise ValueError("language tag must be a short BCP-47 code")
    base = candidate.split("-", 1)[0]
    if base not in SUPPORTED_LANGUAGES:
        raise ValueError(f"unsupported language code '{base}'")
    if base in RTL_LANGUAGES:
        raise ValueError(f"right-to-left language '{base}' is not supported yet")
    return base


def language_display_name(code: str) -> str:
    return LANGUAGE_NAMES.get(code, code)
