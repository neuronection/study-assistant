"""Study stdio MCP binding adapter tests (plan 258 T3.1)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import anyio
from conftest import mint_binding_token
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from sqlalchemy import select

from app.core.config import Settings
from app.domain.models import McpAudit, McpBinding, McpGrant
from app.main import create_app
from app.services.mcp import bindings as binding_service
from app.services.mcp.tool_registry import STUDY_TOOL_ALLOWLIST


def _params(tmp: Path, token: str | None) -> StdioServerParameters:
    env = dict(os.environ)
    env["SA_DATA_DIR"] = str(tmp)
    env["SA_CONFIG_DIR"] = str(tmp / "config")
    if token is None:
        env.pop("SA_MCP_BINDING_TOKEN", None)
    else:
        env["SA_MCP_BINDING_TOKEN"] = token
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "studyassistant", "mcp"],
        cwd=str(Path(__file__).resolve().parent.parent),
        env=env,
    )


def _structured(result: Any) -> Any:
    content = result.content[0].text if result.content else ""
    return json.loads(content)


def _seed(tmp_path: Path) -> dict[str, Any]:
    app = create_app(
        Settings(
            data_dir=tmp_path,
            config_dir=tmp_path / "config",
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
        )
    )
    with TestClient(app) as client:
        course = client.post("/api/v1/courses", json={"title": "Stdio Calc"})
        assert course.status_code == 201, course.text
        course_id = str(course.json()["id"])
        root = str(client.get(f"/api/v1/courses/{course_id}/tree").json()[0]["id"])
        note = client.post(
            "/api/v1/notes",
            json={"title": "Stdio note", "course_id": course_id, "node_id": root},
        )
        assert note.status_code == 201, note.text
        second = client.post("/api/v1/profiles", json={"name": "Stdio other"})
        assert second.status_code == 201
        other_profile = str(second.json()["id"])
        other_course = client.post(
            "/api/v1/courses",
            json={"title": "Other course"},
            headers={"X-Profile-Id": other_profile},
        )
        assert other_course.status_code == 201
        other_course_id = str(other_course.json()["id"])
        other_root = str(
            client.get(
                f"/api/v1/courses/{other_course_id}/tree",
                headers={"X-Profile-Id": other_profile},
            ).json()[0]["id"]
        )
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        token, binding_id = mint_binding_token(app, profile_id=profile_id)
    return {
        "app": app,
        "course_id": course_id,
        "root": root,
        "other_root": other_root,
        "token": token,
        "binding_id": binding_id,
        "profile_id": profile_id,
    }


def test_stdio_requires_binding_allowlists_tools_and_audits_redacted(
    tmp_path: Path,
) -> None:
    seeded = _seed(tmp_path)
    sentinel = "SECRET_SENTINEL_QUERY_TEXT"

    async def scenario() -> None:
        async with (
            stdio_client(_params(tmp_path, seeded["token"])) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            names = {tool.name for tool in tools.tools}
            assert names == set(STUDY_TOOL_ALLOWLIST) - {"study_stage_selection"}
            for tool in tools.tools:
                properties = (tool.input_schema or {}).get("properties") or {}
                assert "profile_id" not in properties
                assert "user_id" not in properties
                assert "tenant_id" not in properties
            resources = await session.list_resources()
            prompts = await session.list_prompts()
            assert resources.resources == []
            assert prompts.prompts == []

            courses = _structured(await session.call_tool("list_courses", {}))["courses"]
            assert [entry["title"] for entry in courses] == ["Stdio Calc"]

            # Legacy request-selected profile argument is rejected or ignored,
            # never honoured: data stays bound to the token's profile.
            legacy = await session.call_tool(
                "list_courses", {"profile_id": "00000000-0000-0000-0000-000000000001"}
            )
            if not legacy.is_error:
                assert [entry["title"] for entry in _structured(legacy)["courses"]] == [
                    "Stdio Calc"
                ]

            # Cross-profile node is hidden from the binding's profile.
            cross = _structured(
                await session.call_tool("get_node_overview", {"node_id": seeded["other_root"]})
            )
            assert cross == {"error": "node not found"}

            context = _structured(
                await session.call_tool(
                    "get_node_context",
                    {"node_id": seeded["root"], "query": sentinel},
                )
            )
            assert context["node_id"] == seeded["root"]

            # Revocation takes effect on the next stdio call without restart.
            app = cast(FastAPI, seeded["app"])
            with app.state.session_factory() as db:
                binding = db.get(McpBinding, seeded["binding_id"])
                assert binding is not None
                binding_service.revoke_binding(
                    db,
                    user_id=binding.user_id,
                    binding_id=binding.id,
                )
                db.commit()
            revoked = _structured(await session.call_tool("list_courses", {}))
            assert revoked == {"error": "unauthorized"}

    anyio.run(scenario)

    app = cast(FastAPI, seeded["app"])
    with app.state.session_factory() as db:
        audits = list(db.scalars(select(McpAudit).order_by(McpAudit.created_at)))
        assert audits
        stdio_audits = [row for row in audits if row.created_via == "stdio"]
        assert stdio_audits
        assert all(row.binding_id == seeded["binding_id"] for row in stdio_audits)
        assert {row.tool for row in stdio_audits} >= {"list_courses", "get_node_overview"}
        outcomes = {row.outcome for row in stdio_audits}
        assert "ok" in outcomes and "denied" in outcomes
        for row in audits:
            assert seeded["token"] not in json.dumps(row.details)
            assert sentinel not in json.dumps(row.details)
            if row.tool == "get_node_context" and row.outcome == "ok":
                assert row.details["query_sha256"] == hashlib.sha256(sentinel.encode()).hexdigest()
                assert row.details["query_length"] == len(sentinel)
                assert sentinel not in json.dumps(row.details)


def test_stdio_missing_or_invalid_binding_fails_closed_without_token_leak(
    tmp_path: Path,
) -> None:
    seeded = _seed(tmp_path)
    backend = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    env["SA_DATA_DIR"] = str(tmp_path)
    env["SA_CONFIG_DIR"] = str(tmp_path / "config")
    env.pop("SA_MCP_BINDING_TOKEN", None)
    missing = subprocess.run(
        [sys.executable, "-m", "studyassistant", "mcp"],
        cwd=str(backend),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert missing.returncode != 0
    assert "binding token required" in missing.stderr

    env["SA_MCP_BINDING_TOKEN"] = "invalid-token-sentinel"
    invalid = subprocess.run(
        [sys.executable, "-m", "studyassistant", "mcp"],
        cwd=str(backend),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert invalid.returncode != 0
    assert "binding rejected" in invalid.stderr
    assert "invalid-token-sentinel" not in invalid.stderr

    # Allowlist bounds (course/node) restrict the bound profile's resources.
    with cast(FastAPI, seeded["app"]).state.session_factory() as db:
        binding = db.get(McpBinding, seeded["binding_id"])
        assert binding is not None
        binding.allowed_course_ids = ["11111111-1111-1111-1111-111111111111"]
        for grant in db.scalars(select(McpGrant).where(McpGrant.binding_id == binding.id)):
            grant.allowed_course_ids = ["11111111-1111-1111-1111-111111111111"]
        db.commit()

    async def scenario() -> None:
        async with (
            stdio_client(_params(tmp_path, seeded["token"])) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            courses = _structured(await session.call_tool("list_courses", {}))["courses"]
            assert courses == []
            denied = _structured(
                await session.call_tool("get_node_overview", {"node_id": seeded["root"]})
            )
            assert denied == {"error": "node not found"}

    anyio.run(scenario)
