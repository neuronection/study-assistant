"""Study admin-UI contract (plan 88a §4.2a / task 5/6).

The frontend reads the vendored settings-map; the study AI tab must be
declared an instance-admin surface, and the API wire shape it maps to is
the existing `admin access required` 403.
"""

from __future__ import annotations

import json
from pathlib import Path

from conftest import AnonymousTestClient, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient

SETTINGS_MAP = Path(__file__).resolve().parents[2] / "contracts" / "settings-map.json"


def test_study_ai_tab_is_declared_admin() -> None:
    contract = json.loads(SETTINGS_MAP.read_text(encoding="utf-8"))
    study_tabs = {tab["id"]: tab for tab in contract["products"]["study-assistant"]["tabs"]}
    assert study_tabs["ai-admin"]["admin"] is True
    assert study_tabs["ai-admin"]["scope"] == "system"
    assert study_tabs["ai"].get("admin") is not True
    assert study_tabs["ai"]["scope"] == "user"


def test_non_admin_ai_config_wire_shape_is_the_existing_403(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    cookie, csrf, profile = mint_session(app, email="ui-plain@study.local", is_admin=False)
    plain = AnonymousTestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
    )
    for method, path in (
        ("get", "/api/v1/providers"),
        ("put", "/api/v1/tasks/defaults/text"),
    ):
        response = plain.put(path, json={"model_id": None}) if method == "put" else plain.get(path)
        assert response.status_code == 403
        assert response.json()["detail"] == "admin access required"
