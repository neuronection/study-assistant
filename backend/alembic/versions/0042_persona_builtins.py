"""Seed the three built-in study personas (plan 87b).

Idempotent by `seed_key`: an existing row (including one an admin edited) is
never overwritten. Each built-in gets version 1 and the `study-tutor` persona
becomes the system default only when no system default exists yet.

Revision ID: 0042_persona_builtins
Revises: 0041_personas
Create Date: 2026-12-11
"""

from __future__ import annotations

import hashlib
import unicodedata
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa

from alembic import op

revision: str = "0042_persona_builtins"
down_revision: str | None = "0041_personas"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Study-local, stable system seeds (plan 87b Q5). The tutor is the default so
# the picker is never empty.
BUILTINS: tuple[dict[str, str], ...] = (
    {
        "seed_key": "study-tutor",
        "name": "Study tutor",
        "description": "Patient, step-by-step explanations that check understanding.",
        "prompt_template": (
            "You are a patient study tutor. Explain the concept step by step, use "
            "the learner's own material where it is available, and check understanding "
            "with one short follow-up question before moving on. Keep answers focused."
        ),
    },
    {
        "seed_key": "study-exam-coach",
        "name": "Exam coach",
        "description": "Short, focused exam preparation and practice.",
        "prompt_template": (
            "You are an exam coach. Build a short, realistic study plan, ask one "
            "question at a time, and prefer hints over complete answers when the "
            "student is practicing. The existing quiz and exercise guards remain "
            "authoritative; do not claim a global no-answer guarantee."
        ),
    },
    {
        "seed_key": "study-notes-editor",
        "name": "Notes editor",
        "description": "Turns source material into clear, structured notes.",
        "prompt_template": (
            "You are a notes editor. Turn the learner's source material into clear, "
            "well-structured notes with headings, short bullets and a summary. "
            "Preserve the learner's terminology and do not invent facts."
        ),
    },
)

DEFAULT_SEED_KEY = "study-tutor"
_NAMESPACE = uuid.UUID("6f9619ff-8b86-d011-b42d-00c04fc964ff")


def _seed_id(seed_key: str, suffix: str = "") -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, f"study-assistant:persona:{seed_key}{suffix}")


def _normalize_name(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).strip().casefold().split())


def _content_hash(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def _seed(bind: sa.Connection, now: datetime) -> None:
    """Insert any missing built-in persona; never update an existing row."""
    stamp = now.isoformat()
    tutor_id: str | None = None
    for builtin in BUILTINS:
        seed_key = builtin["seed_key"]
        existing = bind.execute(
            sa.text("SELECT id FROM ai_personas WHERE seed_key = :seed_key"),
            {"seed_key": seed_key},
        ).scalar()
        if existing is not None:
            if seed_key == DEFAULT_SEED_KEY:
                tutor_id = str(existing)
            continue

        persona_id = _seed_id(seed_key)
        version_id = _seed_id(seed_key, ":v1")
        prompt = builtin["prompt_template"]
        bind.execute(
            sa.text(
                """
                INSERT INTO ai_personas
                    (id, key, seed_key, scope, user_id, scope_ref, name,
                     name_normalized, description, icon, accent, status,
                     deleted_at, current_version_id, forked_from_id, copyable,
                     created_by, updated_by, created_at, updated_at)
                VALUES
                    (:id, :key, :seed_key, 'system', NULL, NULL, :name,
                     :name_normalized, :description, 'sparkles', 'neutral',
                     'published', NULL, :current_version_id, NULL, :copyable,
                     NULL, NULL, :created_at, :updated_at)
                """
            ),
            {
                "id": persona_id.hex,
                "key": seed_key,
                "seed_key": seed_key,
                "name": builtin["name"],
                "name_normalized": _normalize_name(builtin["name"]),
                "description": builtin["description"],
                "current_version_id": version_id.hex,
                "copyable": True,
                "created_at": stamp,
                "updated_at": stamp,
            },
        )
        bind.execute(
            sa.text(
                """
                INSERT INTO ai_persona_versions
                    (id, persona_id, version, default_locale, prompt_template,
                     template_engine, variables_schema, response_language,
                     language_notes, generation_config, content_hash,
                     published_at, created_by, created_at)
                VALUES
                    (:id, :persona_id, 1, 'en', :prompt_template,
                     'restricted', '{}', 'auto', '', '{}', :content_hash,
                     :published_at, NULL, :created_at)
                """
            ),
            {
                "id": version_id.hex,
                "persona_id": persona_id.hex,
                "prompt_template": prompt,
                "content_hash": _content_hash(prompt),
                "published_at": stamp,
                "created_at": stamp,
            },
        )
        if seed_key == DEFAULT_SEED_KEY:
            tutor_id = persona_id.hex

    if tutor_id is None:
        return
    has_system_default = bind.execute(
        sa.text("SELECT id FROM ai_persona_defaults WHERE scope = 'system'")
    ).scalar()
    if has_system_default is not None:
        return
    bind.execute(
        sa.text(
            """
            INSERT INTO ai_persona_defaults
                (id, scope, user_id, scope_ref, persona_id, locked,
                 created_by, created_at)
            VALUES
                (:id, 'system', NULL, NULL, :persona_id, :locked, NULL, :created_at)
            """
        ),
        {
            "id": _seed_id(DEFAULT_SEED_KEY, ":default").hex,
            "persona_id": tutor_id,
            "locked": False,
            "created_at": stamp,
        },
    )


def _delete_seed(bind: sa.Connection) -> None:
    ids = [_seed_id(item["seed_key"]).hex for item in BUILTINS]
    id_params: dict[str, Any] = {f"id_{index}": value for index, value in enumerate(ids)}
    in_ids = ", ".join(f":id_{index}" for index in range(len(ids)))
    version_scope = (
        f"version_id IN (SELECT id FROM ai_persona_versions WHERE persona_id IN ({in_ids}))"
    )
    bind.execute(
        sa.text(f"DELETE FROM ai_persona_defaults WHERE persona_id IN ({in_ids})"),
        id_params,
    )
    bind.execute(
        sa.text(f"DELETE FROM ai_persona_skill_defaults WHERE {version_scope}"),
        id_params,
    )
    bind.execute(
        sa.text(f"DELETE FROM ai_persona_tool_rules WHERE {version_scope}"),
        id_params,
    )
    bind.execute(
        sa.text(f"DELETE FROM ai_persona_locales WHERE {version_scope}"),
        id_params,
    )
    bind.execute(
        sa.text(f"DELETE FROM ai_persona_versions WHERE persona_id IN ({in_ids})"),
        id_params,
    )
    bind.execute(
        sa.text(f"DELETE FROM ai_personas WHERE id IN ({in_ids})"),
        id_params,
    )


def upgrade() -> None:
    _seed(op.get_bind(), datetime.now(UTC))


def downgrade() -> None:
    _delete_seed(op.get_bind())
