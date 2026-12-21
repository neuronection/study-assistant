import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from nx_auth.deps import get_current_user
from nx_auth.principal import Principal
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..core.vocab import DiscoveryKind
from ..domain.models import Profile
from ..domain.preferences import PreferencesError, validate_preferences
from ..extensions.search.discovery import DEFAULT_ENABLED, DEFAULT_SITE_PRESETS
from ..ocr.imaging import ALLOWED_IMAGE_MAX_EDGE, DEFAULT_IMAGE_MAX_EDGE
from ..services.platform.persona_media import (
    profile_persona_asset_ids,
    reclaim_persona_assets,
)
from ..services.platform.profiles import (
    create_profile,
    delete_profile,
    get_owned_profile,
    list_profiles,
    set_default_profile,
)
from .deps import get_session, get_settings_profile_id

router = APIRouter(prefix="/profiles", tags=["profiles"])

ENABLED_PROVIDER_PATTERN = r"^(web|youtube|arxiv|openalex|crossref|site:.+)$"


class DiscoverySitePreset(BaseModel):
    site: str = Field(min_length=1, max_length=200)
    label: str | None = Field(default=None, max_length=120)
    kind: str = DiscoveryKind.COURSE.value


class DiscoveryPrefsOut(BaseModel):
    enabled: list[str] = Field(default_factory=lambda: list(DEFAULT_ENABLED))
    sites: list[DiscoverySitePreset] = Field(
        default_factory=lambda: [DiscoverySitePreset(**entry) for entry in DEFAULT_SITE_PRESETS]
    )


class DiscoveryPrefsIn(BaseModel):
    enabled: list[str] | None = None
    sites: list[DiscoverySitePreset] | None = None


class ProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    color: str | None = Field(default=None, max_length=16)


class ProfilePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    color: str | None = Field(default=None, max_length=16)
    is_default: bool | None = None


class ProfileOut(BaseModel):
    id: str
    name: str
    color: str | None
    is_default: bool


class DailyBriefPrefsOut(BaseModel):
    enabled: bool = False
    time: str = "07:00"
    length_minutes: int = 5
    voice: str | None = None


class DailyBriefPrefsIn(BaseModel):
    enabled: bool | None = None
    time: str | None = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    length_minutes: int | None = Field(default=None, ge=1, le=20)
    voice: str | None = Field(default=None, max_length=100)


class PreferencesOut(BaseModel):
    use_embeddings: bool = True
    ocr_image_max_edge: int = DEFAULT_IMAGE_MAX_EDGE
    discovery: DiscoveryPrefsOut = Field(default_factory=DiscoveryPrefsOut)
    daily_brief: DailyBriefPrefsOut = Field(default_factory=DailyBriefPrefsOut)
    ai_language: str = "auto"


class PreferencesIn(BaseModel):
    use_embeddings: bool | None = None
    ocr_image_max_edge: int | None = None
    discovery: DiscoveryPrefsIn | None = None
    daily_brief: DailyBriefPrefsIn | None = None
    ai_language: str | None = None


def _discovery_prefs(prefs: dict[str, Any]) -> DiscoveryPrefsOut:
    raw = prefs.get("discovery")
    if not isinstance(raw, dict):
        return DiscoveryPrefsOut()
    enabled_raw = raw.get("enabled")
    enabled = (
        [str(entry) for entry in enabled_raw]
        if isinstance(enabled_raw, list)
        else list(DEFAULT_ENABLED)
    )
    sites: list[DiscoverySitePreset] = []
    sites_raw = raw.get("sites")
    if sites_raw is None:
        sites = [DiscoverySitePreset(**entry) for entry in DEFAULT_SITE_PRESETS]
    elif isinstance(sites_raw, list):
        for entry in sites_raw:
            if not isinstance(entry, dict):
                continue
            site = str(entry.get("site", "")).strip()
            if not site:
                continue
            kind = str(entry.get("kind") or DiscoveryKind.COURSE.value)
            if kind not in {item.value for item in DiscoveryKind}:
                kind = DiscoveryKind.COURSE.value
            label = entry.get("label")
            sites.append(
                DiscoverySitePreset(
                    site=site,
                    label=str(label)[:120] if label else None,
                    kind=kind,
                )
            )
    return DiscoveryPrefsOut(enabled=enabled, sites=sites)


def _valid_language(value: str) -> bool:
    from ..ai.languages import normalise_language_tag

    try:
        normalise_language_tag(value)
    except ValueError:
        return False
    return True


def _preferences(profile: Any) -> PreferencesOut:
    prefs = profile.preferences or {}
    max_edge = prefs.get("ocr_image_max_edge", DEFAULT_IMAGE_MAX_EDGE)
    if max_edge not in ALLOWED_IMAGE_MAX_EDGE:
        max_edge = DEFAULT_IMAGE_MAX_EDGE
    language = prefs.get("ai_language", "auto")
    if not isinstance(language, str) or (language != "auto" and not _valid_language(language)):
        language = "auto"
    return PreferencesOut(
        use_embeddings=bool(prefs.get("use_embeddings", True)),
        ocr_image_max_edge=int(max_edge),
        discovery=_discovery_prefs(prefs),
        daily_brief=_daily_brief_prefs(prefs),
        ai_language=language,
    )


def _daily_brief_prefs(prefs: dict[str, Any]) -> DailyBriefPrefsOut:
    raw = prefs.get("daily_brief")
    if not isinstance(raw, dict):
        return DailyBriefPrefsOut()
    return DailyBriefPrefsOut(
        enabled=bool(raw.get("enabled", False)),
        time=str(raw.get("time") or "07:00"),
        length_minutes=int(raw.get("length_minutes") or 5),
        voice=(str(raw["voice"]) if raw.get("voice") else None),
    )


def _validated_discovery(body: DiscoveryPrefsIn) -> dict[str, Any]:
    section: dict[str, Any] = {}
    if body.enabled is not None:
        for entry in body.enabled:
            if not re.match(ENABLED_PROVIDER_PATTERN, entry):
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "discovery enabled entries must be 'web', 'youtube', a scholarly "
                        f"provider or 'site:<domain>' — got '{entry}'"
                    ),
                )
        section["enabled"] = list(body.enabled)
    if body.sites is not None:
        allowed_kinds = {item.value for item in DiscoveryKind}
        for preset in body.sites:
            if preset.kind not in allowed_kinds:
                raise HTTPException(
                    status_code=422,
                    detail=f"unknown discovery kind '{preset.kind}'",
                )
        section["sites"] = [
            {
                "site": preset.site.strip(),
                "label": (preset.label or "").strip() or None,
                "kind": preset.kind,
            }
            for preset in body.sites
        ]
    return section


@router.get("/preferences", response_model=PreferencesOut)
def get_preferences(
    session: Session = Depends(get_session),
    _profile_id: str = Depends(get_settings_profile_id),
) -> PreferencesOut:
    profile = session.get(Profile, _profile_id)
    if profile is None:
        raise HTTPException(status_code=400, detail="profile not found")
    return _preferences(profile)


@router.put("/preferences", response_model=PreferencesOut)
def update_preferences(
    body: PreferencesIn,
    session: Session = Depends(get_session),
    _profile_id: str = Depends(get_settings_profile_id),
) -> PreferencesOut:
    profile = session.get(Profile, _profile_id)
    if profile is None:
        raise HTTPException(status_code=400, detail="profile not found")
    prefs = dict(profile.preferences or {})
    if body.use_embeddings is not None:
        prefs["use_embeddings"] = body.use_embeddings
    if body.ocr_image_max_edge is not None:
        if body.ocr_image_max_edge not in ALLOWED_IMAGE_MAX_EDGE:
            allowed = ", ".join(str(value) for value in sorted(ALLOWED_IMAGE_MAX_EDGE))
            raise HTTPException(
                status_code=422,
                detail=f"ocr_image_max_edge must be one of: {allowed}",
            )
        prefs["ocr_image_max_edge"] = body.ocr_image_max_edge
    if body.discovery is not None:
        existing = prefs.get("discovery")
        section: dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
        section.update(_validated_discovery(body.discovery))
        prefs["discovery"] = section
    if body.ai_language is not None:
        from ..ai.languages import normalise_language_tag

        value = body.ai_language.strip()
        if not value or value == "auto":
            prefs["ai_language"] = "auto"
        else:
            try:
                prefs["ai_language"] = normalise_language_tag(value)
            except ValueError as error:
                raise HTTPException(status_code=422, detail=f"ai_language: {error}") from error
    if body.daily_brief is not None:
        existing = prefs.get("daily_brief")
        section = dict(existing) if isinstance(existing, dict) else {}
        if body.daily_brief.enabled is not None:
            section["enabled"] = body.daily_brief.enabled
        if body.daily_brief.time is not None:
            section["time"] = body.daily_brief.time
        if body.daily_brief.length_minutes is not None:
            section["length_minutes"] = body.daily_brief.length_minutes
        if body.daily_brief.voice is not None:
            section["voice"] = body.daily_brief.voice or None
        prefs["daily_brief"] = section
    try:
        validate_preferences(prefs)
    except PreferencesError as error:
        raise HTTPException(status_code=422, detail=f"invalid preferences: {error}") from error
    profile.preferences = prefs
    session.commit()
    return _preferences(profile)


def _out(profile: Any) -> ProfileOut:
    return ProfileOut(
        id=str(profile.id),
        name=profile.name,
        color=profile.color,
        is_default=bool(profile.is_default),
    )


@router.get("", response_model=list[ProfileOut])
def get_profiles(
    user: Principal = Depends(get_current_user), session: Session = Depends(get_session)
) -> list[ProfileOut]:
    return [_out(profile) for profile in list_profiles(session, user.user_id)]


@router.post("", response_model=ProfileOut, status_code=201)
def add_profile(
    body: ProfileIn,
    request: Request,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ProfileOut:
    profile = create_profile(
        session,
        user.user_id,
        body.name,
        body.color,
        language=request.app.state.settings.content_language_seed,
    )
    session.commit()
    return _out(profile)


@router.patch("/{profile_id}", response_model=ProfileOut)
def patch_profile(
    profile_id: str,
    body: ProfilePatch,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ProfileOut:
    profile = get_owned_profile(session, user.user_id, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="profile not found")
    if body.name is not None:
        profile.name = body.name.strip() or "Profile"
    if body.color is not None or "color" in body.model_fields_set:
        profile.color = body.color
    if body.is_default:
        set_default_profile(session, user.user_id, profile_id)
    session.commit()
    return _out(profile)


@router.delete("/{profile_id}", status_code=204)
def remove_profile(
    profile_id: str,
    request: Request,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> None:
    """Delete an owned profile (identity-auth §12): profile-scoped rows
    cascade; deleting the last profile re-provisions Default."""
    removed_media = profile_persona_asset_ids(session, profile_id)
    removed = delete_profile(
        session,
        user.user_id,
        profile_id,
        language=request.app.state.settings.content_language_seed,
    )
    if removed is None:
        raise HTTPException(status_code=404, detail="profile not found")
    approvals = getattr(request.app.state, "evidence_approvals", None)
    if approvals is not None:
        approvals.clear_profile(profile_id)
        approvals.clear_profile(removed.id)
    stage_store = getattr(request.app.state, "stage_selections", None)
    if stage_store is not None:
        clear_profile = getattr(stage_store, "clear_profile", None)
        if callable(clear_profile):
            clear_profile(profile_id)
            clear_profile(removed.id)
    if removed_media:
        reclaim_persona_assets(
            session,
            request.app.state.blobs,
            removed_media,
            owner_user_id=user.user_id,
        )
