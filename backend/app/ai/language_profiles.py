from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Final

_DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "ai" / "language_profiles.json"


@dataclass(frozen=True)
class LanguageProfile:
    tag: str
    name: str
    register: str
    numbers: str
    dates: str
    script: str
    glossary: tuple[tuple[str, str], ...]


def _load() -> dict[str, LanguageProfile]:
    payload = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    profiles: dict[str, LanguageProfile] = {}
    for tag, raw in payload["profiles"].items():
        glossary = tuple(
            (str(source), str(target)) for source, target in raw["glossary"].items()
        )
        profiles[str(tag)] = LanguageProfile(
            tag=str(tag),
            name=str(raw["name"]),
            register=str(raw["register"]),
            numbers=str(raw["numbers"]),
            dates=str(raw["dates"]),
            script=str(raw["script"]),
            glossary=glossary,
        )
    return profiles


LANGUAGE_PROFILES: Final[dict[str, LanguageProfile]] = _load()


def language_profile(tag: str | None) -> LanguageProfile | None:
    if tag is None:
        return None
    base = tag.split("-", 1)[0].lower()
    return LANGUAGE_PROFILES.get(base)


def language_profile_directive(profile: LanguageProfile, *, short: bool) -> str:
    lines = [
        f"Language profile for {profile.name} ({profile.tag}):",
        f"- Register: {profile.register}",
        f"- Numbers: {profile.numbers}",
    ]
    if not short:
        lines.append(f"- Dates: {profile.dates}")
        lines.append(f"- Script: {profile.script}")
    if profile.glossary:
        pairs = "; ".join(f"{source} → {target}" for source, target in profile.glossary)
        lines.append(f"- Mathematics terminology (use these terms consistently): {pairs}.")
    return "\n".join(lines)
