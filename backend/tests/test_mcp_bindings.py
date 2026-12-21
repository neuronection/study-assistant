"""Study MCP bindings/pairing/exchange/management/descriptor (plan 258 T3.1)."""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from conftest import AnonymousTestClient, mint_binding_token, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings
from app.domain.models import McpAudit, McpBinding, McpGrant, McpPairingCode
from app.main import create_app
from app.services.mcp import bindings as binding_service
from app.services.mcp import service as mcp_service


def _profile_id(client: TestClient) -> str:
    profiles = client.get("/api/v1/profiles").json()
    return str(profiles[0]["id"])


def _loopback_client(app: Any, **kwargs: Any) -> TestClient:
    headers = {
        "Host": "127.0.0.1:8200",
        "Origin": "http://127.0.0.1:8200",
        **kwargs.pop("headers", {}),
    }
    return AnonymousTestClient(
        app,
        base_url="http://127.0.0.1:8200",
        headers=headers,
        client=("127.0.0.1", 50000),
        **kwargs,
    )


def _pair(client: TestClient, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "client_id": "test-harness",
        "client_kind": "harness",
        "client_label": "Test harness",
        "scopes": ["study.read"],
    }
    body.update(overrides)
    response = client.post("/api/v1/me/mcp-clients/pair", json=body)
    assert response.status_code == 200, response.text
    return cast(dict[str, Any], response.json())


def test_pair_issues_single_use_hashed_code_and_exchange_returns_hashed_token(
    client: TestClient,
) -> None:
    app = cast(FastAPI, client.app)
    paired = _pair(client, allowed_course_ids=None)
    code = paired["code"]
    assert len(code) >= 32
    assert paired["client_kind"] == "harness"
    assert paired["scopes"] == ["study.read"]
    with app.state.session_factory() as session:
        rows = list(session.scalars(select(McpPairingCode)))
        assert len(rows) == 1
        assert rows[0].code_hash == hashlib.sha256(code.encode()).hexdigest()
        assert code not in rows[0].code_hash
        expires = rows[0].expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        assert expires <= datetime.now(UTC) + timedelta(seconds=305)

    loopback = _loopback_client(app)
    exchanged = loopback.post(
        "/api/v1/me/mcp-clients/exchange",
        json={
            "code": code,
            "client_id": "test-harness",
            "client_kind": "harness",
            "client_key_thumbprint": "a" * 43,
        },
    )
    assert exchanged.status_code == 200, exchanged.text
    assert exchanged.headers["cache-control"] == "no-store"
    body = exchanged.json()
    token = body["token"]
    assert len(token) >= 32
    assert body["profile_id"] == _profile_id(client)
    with app.state.session_factory() as session:
        binding = session.get(McpBinding, body["binding_id"])
        assert binding is not None
        assert binding.token_hash == hashlib.sha256(token.encode()).hexdigest()
        assert token not in binding.token_hash
        assert binding.client_key_thumbprint == "a" * 43
        resolved = binding_service.verify_binding_token(session, token)
        assert resolved.profile_id == body["profile_id"]
        assert resolved.scopes == ("study.read",)

    # Single-use: replay of the same code fails closed.
    replayed = loopback.post(
        "/api/v1/me/mcp-clients/exchange",
        json={"code": code, "client_id": "test-harness", "client_kind": "harness"},
    )
    assert replayed.status_code in {401, 403}


def test_pair_bounds_and_h1_scope_gating(client: TestClient) -> None:
    for scopes in (["study.stage"], ["study.read", "study.stage"]):
        response = client.post(
            "/api/v1/me/mcp-clients/pair",
            json={
                "client_id": "h1-harness",
                "client_kind": "harness",
                "scopes": scopes,
            },
        )
        assert response.status_code in {400, 422}, response.text
    paired = _pair(client, client_id="propose-harness", scopes=["study.propose"])
    assert paired["scopes"] == ["study.propose"]
    paired_both = _pair(
        client,
        client_id="read-propose-harness",
        scopes=["study.read", "study.propose"],
    )
    assert paired_both["scopes"] == ["study.read", "study.propose"]
    unknown = client.post(
        "/api/v1/me/mcp-clients/pair",
        json={"client_id": "h1", "client_kind": "harness", "scopes": ["*"]},
    )
    assert unknown.status_code == 422
    too_many = client.post(
        "/api/v1/me/mcp-clients/pair",
        json={
            "client_id": "h1",
            "client_kind": "harness",
            "scopes": ["study.read"],
            "allowed_course_ids": [f"c{i}" for i in range(101)],
        },
    )
    assert too_many.status_code == 422
    bad_ttl = client.post(
        "/api/v1/me/mcp-clients/pair",
        json={
            "client_id": "h1",
            "client_kind": "harness",
            "scopes": ["study.read"],
            "ttl_seconds": 301,
        },
    )
    assert bad_ttl.status_code == 422


def test_exchange_bootstrap_rules_and_expiry(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    paired = _pair(client, client_id="pair-bootstrap")
    code = paired["code"]
    exchange_body = {"code": code, "client_id": "pair-bootstrap", "client_kind": "harness"}

    # Session cookies are never authority on the pairing exchange.
    with_session = _loopback_client(app, headers={"Cookie": cast(Any, client).session_cookie})
    assert (
        with_session.post("/api/v1/me/mcp-clients/exchange", json=exchange_body).status_code == 403
    )
    # Cross-origin / null / query / non-loopback peer / wrong Host refused.
    cross = _loopback_client(app, headers={"Origin": "https://evil.example"})
    assert cross.post("/api/v1/me/mcp-clients/exchange", json=exchange_body).status_code == 403
    null_origin = _loopback_client(app, headers={"Origin": "null"})
    assert (
        null_origin.post("/api/v1/me/mcp-clients/exchange", json=exchange_body).status_code == 403
    )
    query = _loopback_client(app)
    assert (
        query.post("/api/v1/me/mcp-clients/exchange?code=leak", json=exchange_body).status_code
        == 403
    )
    remote_peer = AnonymousTestClient(
        app,
        base_url="http://127.0.0.1:8200",
        headers={"Host": "127.0.0.1:8200", "Origin": "http://127.0.0.1:8200"},
        client=("192.0.2.10", 50000),
    )
    assert (
        remote_peer.post("/api/v1/me/mcp-clients/exchange", json=exchange_body).status_code == 403
    )
    rebinding = _loopback_client(app, headers={"Host": "localhost:8200"})
    assert rebinding.post("/api/v1/me/mcp-clients/exchange", json=exchange_body).status_code == 403

    # Expired code is refused.
    with app.state.session_factory() as session:
        row = session.scalars(
            select(McpPairingCode).order_by(McpPairingCode.created_at.desc())
        ).first()
        assert row is not None
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        session.commit()
    expired = _loopback_client(app).post("/api/v1/me/mcp-clients/exchange", json=exchange_body)
    assert expired.status_code == 401


def test_management_rotate_revoke_audit_and_foreign_isolation(
    client: TestClient,
) -> None:
    app = cast(FastAPI, client.app)
    token1, binding_id = mint_binding_token(app, profile_id=_profile_id(client))
    listed = client.get("/api/v1/me/mcp-clients")
    assert listed.status_code == 200
    rows = listed.json()
    assert len(rows) == 1
    assert rows[0]["id"] == binding_id
    assert rows[0]["status"] == "active"
    assert "token_hash" not in rows[0]

    rotated = client.post(f"/api/v1/me/mcp-clients/{binding_id}/rotate")
    assert rotated.status_code == 200, rotated.text
    assert rotated.headers["cache-control"] == "no-store"
    token2 = rotated.json()["token"]
    assert token2 != token1
    with app.state.session_factory() as session:
        try:
            binding_service.verify_binding_token(session, token1)
            raise AssertionError("rotated token must be rejected")
        except binding_service.McpError as error:
            assert error.code == "unauthorized"
        assert binding_service.verify_binding_token(session, token2).binding_id == binding_id

    # Device/machine token on management route is 403.
    as_bearer = AnonymousTestClient(
        app,
        base_url="http://testserver",
        headers={"Authorization": f"Bearer {token2}", "X-Profile-Id": _profile_id(client)},
    )
    assert as_bearer.get("/api/v1/me/mcp-clients").status_code == 403

    audit = client.get("/api/v1/me/mcp-clients/audit")
    assert audit.status_code == 200
    entries = audit.json()
    tools = {entry["tool"] for entry in entries}
    assert {"mcp.binding.rotate", "mcp.pairing.exchange"} <= tools
    serialized = str(entries)
    assert token1 not in serialized
    assert token2 not in serialized

    revoked = client.post(f"/api/v1/me/mcp-clients/{binding_id}/revoke")
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "revoked"
    with app.state.session_factory() as session:
        try:
            binding_service.verify_binding_token(session, token2)
            raise AssertionError("revoked token must be rejected")
        except binding_service.McpError as error:
            assert error.code == "unauthorized"

    foreign_cookie, foreign_csrf, foreign_profile = mint_session(app, "mcp-foreign@study.local")
    foreign = AnonymousTestClient(
        app,
        headers={
            "Cookie": foreign_cookie,
            "X-CSRF-Token": foreign_csrf,
            "X-Profile-Id": foreign_profile,
        },
    )
    assert foreign.get("/api/v1/me/mcp-clients").json() == []
    assert foreign.post(f"/api/v1/me/mcp-clients/{binding_id}/rotate").status_code == 404
    assert foreign.post(f"/api/v1/me/mcp-clients/{binding_id}/revoke").status_code == 404
    assert foreign.get("/api/v1/me/mcp-clients/audit").json() == []


def test_descriptor_reports_stage_platform_support_fail_closed(
    client: TestClient, monkeypatch: Any
) -> None:
    from app.api import mcp_server

    monkeypatch.setattr(mcp_server, "is_supported_platform", lambda platform=None: True)
    supported = client.get("/api/v1/mcp-server/descriptor")
    assert supported.status_code == 200
    assert supported.json()["stage_platform_supported"] is True

    monkeypatch.setattr(mcp_server, "is_supported_platform", lambda platform=None: False)
    unsupported = client.get("/api/v1/mcp-server/descriptor")
    assert unsupported.status_code == 200
    assert unsupported.json()["stage_platform_supported"] is False

    def fail_probe(platform: Any = None) -> bool:
        raise RuntimeError("platform probe failed")

    monkeypatch.setattr(mcp_server, "is_supported_platform", fail_probe)
    unknown = client.get("/api/v1/mcp-server/descriptor")
    assert unknown.status_code == 200
    assert unknown.json()["stage_platform_supported"] is False


def test_descriptor_exact_session_alias_deprecated_and_no_remote(
    client: TestClient, caplog: Any
) -> None:
    app = cast(FastAPI, client.app)
    canonical = client.get("/api/v1/mcp-server/descriptor")
    assert canonical.status_code == 200, canonical.text
    descriptor = canonical.json()
    assert descriptor["remote_enabled"] is False
    assert descriptor["local_only"] is True
    assert descriptor["stage_enabled"] is False
    assert isinstance(descriptor["stage_platform_supported"], bool)
    tool_names = {tool["name"] for tool in descriptor["tools"]}
    assert "list_courses" in tool_names
    assert "study_propose_note" in tool_names
    assert "study_propose_card" in tool_names
    assert "study_get_proposal" in tool_names
    assert "study_stage_selection" not in tool_names
    assert "approve_proposal" not in tool_names
    by_name = {tool["name"]: tool for tool in descriptor["tools"]}
    assert by_name["study_propose_note"]["read_only"] is False
    assert by_name["study_propose_card"]["read_only"] is False
    assert by_name["study_get_proposal"]["read_only"] is True
    assert by_name["study_get_proposal"]["scope"] == "study.propose"
    assert all(tool["read_only"] for tool in descriptor["tools"] if tool["scope"] == "study.read")

    anonymous = AnonymousTestClient(app)
    assert anonymous.get("/api/v1/mcp-server/descriptor").status_code == 401
    # Exact /instance/update-check is a session route; /config stays public,
    # and the legacy prefix exemption list is empty so no sibling prefix leaks.
    assert app.state.auth.config.auth_exempt_prefixes == ()
    assert anonymous.get("/api/v1/instance/update-check").status_code == 401
    assert anonymous.get("/api/v1/instance/config-extra").status_code == 401
    assert anonymous.get("/api/v1/instance/config").status_code == 200

    with caplog.at_level(logging.INFO):
        alias = client.get("/api/v1/ai/mcp")
    assert alias.status_code == 200, alias.text
    assert alias.headers["Deprecation"]
    assert alias.headers["Sunset"]
    assert 'rel="successor-version"' in alias.headers["Link"]
    assert "</api/v1/mcp-server/descriptor>" in alias.headers["Link"]
    assert alias.json() == descriptor
    assert any("alias_route_hit" in record.getMessage() for record in caplog.records)

    # No hosted OAuth/remote MCP mounts or metadata routes exist.
    app_routes = {getattr(route, "path", "") for route in app.routes}
    assert not any(path.startswith("/api/v1/oauth") for path in app_routes)
    assert not any(path.startswith("/.well-known") for path in app_routes)
    assert not any(
        path.startswith("/api/v1/mcp-server/") and path != "/api/v1/mcp-server/descriptor"
        for path in app_routes
    )
    try:
        create_app(
            Settings(
                data_dir=cast(Any, client.app).state.settings.data_dir,
                config_dir=cast(Any, client.app).state.settings.config_dir,
                mcp_remote_enabled=True,
                app_env="test",
            )
        )
        raise AssertionError("SA_MCP_REMOTE_ENABLED=true must fail closed in H0")
    except RuntimeError as error:
        assert "SA_MCP_REMOTE_ENABLED=false" in str(error)


def test_migration_0052_upgrade_downgrade_round_trip(tmp_path: Any) -> None:
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect

    from alembic import command

    db_path = tmp_path / "mcp-migration.sqlite3"
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    mcp_tables = {
        "mcp_audit",
        "mcp_bindings",
        "mcp_epochs",
        "mcp_grants",
        "mcp_pairing_codes",
        "mcp_payloads",
        "mcp_receipts",
        "mcp_replay",
        "mcp_revocations",
    }
    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        assert mcp_tables <= set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    command.downgrade(config, "0051_source_revisions")
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        tables = set(inspect(engine).get_table_names())
        assert mcp_tables.isdisjoint(tables)
        assert {"source_revisions", "source_units"} <= tables
    finally:
        engine.dispose()
    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        assert mcp_tables <= set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_exchange_failed_attempts_audited_and_rate_limited(tmp_path: Any) -> None:
    app = create_app(
        Settings(
            data_dir=tmp_path,
            config_dir=tmp_path / "config",
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
            ratelimit_enabled=False,
            ratelimit_auth=1,
        )
    )
    code_sentinel = "invalid-code-sentinel"
    client_sentinel = "client-id-sentinel"
    thumbprint = "b" * 43
    with AnonymousTestClient(app) as _entered:
        loopback = _loopback_client(app)
        body = {
            "code": code_sentinel,
            "client_id": client_sentinel,
            "client_kind": "harness",
            "client_key_thumbprint": thumbprint,
        }
        first = loopback.post("/api/v1/me/mcp-clients/exchange", json=body)
        assert first.status_code == 401, first.text
        second = loopback.post("/api/v1/me/mcp-clients/exchange", json=body)
        assert second.status_code == 429, second.text
    with app.state.session_factory() as session:
        rows = list(
            session.scalars(select(McpAudit).where(McpAudit.tool == "mcp.pairing.exchange"))
        )
        assert any(row.outcome == "denied" and row.created_via == "exchange" for row in rows)
        serialized = str([row.details for row in rows])
        assert code_sentinel not in serialized
        assert client_sentinel not in serialized
        assert thumbprint not in serialized


def test_exchange_denial_audits_are_coalesced_pruned_and_bounded(
    client: TestClient,
) -> None:
    app = cast(FastAPI, client.app)
    now = datetime.now(UTC)
    with app.state.session_factory() as session:
        old_row = binding_service.record_exchange_denial(
            session,
            client_id="old-client-sentinel",
            client_kind="harness",
            reason="invalid pairing code",
            now=now - timedelta(hours=2),
        )
        assert old_row is not None
        session.commit()
        first = binding_service.record_exchange_denial(
            session,
            client_id="rate-client-sentinel",
            client_kind="harness",
            reason="rate_limited",
            now=now,
        )
        assert first is not None
        session.commit()
        for step in range(1, 6):
            duplicate = binding_service.record_exchange_denial(
                session,
                client_id="rate-client-sentinel",
                client_kind="harness",
                reason="rate_limited",
                now=now + timedelta(seconds=step),
            )
            assert duplicate is None
            session.commit()
        rows = list(
            session.scalars(
                select(McpAudit).where(
                    McpAudit.tool == "mcp.pairing.exchange",
                    McpAudit.outcome == "denied",
                    McpAudit.created_via == "exchange",
                )
            )
        )
        assert old_row.id not in {row.id for row in rows}
        rate_rows = [
            row
            for row in rows
            if (row.details or {}).get("reason") == "rate_limited"
            and (row.details or {}).get("client_id_sha256")
            == binding_service.sha256_hex("rate-client-sentinel")
        ]
        assert len(rate_rows) == 1
        for index in range(binding_service.MAX_EXCHANGE_DENIAL_AUDITS + 20):
            binding_service.record_exchange_denial(
                session,
                client_id=f"flood-client-{index}",
                client_kind="harness",
                reason="invalid pairing code",
                now=now + timedelta(seconds=10 + index),
            )
        session.commit()
        rows = list(
            session.scalars(
                select(McpAudit).where(
                    McpAudit.tool == "mcp.pairing.exchange",
                    McpAudit.outcome == "denied",
                    McpAudit.created_via == "exchange",
                )
            )
        )
        assert len(rows) <= binding_service.MAX_EXCHANGE_DENIAL_AUDITS
        serialized = str([row.details for row in rows])
        assert "rate-client-sentinel" not in serialized
        assert "flood-client-" not in serialized


def test_grant_profile_mismatch_and_execution_recheck(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    other = client.post("/api/v1/profiles", json={"name": "Other profile"})
    assert other.status_code == 201
    other_profile_id = str(other.json()["id"])
    token1, binding1_id = mint_binding_token(app, profile_id=profile_id)
    with app.state.session_factory() as session:
        grant = session.scalars(
            select(McpGrant).where(
                McpGrant.binding_id == binding1_id, McpGrant.scope == "study.read"
            )
        ).one()
        grant.profile_id = other_profile_id
        session.commit()
    with app.state.session_factory() as session:
        try:
            binding_service.verify_binding_token(session, token1)
            raise AssertionError("mismatched grant profile must be rejected")
        except binding_service.McpError as error:
            assert error.code == "forbidden_profile"

    token2, binding2_id = mint_binding_token(
        app, profile_id=profile_id, client_id="recheck-harness"
    )
    with app.state.session_factory() as session:
        resolved = binding_service.verify_binding_token(session, token2)
        grant = session.scalars(
            select(McpGrant).where(
                McpGrant.binding_id == binding2_id, McpGrant.scope == "study.read"
            )
        ).one()
        grant.revoked_at = datetime.now(UTC)
        session.commit()
        denied = mcp_service.execute_tool(session, resolved, "list_courses", {})
        assert denied == {"error": "forbidden_scope"}
        session.commit()
        audits = list(
            session.scalars(
                select(McpAudit).where(
                    McpAudit.binding_id == binding2_id,
                    McpAudit.outcome == "denied",
                )
            )
        )
        assert audits


def test_machine_verifier_seam_positive_and_fail_closed(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    token, binding_id = mint_binding_token(app, profile_id=_profile_id(client))
    verifier = app.state.auth.machine_verifier
    principal = verifier({"path": "/api/v1/mcp-server"}, token)
    assert principal and principal["binding_id"] == binding_id
    assert verifier(None, "not-a-token") is None
    assert verifier("not-a-token") is None
    with app.state.session_factory() as session:
        binding_service.revoke_binding(
            session, user_id=session.get(McpBinding, binding_id).user_id, binding_id=binding_id
        )
        session.commit()
    assert verifier(None, token) is None
    # Audit table never stores raw token/code.
    with app.state.session_factory() as session:
        dumps = " ".join(str(row.details) for row in session.scalars(select(McpAudit)))
        assert token not in dumps
