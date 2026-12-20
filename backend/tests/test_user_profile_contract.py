"""Study's conformance wall for the family user-profile envelope (plan 85).

The `GET /api/v1/me/profile` payload must validate against the vendored
`contracts/user-profile.schema.json`, carry a versioned study `details`
document, need no `X-Profile-Id`, and return a timezone-aware `updatedAt`.
"""

from __future__ import annotations

import io
import json
import re
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from PIL import Image

from app.domain.models import UserProfile

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = ROOT / "contracts" / "user-profile.schema.json"
SUMMARY_SCHEMA = ROOT / "contracts" / "user-profile-summary.schema.json"


def _validator(path: Path) -> Draft202012Validator:
    return Draft202012Validator(json.loads(path.read_text()))


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def test_get_envelope_validates_against_the_vendored_schema(
    client: TestClient,
) -> None:
    response = client.get("/api/v1/me/profile")
    assert response.status_code == 200, response.text
    document = response.json()
    _validator(SCHEMA).validate(document)

    assert document["schemaVersion"] == 1
    assert document["details"]["schemaVersion"] == 1
    assert document["details"]["product"] == "study"
    assert document["avatarUrl"] is None
    assert document["links"] == []
    assert response.headers["cache-control"] == "private, no-store"

    updated_at = _parse_iso(document["updatedAt"])
    assert updated_at.tzinfo is not None


def test_get_needs_no_profile_header(client: TestClient) -> None:
    client.headers.pop("X-Profile-Id", None)
    response = client.get("/api/v1/me/profile")
    assert response.status_code == 200, response.text
    _validator(SCHEMA).validate(response.json())


def test_avatar_url_is_a_resolving_same_origin_path(client: TestClient) -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), (10, 20, 30)).save(buffer, format="PNG")
    uploaded = client.put(
        "/api/v1/me/profile/avatar",
        content=buffer.getvalue(),
        headers={"Content-Type": "application/octet-stream"},
    )
    assert uploaded.status_code == 200, uploaded.text

    document = client.get("/api/v1/me/profile").json()
    _validator(SCHEMA).validate(document)
    assert re.fullmatch(r"/api/v1/me/profile/avatar\?v=[0-9a-f]{8}", document["avatarUrl"])

    served = client.get(document["avatarUrl"])
    assert served.status_code == 200
    assert served.headers["content-type"] == "image/png"


def test_summary_schema_is_closed_for_the_projection() -> None:
    """The envelope document also yields a valid four-field summary shape."""
    validator = _validator(SUMMARY_SCHEMA)
    summary = {
        "schemaVersion": 1,
        "userId": "0f2b9f4e-5b7a-4f2e-9b7a-4c1d2e3f4a5b",
        "displayName": "Alex",
        "avatarUrl": None,
    }
    validator.validate(summary)
    assert validator.is_valid({**summary, "email": "leak@example.com"}) is False


def test_timezone_round_trip_and_legacy_alias_validate_the_schema(
    client: TestClient,
) -> None:
    validator = _validator(SCHEMA)
    for zone in ("UTC", "America/New_York"):
        response = client.patch("/api/v1/me/profile", json={"timezone": zone})
        assert response.status_code == 200, (zone, response.text)
        document = response.json()
        assert document["timezone"] == zone
        validator.validate(document)

    app = client.app
    assert isinstance(app, FastAPI)
    user_id = client.get("/api/v1/me/profile").json()["userId"]
    with app.state.session_factory() as session:
        profile = session.get(UserProfile, user_id)
        assert profile is not None
        profile.timezone = "GMT"
        session.commit()

    legacy = client.get("/api/v1/me/profile")
    assert legacy.status_code == 200, legacy.text
    document = legacy.json()
    assert document["timezone"] is None
    validator.validate(document)
    assert len(document["details"]) <= 16
