from fastapi import APIRouter, Depends

from . import (
    activation,
    ai,
    ai_pricing,
    ai_settings,
    analytics,
    annotations,
    artifacts,
    backup,
    calendar,
    capture,
    chat,
    config,
    courses,
    discovery,
    evidence,
    exams,
    exercises,
    extensions,
    external_sources,
    flashcards,
    folders,
    fs,
    genesis,
    health,
    instance,
    jobs,
    lectures,
    local_mcp_stage,
    materials,
    mcp_clients,
    mcp_server,
    me_profile,
    media,
    my_ai_settings,
    nodes,
    notes,
    notifications,
    onboarding,
    personas,
    personas_admin,
    plan,
    profiles,
    proposals,
    quiz,
    retrieval,
    review,
    search,
    skills,
    solve,
    source,
    sources,
    staged_selections,
    storage,
    studio,
    study,
    study_sessions,
    trash,
)
from .deprecations import deprecation_headers

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(instance.router)
api_router.include_router(mcp_server.router)
api_router.include_router(mcp_clients.router)
api_router.include_router(local_mcp_stage.router)
api_router.include_router(jobs.router)
api_router.include_router(materials.router)
api_router.include_router(materials.blobs_router)
api_router.include_router(source.router)
api_router.include_router(media.router)
api_router.include_router(lectures.router)
api_router.include_router(annotations.router)
api_router.include_router(search.router)
api_router.include_router(discovery.router)
api_router.include_router(external_sources.router)
# MCP connectors: canonical /tools/connectors, /mcp kept as the registered
# prefix alias for the compatibility window.
api_router.include_router(extensions.router, prefix="/tools/connectors")
api_router.include_router(extensions.charter_router, prefix="/tools/connectors")
api_router.include_router(
    extensions.router,
    prefix="/mcp",
    deprecated=True,  # gate-allow: deprecated
    dependencies=[Depends(deprecation_headers)],
)
api_router.include_router(
    extensions.charter_router,
    prefix="/mcp",
    deprecated=True,  # gate-allow: deprecated
    dependencies=[Depends(deprecation_headers)],
)
api_router.include_router(extensions.docs_router)
api_router.include_router(folders.router)
api_router.include_router(courses.router)
api_router.include_router(genesis.router)
api_router.include_router(nodes.router)
api_router.include_router(plan.courses_plan_router)
api_router.include_router(chat.router)
api_router.include_router(ai_pricing.router)
api_router.include_router(quiz.router)
api_router.include_router(exams.router)
api_router.include_router(solve.router)
api_router.include_router(studio.router)
api_router.include_router(artifacts.router)
api_router.include_router(review.router)
api_router.include_router(exercises.router)
api_router.include_router(evidence.router)
api_router.include_router(notes.router)
api_router.include_router(flashcards.router)
api_router.include_router(analytics.router)
api_router.include_router(study.router)
api_router.include_router(study_sessions.router)
api_router.include_router(notifications.router)
api_router.include_router(proposals.router)
api_router.include_router(staged_selections.router)
api_router.include_router(backup.router)
api_router.include_router(capture.router)
api_router.include_router(calendar.router)
api_router.include_router(profiles.router)
api_router.include_router(me_profile.router)
api_router.include_router(retrieval.router)
api_router.include_router(storage.router)
api_router.include_router(plan.router)
api_router.include_router(plan.upcoming_router)
api_router.include_router(config.router)
api_router.include_router(sources.router)
api_router.include_router(fs.router)
# Skills: canonical /tools/skills, /skills kept as the registered prefix alias.
api_router.include_router(skills.router, prefix="/tools/skills")
api_router.include_router(
    skills.router,
    prefix="/skills",
    deprecated=True,  # gate-allow: deprecated
    dependencies=[Depends(deprecation_headers)],
)
# Persona defaults: the canonical collection action must register before the
# persona `/{persona_id}` route, or `default` is parsed as an id.
api_router.include_router(personas.defaults_router, prefix="/personas/default")
api_router.include_router(personas.router)
api_router.include_router(
    personas.defaults_router,
    prefix="/persona-defaults",
    deprecated=True,  # gate-allow: deprecated
    dependencies=[Depends(deprecation_headers)],
)
api_router.include_router(personas_admin.defaults_router, prefix="/admin/personas/default")
api_router.include_router(personas_admin.router)
api_router.include_router(
    personas_admin.defaults_router,
    prefix="/admin/persona-defaults",
    deprecated=True,  # gate-allow: deprecated
    dependencies=[Depends(deprecation_headers)],
)
api_router.include_router(onboarding.router)
api_router.include_router(ai_settings.router)
api_router.include_router(my_ai_settings.router)
api_router.include_router(activation.router)
api_router.include_router(ai.router)
# Tool catalog: canonical /tools/catalog, /ai/tools kept as the registered
# route alias (a noun rename a prefix mount cannot produce).
api_router.include_router(ai.tools_router, prefix="/tools/catalog")
api_router.include_router(
    ai.tools_router,
    prefix="/ai/tools",
    deprecated=True,  # gate-allow: deprecated
    dependencies=[Depends(deprecation_headers)],
)
api_router.include_router(trash.router)
