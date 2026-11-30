from __future__ import annotations

from sqlalchemy.orm import Session

from ...ai.language import LanguageSelection, resolve_output_language
from ...domain.models import Course, Profile


def language_for_generation(
    session: Session,
    *,
    course_id: str | None,
    profile: Profile,
    request_value: str | None,
    allow_profile_fixed: bool = False,
) -> LanguageSelection:
    course = session.get(Course, course_id) if course_id else None
    return resolve_output_language(
        request_value,
        course_value=course.language if course is not None else None,
        profile_value=(profile.preferences or {}).get("ai_language", "auto"),
        allow_profile_fixed=allow_profile_fixed,
    )
