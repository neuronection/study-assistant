"""Plan 89-2 conformance: canonical paths, aliases, OpenAPI and extraction.

This is the conformance reference declared in ``contracts/api-surface.json``
for study. It proves the canonical/alias paths exist in the live OpenAPI
schema, aliases are deprecated with unique operation ids and the exact
``Deprecation``/``Sunset`` headers, the old and canonical paths share a rate
bucket, the committed extractor artifact matches the live router, and
canonical/alias behaviour agrees on status and body.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest
from conftest import AnonymousTestClient, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from persona_helpers import enable_personas

from app.api.deprecations import DEPRECATION_HEADER, SUNSET_HEADER
from app.middleware import api_bucket_for

REPO = Path(__file__).resolve().parent.parent.parent
CONTRACT = REPO / "contracts" / "api-surface.json"
EXTRACTED = REPO / "contracts" / "api-routes.extracted.json"
PRODUCT = "study-assistant"

CANONICAL = {
    "tools.personas": "/api/v1/personas",
    "ai.providers": "/api/v1/ai/providers",
    "ai.models": "/api/v1/ai/models",
    "ai.tasks": "/api/v1/ai/tasks",
    "tools.catalog": "/api/v1/tools/catalog",
    "tools.connectors": "/api/v1/tools/connectors",
    "tools.mcp-server": "/api/v1/mcp-server",
    "tools.web-search": "/api/v1/tools/web-search",
    "tools.skills": "/api/v1/tools/skills",
}
ADMIN_CANONICAL = {
    "tools.personas": "/api/v1/admin/personas",
}

ALIASES = {
    "/api/v1/persona-defaults": "/api/v1/personas/default",
    "/api/v1/admin/persona-defaults": "/api/v1/admin/personas/default",
    "/api/v1/providers": "/api/v1/ai/providers",
    "/api/v1/models": "/api/v1/ai/models",
    "/api/v1/tasks": "/api/v1/ai/tasks",
    "/api/v1/search-providers": "/api/v1/tools/web-search",
    "/api/v1/mcp": "/api/v1/tools/connectors",
    "/api/v1/ai/mcp": "/api/v1/mcp-server/descriptor",
    "/api/v1/ai/tools": "/api/v1/tools/catalog",
    "/api/v1/skills": "/api/v1/tools/skills",
}

COMMON_PREFIXES = {
    "tools.personas": (
        "/api/v1/personas",
        "/api/v1/persona-defaults",
        "/api/v1/admin/personas",
        "/api/v1/admin/persona-defaults",
    ),
    "ai.providers": ("/api/v1/ai/providers", "/api/v1/providers"),
    "ai.models": ("/api/v1/ai/models", "/api/v1/models"),
    "ai.tasks": ("/api/v1/ai/tasks", "/api/v1/tasks"),
    "tools.catalog": ("/api/v1/tools/catalog", "/api/v1/ai/tools"),
    "tools.connectors": ("/api/v1/tools/connectors", "/api/v1/mcp"),
    "tools.mcp-server": ("/api/v1/mcp-server",),
    "tools.web-search": ("/api/v1/tools/web-search", "/api/v1/search-providers"),
    "tools.skills": ("/api/v1/tools/skills", "/api/v1/skills"),
}

RATE_BUCKET_PAIRS = (
    ("/api/v1/providers", "/api/v1/ai/providers", "AI"),
    ("/api/v1/models", "/api/v1/ai/models", "AI"),
    ("/api/v1/tasks", "/api/v1/ai/tasks", "AI"),
    ("/api/v1/search-providers", "/api/v1/tools/web-search", "AI"),
    ("/api/v1/ai/tools", "/api/v1/tools/catalog", "AI"),
    ("/api/v1/mcp/servers", "/api/v1/tools/connectors/servers", "DEFAULT"),
    ("/api/v1/ai/mcp", "/api/v1/mcp-server/descriptor", "DEFAULT"),
    ("/api/v1/skills", "/api/v1/tools/skills", "DEFAULT"),
    ("/api/v1/persona-defaults", "/api/v1/personas/default", "DEFAULT"),
    ("/api/v1/admin/persona-defaults", "/api/v1/admin/personas/default", "DEFAULT"),
)


def _common(path: str) -> str | None:
    for resource, prefixes in COMMON_PREFIXES.items():
        for prefix in prefixes:
            if path == prefix or path.startswith(prefix + "/"):
                return resource
    return None


def _schema(client: TestClient) -> dict[str, Any]:
    return cast("dict[str, Any]", cast(Any, client.app).openapi())


def _plain_client(app: FastAPI, email: str = "surface-plain@study.local") -> TestClient:
    cookie, csrf, profile = mint_session(app, email=email, is_admin=False)
    return TestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
    )


def _assert_alias_headers(response: Any) -> None:
    assert response.headers["Deprecation"] == DEPRECATION_HEADER
    assert response.headers["Sunset"] == SUNSET_HEADER


def test_contract_declares_study_resources_and_aliases() -> None:
    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    resources = {row["id"]: row for row in contract["resources"]}
    adoption = contract["products"][PRODUCT]["resources"]
    assert set(adoption) == set(CANONICAL)
    for resource_id, path in CANONICAL.items():
        assert resources[resource_id]["user"]["canonical"] == path.removeprefix("/api/v1")
        row = adoption[resource_id]
        if resource_id == "tools.mcp-server":
            # Plan 258 T3.5 aligned after T3.1/T3.2 conformance.
            assert row["status"] == "aligned"
            assert "owner" not in row
            assert row["conformance"] == "backend/tests/test_mcp_bindings.py"
            assert row["variants"] == ["user"]
        else:
            assert row["status"] == "aligned"
            assert row["conformance"] == "tests/test_api_surface.py"
    assert resources["tools.personas"]["admin"]["/admin/personas"]["target_scope"] == "tenant"
    declared_aliases = {
        alias["path"]: alias
        for alias in resources["tools.personas"]["user"]["aliases"]
        + resources["ai.providers"]["user"]["aliases"]
        + resources["ai.models"]["user"]["aliases"]
        + resources["ai.tasks"]["user"]["aliases"]
        + resources["tools.catalog"]["user"]["aliases"]
        + resources["tools.connectors"]["user"]["aliases"]
        + resources["tools.mcp-server"]["user"]["aliases"]
        + resources["tools.web-search"]["user"]["aliases"]
        + resources["tools.skills"]["user"]["aliases"]
        if alias["product"] == PRODUCT
    }
    declared_aliases["/admin/persona-defaults"] = resources["tools.personas"]["admin"][
        "/admin/personas"
    ]["aliases"][-1]
    normalized = {
        alias_path.removeprefix("/api/v1"): alias_of.removeprefix("/api/v1")
        for alias_path, alias_of in ALIASES.items()
    }
    assert set(declared_aliases) == set(normalized)
    for alias_path, alias_of in normalized.items():
        alias = declared_aliases[alias_path]
        assert alias["alias_of"] == alias_of
        assert alias["alias_kind"] in {"prefix", "route"}
        assert alias["deprecation_id"].startswith("route-study-")
        assert alias["conformance"] == "backend/tests/test_api_surface.py"


def _under(paths: dict[str, Any], base: str) -> list[str]:
    return [path for path in paths if path == base or path.startswith(base + "/")]


def test_canonical_and_alias_paths_are_mounted(client: TestClient) -> None:
    paths = _schema(client)["paths"]
    for path in CANONICAL.values():
        mounted = _under(paths, path)
        assert mounted, path
        for live in mounted:
            for method, operation in paths[live].items():
                if method == "parameters":
                    continue
                assert not operation.get("deprecated"), (method, live)
    for path in ADMIN_CANONICAL.values():
        mounted = _under(paths, path)
        assert mounted, path
        assert "/api/v1/admin/personas/default" in paths
        for live in mounted:
            for method, operation in paths[live].items():
                if method == "parameters":
                    continue
                assert not operation.get("deprecated"), (method, live)
    for alias, _canonical in ALIASES.items():
        mounted = _under(paths, alias)
        assert mounted, alias
        for live in mounted:
            for method, operation in paths[live].items():
                if method == "parameters":
                    continue
                assert operation.get("deprecated") is True, (method, live)


def test_operation_ids_are_globally_unique_and_tagged(client: TestClient) -> None:
    operation_ids: list[str] = []
    for path, methods in _schema(client)["paths"].items():
        for method, operation in methods.items():
            if method == "parameters":
                continue
            if _common(path) is not None or path.startswith("/api/v1/admin/personas"):
                assert operation.get("tags"), f"{method.upper()} {path} lacks tags"
            operation_id = operation.get("operationId")
            assert operation_id, f"{method.upper()} {path} lacks operationId"
            operation_ids.append(operation_id)
    assert len(operation_ids) == len(set(operation_ids))


def test_extracted_artifact_matches_the_live_common_routes(client: TestClient) -> None:
    schema = _schema(client)
    live = {
        (method.upper(), path)
        for path, methods in schema["paths"].items()
        for method in methods
        if method != "parameters" and _common(path) is not None
    }
    extracted = json.loads(EXTRACTED.read_text(encoding="utf-8"))
    assert extracted["schema"] == 2
    assert extracted["product"] == PRODUCT
    common = [row for row in extracted["routes"] if row.get("common_resource")]
    assert {row["common_resource"] for row in common} == set(CANONICAL)
    assert {(row["method"].upper(), row["path"]) for row in common} == live
    for row in common:
        assert row["name"]


def test_schema2_route_classes_exemptions_refresh_and_fixture_shapes(
    client: TestClient,
) -> None:
    from nx_auth.route_classes import RouteClassError, build_classifier

    from app.auth.route_rules import study_route_rules

    extracted = json.loads(EXTRACTED.read_text(encoding="utf-8"))
    assert extracted["schema"] == 2
    assert extracted["product"] == PRODUCT
    rows = extracted["routes"]
    by_key = {(row["method"], row["path"]): row for row in rows}
    expected_classes = {
        ("GET", "/api/v1/instance/config"): ("public", None),
        ("GET", "/api/v1/instance/update-check"): ("session", None),
        ("GET", "/api/docs"): ("public", None),
        ("POST", "/api/v1/shell/rendered"): ("public", None),
        ("POST", "/api/v1/shell/exchange"): ("bootstrap", "exchange"),
        ("POST", "/api/v1/me/mcp-clients/exchange"): ("bootstrap", "exchange"),
        ("POST", "/api/v1/auth/refresh"): ("bootstrap", "refresh"),
        ("GET", "/api/v1/mcp-server/descriptor"): ("session", None),
        ("GET", "/api/v1/ai/mcp"): ("session", None),
        ("GET", "/api/v1/me/mcp-clients"): ("management", None),
        ("GET", "/api/v1/me/mcp-clients/audit"): ("management", None),
        ("GET", "/"): ("public", None),
    }
    for key, (route_class, kind) in expected_classes.items():
        row = by_key[key]
        assert row["route_class"] == route_class, key
        assert row.get("bootstrap_kind") == kind, key
        assert "source" in row and row["source"] in {"router", "mount"}
    assert by_key[("GET", "/api/v1/ai/mcp")]["deprecated"] is True
    assert by_key[("GET", "/api/v1/ai/mcp")]["deprecation_id"] == "route-study-ai-mcp"
    assert by_key[("GET", "/")]["source"] == "router"
    assert by_key[("GET", "/api/v1/blobs/{sha256}")]["shell_exempt"] is True
    assert by_key[("GET", "/api/v1/blobs/{sha256}")]["route_class"] == "session"
    media = next(
        row
        for row in rows
        if row["path"].startswith("/api/v1/personas/media/") and row["method"] == "GET"
    )
    assert media["route_class"] == "session" and media["shell_exempt"] is True
    upload = by_key[("POST", "/api/v1/personas/media")]
    assert upload["route_class"] == "session" and not upload.get("shell_exempt")

    classifier = build_classifier(study_route_rules(spa_build=False))
    for row in rows:
        method = row.get("method") or "GET"
        classification = classifier.classify("*" if method == "*" else method, row["path"])
        assert classification.route_class == row["route_class"]
        expected_source = "mount" if classification.source == "mount" else "router"
        assert row["source"] == expected_source
        if classification.shell_exempt:
            assert row.get("shell_exempt") is True

    # Fixture shapes: Study SPA-build mount "/" is public static/documents,
    # while no-build emits exact GET "/" public; the /api catch-all is session.
    spa_build = build_classifier(study_route_rules(spa_build=True))
    root_build = spa_build.classify("GET", "/")
    assert root_build.route_class == "public"
    assert root_build.source == "mount"
    assert root_build.static is True
    assert spa_build.classify("GET", "/api/v1/study/courses").route_class == "session"
    root_no_build = classifier.classify("GET", "/")
    assert root_no_build.route_class == "public"
    assert root_no_build.source == "router"
    with pytest.raises(RouteClassError) as refresh_error:
        classifier.classify("GET", "/api/v1/auth/refresh")
    assert refresh_error.value.code == "invalid_bootstrap_kind"


def test_ai_mcp_descriptor_alias_parity_and_headers(client: TestClient) -> None:
    canonical = client.get("/api/v1/mcp-server/descriptor")
    alias = client.get("/api/v1/ai/mcp")
    assert canonical.status_code == alias.status_code == 200
    assert canonical.json() == alias.json()
    assert "Deprecation" not in canonical.headers
    _assert_alias_headers(alias)
    assert 'rel="successor-version"' in alias.headers["Link"]


def test_old_and_canonical_paths_share_a_rate_bucket() -> None:
    for old, canonical, expected in RATE_BUCKET_PAIRS:
        old_bucket = api_bucket_for({"path": old})
        new_bucket = api_bucket_for({"path": canonical})
        assert old_bucket == new_bucket == expected, (old, canonical, old_bucket, new_bucket)


def test_persona_default_route_order_and_alias_parity(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        enable_personas(session)
    created = client.post(
        "/api/v1/personas",
        json={
            "name": "Surface default",
            "prompt_template": "Hello",
            "variables_schema": {},
        },
    )
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]

    # The canonical collection action must win over /personas/{persona_id};
    # otherwise `default` is parsed as an id and fails as 404/422.
    canonical_put = client.put("/api/v1/personas/default", json={"persona_id": persona_id})
    assert canonical_put.status_code == 200, canonical_put.text
    canonical_get = client.get("/api/v1/personas/default")
    legacy_get = client.get("/api/v1/persona-defaults")
    assert canonical_get.status_code == legacy_get.status_code == 200
    assert canonical_get.json() == legacy_get.json()
    assert "Deprecation" not in canonical_get.headers
    assert "Deprecation" not in canonical_put.headers
    _assert_alias_headers(legacy_get)

    missing = "00000000-0000-0000-0000-000000000000"
    canonical_missing = client.put("/api/v1/personas/default", json={"persona_id": missing})
    legacy_missing = client.put("/api/v1/persona-defaults", json={"persona_id": missing})
    # An unknown/foreign persona is an unavailable default (409 today); both
    # paths must agree even when the service's typed code is not 404.
    assert canonical_missing.status_code == legacy_missing.status_code == 409
    assert canonical_missing.json() == legacy_missing.json()

    locked = client.put("/api/v1/admin/personas/default/lock", json={"locked": True})
    assert locked.status_code == 200, locked.text
    legacy_locked = client.put("/api/v1/admin/persona-defaults/lock", json={"locked": True})
    assert legacy_locked.status_code == 200
    assert legacy_locked.json() == locked.json()
    _assert_alias_headers(legacy_locked)
    client.put("/api/v1/admin/personas/default/lock", json={"locked": False})

    plain = _plain_client(cast(FastAPI, client.app))
    assert plain.get("/api/v1/personas/default").status_code == 200
    assert plain.get("/api/v1/persona-defaults").status_code == 200
    assert plain.get("/api/v1/admin/personas/default").status_code == 403
    assert plain.get("/api/v1/admin/persona-defaults").status_code == 403

    anonymous = AnonymousTestClient(client.app)
    canonical_anon = anonymous.get("/api/v1/personas/default")
    alias_anon = anonymous.get("/api/v1/persona-defaults")
    assert canonical_anon.status_code == alias_anon.status_code == 401


def test_ai_config_alias_parity(client: TestClient) -> None:
    pairs = (
        ("/api/v1/ai/providers", "/api/v1/providers"),
        ("/api/v1/ai/providers/presets", "/api/v1/providers/presets"),
        ("/api/v1/ai/models", "/api/v1/models"),
        ("/api/v1/ai/tasks", "/api/v1/tasks"),
        ("/api/v1/ai/tasks/defaults", "/api/v1/tasks/defaults"),
    )
    for canonical, alias in pairs:
        canonical_response = client.get(canonical)
        alias_response = client.get(alias)
        assert canonical_response.status_code == alias_response.status_code == 200
        assert canonical_response.json() == alias_response.json()
        assert "Deprecation" not in canonical_response.headers
        _assert_alias_headers(alias_response)

    plain = _plain_client(cast(FastAPI, client.app), "surface-ai@study.local")
    for canonical, alias in (("/api/v1/ai/providers", "/api/v1/providers"),):
        assert plain.get(canonical).status_code == 403
        assert plain.get(alias).status_code == 403
    for canonical, alias in (
        ("/api/v1/ai/models", "/api/v1/models"),
        ("/api/v1/ai/tasks", "/api/v1/tasks"),
        ("/api/v1/ai/tasks/defaults", "/api/v1/tasks/defaults"),
    ):
        canonical_response = plain.get(canonical)
        alias_response = plain.get(alias)
        assert canonical_response.status_code == alias_response.status_code == 200
        assert canonical_response.json() == alias_response.json()


def test_tools_alias_parity(client: TestClient) -> None:
    pairs = (
        ("/api/v1/tools/connectors/servers", "/api/v1/mcp/servers"),
        ("/api/v1/tools/connectors/charter", "/api/v1/mcp/charter"),
        ("/api/v1/tools/skills", "/api/v1/skills"),
        ("/api/v1/tools/skills/course-types", "/api/v1/skills/course-types"),
        ("/api/v1/tools/catalog", "/api/v1/ai/tools"),
        ("/api/v1/tools/web-search", "/api/v1/search-providers"),
    )
    for canonical, alias in pairs:
        canonical_response = client.get(canonical)
        alias_response = client.get(alias)
        assert canonical_response.status_code == alias_response.status_code == 200, (
            canonical,
            alias,
            canonical_response.text,
            alias_response.text,
        )
        assert canonical_response.json() == alias_response.json()
        assert "Deprecation" not in canonical_response.headers
        _assert_alias_headers(alias_response)

    # 404 parity on a missing connector row.
    canonical_missing = client.delete("/api/v1/tools/connectors/servers/missing")
    alias_missing = client.delete("/api/v1/mcp/servers/missing")
    assert canonical_missing.status_code == alias_missing.status_code == 404
    assert canonical_missing.json() == alias_missing.json()


def test_local_stage_route_is_product_local_machine_and_hidden_on_server_web(
    client: TestClient,
) -> None:
    extracted = json.loads(EXTRACTED.read_text(encoding="utf-8"))
    rows = [
        row
        for row in extracted["routes"]
        if row["path"] == "/api/v1/local/mcp-stage" and row["method"] == "POST"
    ]
    assert len(rows) == 1
    row = rows[0]
    assert row["route_class"] == "machine"
    assert "common_resource" not in row
    assert row.get("deprecated") is not True

    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    assert any(
        entry.get("product") == PRODUCT
        and entry.get("path") == "/local/mcp-stage"
        and entry.get("owner") == "study"
        and entry.get("phase") == "243-h1b"
        for entry in contract.get("exceptions", [])
    )
    schema = _schema(client)
    assert "/api/v1/local/mcp-stage" in schema["paths"]
    assert "post" in schema["paths"]["/api/v1/local/mcp-stage"]
    staged = [
        row
        for row in extracted["routes"]
        if row["path"] == "/api/v1/staged-selections" and row["method"] == "GET"
    ]
    assert len(staged) == 1
    assert staged[0]["route_class"] == "session"
    assert "common_resource" not in staged[0]
    staged_claim = [
        row
        for row in extracted["routes"]
        if row["path"] == "/api/v1/staged-selections/{receipt_id}/claim" and row["method"] == "POST"
    ]
    assert len(staged_claim) == 1
    assert staged_claim[0]["route_class"] == "session"

    anonymous = AnonymousTestClient(client.app)
    hidden = anonymous.post("/api/v1/local/mcp-stage", json={})
    assert hidden.status_code in {403, 404}
    assert hidden.status_code != 401
    assert hidden.headers.get("cache-control") == "no-store"
