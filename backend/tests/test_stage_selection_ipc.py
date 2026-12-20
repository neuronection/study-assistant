"""Plan 243 H1B T2a IPC/auth/platform primitive tests."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import socket
import stat
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import anyio
import pytest
from conftest import AnonymousTestClient, mint_binding_token, mint_session
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from nx_auth.instance import IdentityMode
from sqlalchemy import delete, select, text
from starlette.requests import Request as StarletteRequest

from app.api import backup as backup_api
from app.api import local_mcp_stage
from app.core.config import Settings
from app.domain.models import (
    AuditEvent,
    ContextReceipt,
    InstanceSetting,
    McpAudit,
    McpBinding,
    McpEpoch,
)
from app.main import create_app
from app.middleware import LOCAL_STAGE_PATH
from app.services.mcp import bindings as binding_service
from app.services.mcp import local_stage_client
from app.services.mcp import service as mcp_service
from app.services.mcp.bindings import McpConflict, McpEpochNotReady, McpError, ensure_epoch_ready
from app.services.mcp.local_stage_client import (
    _map_authenticated_response,
    forward_stage_selection,
)
from app.services.mcp.local_stage_discovery import (
    DISCOVERY_FILE_MODE,
    DISCOVERY_MAX_BYTES,
    RUNTIME_DIR_MODE,
    SUPPORTED_PLATFORMS,
    HandshakeNonceCache,
    StageDiscoveryError,
    UnsupportedPlatformError,
    canonical_json_bytes,
    cleanup_stale_discovery,
    compute_client_proof,
    compute_server_proof,
    data_dir_hash,
    discovery_path,
    is_supported_platform,
    loopback_host_header_allowed,
    loopback_peer_allowed,
    new_boot_id,
    new_capability,
    new_handshake_nonce,
    process_alive,
    process_identity,
    read_discovery,
    remove_discovery,
    runtime_dir,
    validate_process_identity,
    write_discovery,
)
from app.services.mcp.stage_flag import (
    FLAG_KEY,
    GENERATION_KEY,
    effective_stage_flag,
    force_stage_flag_off,
    read_live_stage_flag_snapshot,
)
from app.services.platform.backup import build_backup

NOW = "2026-12-20 10:00:00"


def _make_app(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    host: str = "127.0.0.1",
    port: int = 8123,
    desktop: bool = True,
    data_dir: Path | None = None,
    **overrides: Any,
) -> FastAPI:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SA_SHELL", raising=False)
    monkeypatch.delenv("SA_BROWSER_ENTRYPOINT", raising=False)
    base_dir = data_dir if data_dir is not None else tmp_path / "data"
    settings_kwargs: dict[str, Any] = {
        "data_dir": base_dir,
        "config_dir": tmp_path / "config",
        "spa_dist": tmp_path / "no-spa",
        "log_level": "WARNING",
        "app_env": "test",
        "public_url": "http://testserver",
        "identity_mode": IdentityMode.DESKTOP if desktop else IdentityMode.SERVER,
    }
    settings_kwargs.update(overrides)
    app = create_app(Settings(**settings_kwargs))
    app.state.stage_ipc_host = host
    app.state.stage_ipc_port = port
    return app


def _loopback_client(app: FastAPI, *, port: int = 8123, peer_port: int = 50000) -> TestClient:
    return AnonymousTestClient(
        app,
        base_url=f"http://127.0.0.1:{port}",
        headers={"Host": f"127.0.0.1:{port}"},
        client=("127.0.0.1", peer_port),
    )


def _probe(client: TestClient, *, nonce: str | None = None, **headers: Any) -> Any:
    value = nonce if nonce is not None else new_handshake_nonce()
    return client.post(
        LOCAL_STAGE_PATH,
        headers={"X-Stage-Client-Nonce": value, **headers},
    )


def _probe_ok(client: TestClient) -> tuple[str, str]:
    response = _probe(client)
    assert response.status_code == 401, response.text
    server_nonce = response.headers["x-stage-server-nonce"]
    proof = response.headers["x-stage-server-proof"]
    assert len(proof) == 64
    return server_nonce, proof


def _post_stage(
    client: TestClient,
    app: FastAPI,
    token: str,
    body: bytes | dict[str, Any],
    *,
    extra_headers: dict[str, str] | None = None,
    nonce: str | None = None,
) -> Any:
    client_nonce = nonce if nonce is not None else new_handshake_nonce()
    probe = _probe(client, nonce=client_nonce)
    assert probe.status_code == 401, probe.text
    server_nonce = probe.headers["x-stage-server-nonce"]
    capability = cast(str, app.state.stage_ipc_capability)
    proof = compute_client_proof(
        capability,
        server_nonce=server_nonce,
        client_nonce=client_nonce,
    )
    raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Stage-Client-Proof": proof,
        "Content-Type": "application/json",
        **(extra_headers or {}),
    }
    return client.post(LOCAL_STAGE_PATH, content=raw, headers=headers)


def _stage_body(**argument_overrides: Any) -> dict[str, Any]:
    arguments: dict[str, Any] = {
        "client_operation_id": str(uuid.uuid4()),
        "approved_until": "2099-01-01T00:00:00Z",
        "intent": "explain",
        "selection": {"kind": "text", "text": "Stage selector text", "redacted": False},
    }
    arguments.update(argument_overrides)
    return {"v": 1, "tool": "study_stage_selection", "arguments": arguments}


def _stub_service(
    monkeypatch: pytest.MonkeyPatch, result: dict[str, Any] | Exception
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    class Stub:
        @staticmethod
        def execute_stage_selection(
            session: Any,
            *,
            binding: Any,
            arguments: dict[str, Any],
            now: Any,
        ) -> dict[str, Any]:
            calls.append({"binding": binding, "arguments": arguments, "now": now})
            if isinstance(result, Exception):
                raise result
            return dict(result)

    monkeypatch.setattr(local_mcp_stage, "_load_stage_service", lambda: Stub)
    return calls


def test_handshake_canonical_json_known_answer_and_state_bounds() -> None:
    capability = "STAGE-SENTINEL-CAPABILITY-0123456789abcdef"
    nonce = "STAGE-SENTINEL-NONCE-0123456789abcdef"
    boot_id = "boot-answer-1234"
    server_payload = {
        "domain": "stage-server-proof",
        "v": 1,
        "nonce": nonce,
        "boot_id": boot_id,
        "pid": 4321,
        "started_at": "12345678",
        "executable": "/opt/study/studyassistant",
    }
    expected_canonical = (
        b'{"boot_id":"boot-answer-1234","domain":"stage-server-proof",'
        b'"executable":"/opt/study/studyassistant","nonce":'
        b'"STAGE-SENTINEL-NONCE-0123456789abcdef","pid":4321,'
        b'"started_at":"12345678","v":1}'
    )
    assert canonical_json_bytes(server_payload) == expected_canonical
    expected_server = hmac.new(
        capability.encode(),
        expected_canonical,
        hashlib.sha256,
    ).hexdigest()
    assert (
        compute_server_proof(
            capability,
            nonce=nonce,
            boot_id=boot_id,
            pid=4321,
            started_at="12345678",
            executable="/opt/study/studyassistant",
        )
        == expected_server
    )
    client_payload = {
        "domain": "stage-client-proof",
        "v": 1,
        "server_nonce": "server-nonce-answer-0123456789abcdef",
        "client_nonce": nonce,
    }
    expected_client = hmac.new(
        capability.encode(),
        canonical_json_bytes(client_payload),
        hashlib.sha256,
    ).hexdigest()
    assert (
        compute_client_proof(
            capability,
            server_nonce="server-nonce-answer-0123456789abcdef",
            client_nonce=nonce,
        )
        == expected_client
    )

    clock = [1000.0]
    cache = HandshakeNonceCache(ttl_seconds=30.0, max_entries=256, clock=lambda: clock[0])
    for index in range(257):
        cache.issue(
            server_nonce=f"server-{index:04d}-{'a' * 32}",
            client_nonce=f"client-{index:04d}-{'b' * 32}",
            connection_key=("127.0.0.1", 50000),
            now=1000.0,
        )
    assert cache.size() == 256
    proof = compute_client_proof(
        capability,
        server_nonce=f"server-0000-{'a' * 32}",
        client_nonce=f"client-0000-{'b' * 32}",
    )
    assert not cache.verify_client_proof(
        connection_key=("127.0.0.1", 50000),
        capability=capability,
        proof=proof,
        now=1000.0,
    )
    latest_nonce = f"server-0256-{'a' * 32}"
    latest_client = f"client-0256-{'b' * 32}"
    latest_proof = compute_client_proof(
        capability,
        server_nonce=latest_nonce,
        client_nonce=latest_client,
    )
    assert not cache.verify_client_proof(
        connection_key=("127.0.0.1", 50001),
        capability=capability,
        proof=latest_proof,
        now=1001.0,
    )
    assert cache.verify_client_proof(
        connection_key=("127.0.0.1", 50000),
        capability=capability,
        proof=latest_proof,
        now=1001.0,
    )
    assert not cache.verify_client_proof(
        connection_key=("127.0.0.1", 50000),
        capability=capability,
        proof=latest_proof,
        now=1001.0,
    )
    cache.issue(
        server_nonce=f"server-exp-{'a' * 32}",
        client_nonce=f"client-exp-{'b' * 32}",
        connection_key=("127.0.0.1", 50000),
        now=2000.0,
    )
    expired_proof = compute_client_proof(
        capability,
        server_nonce=f"server-exp-{'a' * 32}",
        client_nonce=f"client-exp-{'b' * 32}",
    )
    assert not cache.verify_client_proof(
        connection_key=("127.0.0.1", 50000),
        capability=capability,
        proof=expired_proof,
        now=2030.5,
    )
    cache.clear()
    assert cache.size() == 0


def test_discovery_reread_restart_capability_and_path_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    capability_a = new_capability()
    boot_a = new_boot_id()
    discovery = write_discovery(
        data_dir,
        host="127.0.0.1",
        port=18123,
        boot_id=boot_a,
        capability=capability_a,
    )
    assert discovery.path == discovery_path(data_dir)
    assert discovery.path.name.startswith(f"stage-{data_dir_hash(data_dir)[:16]}-")
    assert discovery.path.name.endswith(f"-{os.getuid()}.json")
    assert stat.S_IMODE(discovery.path.stat().st_mode) == DISCOVERY_FILE_MODE
    assert discovery.path.stat().st_size <= DISCOVERY_MAX_BYTES
    assert stat.S_IMODE(discovery.path.parent.stat().st_mode) == RUNTIME_DIR_MODE
    loaded = read_discovery(data_dir)
    assert loaded.capability == capability_a
    assert loaded.host == "127.0.0.1"
    assert loaded.port == 18123
    assert loaded.boot_id == boot_a

    other_runtime = tmp_path / "xdg-runtime"
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(other_runtime))
    assert runtime_dir(data_dir) == discovery.path.parent
    assert not other_runtime.exists()

    capability_b = new_capability()
    boot_b = new_boot_id()
    restarted = write_discovery(
        data_dir,
        host="::1",
        port=18124,
        boot_id=boot_b,
        capability=capability_b,
    )
    assert restarted.capability == capability_b
    reread = read_discovery(data_dir)
    assert reread.capability == capability_b
    assert reread.host == "::1"
    assert reread.port == 18124
    assert reread.boot_id == boot_b

    other_data = tmp_path / "other-data"
    other_data.mkdir()
    assert discovery_path(other_data) != discovery_path(data_dir)

    assert remove_discovery(data_dir, boot_id=boot_a) is False
    assert discovery_path(data_dir).exists()
    assert remove_discovery(data_dir, boot_id=boot_b) is True
    assert not discovery_path(data_dir).exists()
    with pytest.raises(StageDiscoveryError):
        read_discovery(data_dir)

    bad_runtime_data = Path.home() / ".local" / "state" / "study-assistant"
    bad_runtime_data.mkdir(parents=True, exist_ok=True)
    with pytest.raises(StageDiscoveryError):
        runtime_dir(bad_runtime_data)

    write_discovery(
        data_dir,
        host="127.0.0.1",
        port=18125,
        boot_id=new_boot_id(),
        capability=new_capability(),
    )
    raw = json.loads(discovery_path(data_dir).read_text(encoding="utf-8"))
    raw["data_dir_hash"] = "0" * 64
    discovery_path(data_dir).write_text(json.dumps(raw), encoding="utf-8")
    os.chmod(discovery_path(data_dir), DISCOVERY_FILE_MODE)
    with pytest.raises(StageDiscoveryError):
        read_discovery(data_dir)


def test_discovery_stale_pid_reuse_and_permission_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    identity = process_identity()
    stale_pid = 2_000_000_000
    stale_boot = new_boot_id()
    write_discovery(
        data_dir,
        host="127.0.0.1",
        port=18000,
        boot_id=stale_boot,
        capability=new_capability(),
    )
    stale_path = discovery_path(data_dir)
    stale_payload = json.loads(stale_path.read_text(encoding="utf-8"))
    stale_payload["pid"] = stale_pid
    stale_payload["started_at"] = "999999999"
    stale_payload["boot_id"] = new_boot_id()
    stale_path.write_text(json.dumps(stale_payload), encoding="utf-8")
    os.chmod(stale_path, DISCOVERY_FILE_MODE)

    wrong_mode_name = f"stage-{'f' * 16}-{os.getuid()}.json"
    wrong_mode_path = stale_path.parent / wrong_mode_name
    wrong_mode_path.write_text(
        json.dumps({**stale_payload, "boot_id": new_boot_id()}),
        encoding="utf-8",
    )
    os.chmod(wrong_mode_path, 0o644)

    removed = cleanup_stale_discovery(data_dir)
    assert stale_path in removed
    assert not stale_path.exists()
    assert wrong_mode_path.exists()
    assert stat.S_IMODE(wrong_mode_path.stat().st_mode) == 0o644
    wrong_mode_path.unlink()

    write_discovery(
        data_dir,
        host="127.0.0.1",
        port=18001,
        boot_id=new_boot_id(),
        capability=new_capability(),
    )
    path = discovery_path(data_dir)
    os.chmod(path, 0o644)
    with pytest.raises(StageDiscoveryError):
        write_discovery(
            data_dir,
            host="127.0.0.1",
            port=18002,
            boot_id=new_boot_id(),
            capability=new_capability(),
        )
    path.unlink()

    current = write_discovery(
        data_dir,
        host="127.0.0.1",
        port=18003,
        boot_id=new_boot_id(),
        capability=new_capability(),
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["started_at"] = str(int(identity.started_at or "0") + 1)
    path.write_text(json.dumps(payload), encoding="utf-8")
    os.chmod(path, DISCOVERY_FILE_MODE)
    with pytest.raises(StageDiscoveryError):
        read_discovery(data_dir)
    assert current.pid == identity.pid
    assert remove_discovery(data_dir, boot_id=current.boot_id) is True

    assert process_alive(identity.pid)
    assert not process_alive(stale_pid)


def test_platform_process_validation_matrix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert is_supported_platform("linux")
    assert is_supported_platform("darwin")
    assert not is_supported_platform("win32")
    assert not is_supported_platform("cygwin")
    with pytest.raises(UnsupportedPlatformError):
        process_identity(platform="win32")
    with pytest.raises(UnsupportedPlatformError):
        write_discovery(
            tmp_path / "data",
            host="127.0.0.1",
            port=18000,
            boot_id=new_boot_id(),
            capability=new_capability(),
            platform="win32",
        )
    linux_identity = process_identity(platform="linux")
    assert linux_identity.started_at.isdigit()
    assert validate_process_identity(
        pid=linux_identity.pid,
        started_at=linux_identity.started_at,
        executable=linux_identity.executable,
        platform="linux",
    )
    assert not validate_process_identity(
        pid=linux_identity.pid,
        started_at=str(int(linux_identity.started_at) + 1),
        executable=linux_identity.executable,
        platform="linux",
    )
    darwin_identity = process_identity(platform="darwin")
    assert darwin_identity.started_at == ""
    assert os.path.isabs(darwin_identity.executable)
    assert validate_process_identity(
        pid=darwin_identity.pid,
        started_at="",
        executable=darwin_identity.executable,
        platform="darwin",
    )
    assert not validate_process_identity(
        pid=2_000_000_000,
        started_at="",
        executable=darwin_identity.executable,
        platform="darwin",
    )
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    data_dir = tmp_path / "data2"
    data_dir.mkdir()
    with pytest.raises(UnsupportedPlatformError):
        read_discovery(data_dir, platform="win32")


def test_server_web_hidden_404_403_not_401(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = _make_app(tmp_path, monkeypatch, desktop=False, mcp_stage_enabled=True)
    with _loopback_client(app) as client:
        response = client.post(LOCAL_STAGE_PATH, json={})
        assert response.status_code in {403, 404}
        assert response.status_code != 401
        assert response.headers.get("cache-control") == "no-store"
    desktop_app = _make_app(
        tmp_path / "badhost",
        monkeypatch,
        host="0.0.0.0",
        mcp_stage_enabled=True,
    )
    with _loopback_client(desktop_app, port=8123) as client:
        response = client.post(LOCAL_STAGE_PATH, json={})
        assert response.status_code in {403, 404}
        assert response.status_code != 401
    assert desktop_app.state.stage_ipc_capability is None


def test_middleware_order_rate_limiter_handshake_and_hidden_before_routeclass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(
        tmp_path,
        monkeypatch,
        ratelimit_default=1,
        ratelimit_enabled=True,
    )
    names = [
        str(getattr(middleware.cls, "__name__", type(middleware.cls).__name__))
        for middleware in app.user_middleware
    ]
    required_order = [
        "RequestIdMiddleware",
        "SecurityHeadersMiddleware",
        "RateLimitMiddleware",
        "LocalStagePreAuthMiddleware",
        "RouteClassMiddleware",
        "SessionAuthMiddleware",
        "ProfileBindingMiddleware",
        "PersonaBodyCapMiddleware",
    ]
    positions = [names.index(name) for name in required_order]
    assert positions == sorted(positions), names
    assert names.index("ShellSafeMethodGuardMiddleware") < names.index(
        "LocalStagePreAuthMiddleware"
    )

    with _loopback_client(app) as client:
        first = _probe(client)
        assert first.status_code == 401
        assert first.headers["cache-control"] == "no-store"
        assert first.headers.get("x-content-type-options") == "nosniff"
        assert "x-stage-server-proof" in first.headers
        assert "x-stage-server-nonce" in first.headers
        assert "www-authenticate" not in first.headers
        second = _probe(client)
        assert second.status_code == 429
        assert second.headers.get("retry-after")
        assert second.headers.get("x-content-type-options") == "nosniff"


def test_handshake_probe_401_not_auth_failure_and_rate_limited_before_authkit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch)
    with _loopback_client(app) as client:
        client_nonce = new_handshake_nonce()
        response = _probe(client, nonce=client_nonce)
        assert response.status_code == 401
        assert response.headers.get("cache-control") == "no-store"
        assert "www-authenticate" not in response.headers
        proof = response.headers["x-stage-server-proof"]
        server_nonce = response.headers["x-stage-server-nonce"]
        assert len(server_nonce) >= 32
        expected = compute_server_proof(
            cast(str, app.state.stage_ipc_capability),
            nonce=client_nonce,
            boot_id=cast(str, app.state.stage_ipc_boot_id),
            pid=int(app.state.stage_ipc_pid),
            started_at=cast(str, app.state.stage_ipc_started_at),
            executable=cast(str, app.state.stage_ipc_executable),
        )
        assert proof == expected

        duplicate = client.post(
            LOCAL_STAGE_PATH,
            headers=[
                ("X-Stage-Client-Nonce", client_nonce),
                ("X-Stage-Client-Nonce", new_handshake_nonce()),
            ],
        )
        assert duplicate.status_code == 400
        malformed = _probe(client, nonce="short")
        assert malformed.status_code == 400
        with_cookie = client.post(
            LOCAL_STAGE_PATH,
            headers={
                "X-Stage-Client-Nonce": new_handshake_nonce(),
                "Cookie": "sa_session=fake",
            },
        )
        assert with_cookie.status_code == 403
        non_loopback = AnonymousTestClient(
            app,
            base_url="http://127.0.0.1:8123",
            headers={"Host": "127.0.0.1:8123"},
            client=("192.0.2.5", 50000),
        )
        assert _probe(non_loopback).status_code == 403
        bad_host = AnonymousTestClient(
            app,
            base_url="http://localhost:8123",
            headers={"Host": "localhost:8123"},
            client=("127.0.0.1", 50000),
        )
        assert _probe(bad_host).status_code == 403
        assert loopback_peer_allowed(("127.0.0.1", 1))
        assert loopback_peer_allowed(("::1", 1))
        assert not loopback_peer_allowed(("localhost", 1))
        assert loopback_host_header_allowed("127.0.0.1:8200")
        assert loopback_host_header_allowed("[::1]:8200")
        assert not loopback_host_header_allowed("localhost:8200")
        assert not loopback_host_header_allowed("0.0.0.0:8200")


def test_discovery_host_matrix_loopback_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for index, host in enumerate(("127.0.0.1", "::1", "0.0.0.0", "::", "localhost", "192.168.1.5")):
        data_dir = tmp_path / f"data-{index}"
        app = _make_app(
            tmp_path / f"case-{index}",
            monkeypatch,
            host=host,
            port=8200 + index,
            data_dir=data_dir,
        )
        with _loopback_client(app, port=8200 + index):
            allowed = host in {"127.0.0.1", "::1"}
            assert (app.state.stage_ipc_capability is not None) is allowed
            if allowed:
                loaded = read_discovery(data_dir)
                assert loaded.host == host
            else:
                try:
                    exists = discovery_path(data_dir).exists()
                except StageDiscoveryError:
                    exists = False
                assert not exists


def test_aborted_handshake_cache_eviction_requires_rehandshake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch)
    with _loopback_client(app) as client:
        client_nonce = new_handshake_nonce()
        probe = _probe(client, nonce=client_nonce)
        assert probe.status_code == 401
        server_nonce = probe.headers["x-stage-server-nonce"]
        proof = compute_client_proof(
            cast(str, app.state.stage_ipc_capability),
            server_nonce=server_nonce,
            client_nonce=client_nonce,
        )
        cache = cast(HandshakeNonceCache, app.state.stage_ipc_handshake_cache)
        for index in range(256):
            cache.issue(
                server_nonce=f"evict-{index:04d}-{'c' * 32}",
                client_nonce=f"evict-client-{index:04d}-{'d' * 32}",
                connection_key=("127.0.0.1", 90000),
            )
        rejected = client.post(
            LOCAL_STAGE_PATH,
            content=json.dumps(_stage_body()).encode("utf-8"),
            headers={
                "Authorization": "Bearer invalid",
                "X-Stage-Client-Proof": proof,
                "Content-Type": "application/json",
            },
        )
        assert rejected.status_code == 401
        assert "www-authenticate" not in rejected.headers
        assert _map_authenticated_response(401, b"", []) == {"error": "stage_unavailable"}
        assert _map_authenticated_response(
            401,
            b"",
            [("WWW-Authenticate", "Bearer")],
        ) == {"error": "unauthorized"}


def test_proof_less_401_maps_stage_unavailable() -> None:
    assert _map_authenticated_response(401, b"", []) == {"error": "stage_unavailable"}
    assert _map_authenticated_response(
        401,
        b"",
        [("www-authenticate", "Bearer")],
    ) == {"error": "unauthorized"}
    assert _map_authenticated_response(404, b'{"error":"not_found"}', []) == {"error": "not_found"}
    assert _map_authenticated_response(404, b'{"detail":"Not found"}', []) == {
        "error": "stage_unavailable"
    }
    assert _map_authenticated_response(409, b"", []) == {"error": "operation_conflict"}
    assert _map_authenticated_response(410, b"", []) == {"error": "expired"}
    assert _map_authenticated_response(413, b"", []) == {"error": "invalid_request"}
    assert _map_authenticated_response(422, b"", []) == {"error": "invalid_request"}
    assert _map_authenticated_response(429, b"", []) == {"error": "rate_limited"}
    assert _map_authenticated_response(503, b'{"error":"epoch_unavailable"}', []) == {
        "error": "epoch_unavailable"
    }
    assert _map_authenticated_response(503, b'{"detail":"x"}', []) == {"error": "stage_unavailable"}


def test_full_middleware_stack_profile_binding_body_cap_413(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    _stub_service(monkeypatch, {"ok": True})
    with _loopback_client(app) as client:
        _cookie, _csrf, profile_id = mint_session(app, "stack-stage@study.local")
        token, _binding_id = mint_binding_token(
            app,
            profile_id=profile_id,
            scopes=["study.stage"],
            stage_enabled=True,
        )
        oversized = json.dumps(
            _stage_body(selection={"kind": "text", "text": "x" * 70000, "redacted": False})
        ).encode("utf-8")
        assert len(oversized) > local_stage_client.LOCAL_STAGE_MAX_BODY_BYTES
        response = _post_stage(client, app, token, oversized)
        assert response.status_code == 413
        assert response.headers.get("cache-control") == "no-store"
        assert response.headers.get("x-content-type-options") == "nosniff"
        assert response.json()["detail"]["code"] == "payload_too_large"
        assert "x" * 100 not in response.text

        success = _post_stage(client, app, token, _stage_body())
        assert success.status_code == 200, success.text
        assert success.json() == {"ok": True}
        assert success.headers.get("cache-control") == "no-store"


def _make_receipt(
    *,
    profile_id: str,
    binding_id: str,
    binding_epoch: int,
    operation_id: str | None = None,
) -> ContextReceipt:
    created = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
    return ContextReceipt(
        profile_id=profile_id,
        binding_id=binding_id,
        binding_epoch=binding_epoch,
        client_id="flag-helper",
        client_kind="harness",
        created_via="external_harness",
        operation_id=operation_id or str(uuid.uuid4()),
        request_mac="a" * 64,
        request_mac_version="v1",
        status="staged",
        intent="explain",
        selection_kind="text",
        has_question=False,
        byte_size=10,
        created_at=created,
        updated_at=created,
        expires_at=created.replace(minute=10),
        purge_after=created.replace(day=21, minute=10),
    )


def test_local_stage_status_and_transport_error_mapping_401_403_404_409_410_413_422_429_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    _stub_service(monkeypatch, {"ok": True})
    with _loopback_client(app) as client:
        _cookie, _csrf, profile_id = mint_session(app, "status-stage@study.local")
        token, _binding_id = mint_binding_token(
            app,
            profile_id=profile_id,
            scopes=["study.stage"],
            stage_enabled=True,
        )
        unauthorized = _post_stage(client, app, "invalid-token", _stage_body())
        assert unauthorized.status_code == 401
        assert unauthorized.headers.get("www-authenticate") == "Bearer"

        invalid_json = _post_stage(client, app, token, b"{not-json")
        assert invalid_json.status_code == 422
        assert invalid_json.json() == {"error": "invalid_request"}

        unknown = _post_stage(client, app, token, {"v": 1, "tool": "other", "arguments": {}})
        assert unknown.status_code == 422
        assert unknown.json() == {"error": "invalid_request"}

        _stub_service(monkeypatch, McpConflict("conflict"))
        conflict = _post_stage(client, app, token, _stage_body())
        assert conflict.status_code == 409
        assert conflict.json() == {"error": "operation_conflict"}

        class ExpiredError(McpError):
            code = "expired"
            status = 410

        _stub_service(monkeypatch, ExpiredError())
        expired = _post_stage(client, app, token, _stage_body())
        assert expired.status_code == 410
        assert expired.json() == {"error": "expired"}

        class RateLimitedError(McpError):
            code = "rate_limited"
            status = 429

        _stub_service(monkeypatch, RateLimitedError())
        limited = _post_stage(client, app, token, _stage_body())
        assert limited.status_code == 429
        assert limited.json() == {"error": "rate_limited"}

        _stub_service(monkeypatch, {"error": "not_found"})
        not_found = _post_stage(client, app, token, _stage_body())
        assert not_found.status_code == 404
        assert not_found.json() == {"error": "not_found"}

        _stub_service(monkeypatch, {"receipt_id": str(uuid.uuid4())})
        app.state.mcp_store_ready = False
        unavailable = _post_stage(client, app, token, _stage_body())
        assert unavailable.status_code == 503
        assert unavailable.json() == {"error": "stage_unavailable"}
        app.state.mcp_store_ready = True

        _stub_service(monkeypatch, {"ok": True})
        with app.state.session_factory() as session:
            session.execute(
                text("UPDATE instance_settings SET value = '0' WHERE key = :key"),
                {"key": FLAG_KEY},
            )
            session.commit()
        mismatch = _post_stage(client, app, token, _stage_body())
        assert mismatch.status_code == 503
        assert mismatch.json() == {"error": "stage_unavailable"}
        with app.state.session_factory() as session:
            session.execute(
                text("UPDATE instance_settings SET value = '1' WHERE key = :key"),
                {"key": FLAG_KEY},
            )
            session.commit()

    off_app = _make_app(tmp_path / "off", monkeypatch, mcp_stage_enabled=False)
    with _loopback_client(off_app, port=8190) as client:
        _cookie, _csrf, profile_id = mint_session(off_app, "off-stage@study.local")
        token, _binding_id = mint_binding_token(
            off_app,
            profile_id=profile_id,
            scopes=["study.read"],
        )
        forbidden = _post_stage(client, off_app, token, _stage_body())
        assert forbidden.status_code == 403
        assert forbidden.json() == {"error": "forbidden_scope"}


def test_full_descriptor_stage_flag_and_live_value_only_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app) as client:
        cookie, csrf, profile_id = mint_session(app, "desc@study.local")
        headers = {
            "Cookie": cookie,
            "X-CSRF-Token": csrf,
            "X-Profile-Id": profile_id,
        }
        descriptor = client.get("/api/v1/mcp-server/descriptor", headers=headers)
        assert descriptor.status_code == 200, descriptor.text
        body = descriptor.json()
        assert body["stage_enabled"] is True
        assert "study_stage_selection" in {tool["name"] for tool in body["tools"]}
        assert (
            next(tool for tool in body["tools"] if tool["name"] == "study_stage_selection")["scope"]
            == "study.stage"
        )
        with app.state.session_factory() as session:
            session.execute(
                text("UPDATE instance_settings SET value = '0' WHERE key = :key"),
                {"key": FLAG_KEY},
            )
            session.commit()
        failed = client.get("/api/v1/mcp-server/descriptor", headers=headers)
        assert failed.status_code == 200
        assert failed.json()["stage_enabled"] is False
        assert "study_stage_selection" not in {tool["name"] for tool in failed.json()["tools"]}


def test_child_direct_execute_tool_blocked_no_child_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch)
    with _loopback_client(app):
        _cookie, _csrf, profile_id = mint_session(app, "child-guard@study.local")
        token, binding_id = mint_binding_token(app, profile_id=profile_id)
        with app.state.session_factory() as session:
            binding = binding_service.verify_binding_token(session, token)
            before = list(session.scalars(select(McpAudit)))
            result = mcp_service.execute_tool(
                session,
                binding,
                "study_stage_selection",
                {"profile_id": profile_id},
            )
            assert result == {"error": "stage_unavailable"}
            session.commit()
            after = list(session.scalars(select(McpAudit)))
            assert len(after) == len(before)

        class BrokenFactory:
            def __call__(self) -> Any:
                raise AssertionError("direct stage execution must not open a session")

        assert mcp_service.execute_bound_tool(
            cast(Any, BrokenFactory()),
            token,
            "study_stage_selection",
            {},
        ) == {"error": "stage_unavailable"}
        assert binding_id


def test_stage_flag_helper_actual_state_audit_strategies_and_snapshot_equality(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _cookie, _csrf, profile_id = mint_session(app, "flag-helper@study.local")
        _token, binding_id = mint_binding_token(
            app,
            profile_id=profile_id,
            scopes=["study.stage"],
            stage_enabled=True,
        )
        with app.state.session_factory() as session:
            binding = session.get(McpBinding, binding_id)
            assert binding is not None
            session.add(
                _make_receipt(
                    profile_id=profile_id,
                    binding_id=binding_id,
                    binding_epoch=binding.epoch,
                )
            )
            session.commit()

        class StoreStub:
            def __init__(self, entries: dict[str, str]) -> None:
                self.entries = entries

            def entry_count(self) -> int:
                return len(self.entries)

            def clear_all(self) -> None:
                self.entries.clear()

        snapshots: list[Any] = []
        store = StoreStub({"r1": "payload"})
        with app.state.session_factory() as session:
            reset = force_stage_flag_off(
                session,
                reason="restore",
                audit_mode="savepoint",
                stage_store=store,
                snapshot_setter=snapshots.append,
            )
            assert reset is True
            session.commit()
        assert store.entries == {}
        with app.state.session_factory() as session:
            live = read_live_stage_flag_snapshot(session)
            assert live is not None and snapshots == [live]
            assert live[0] == "0"
            assert list(session.scalars(select(ContextReceipt))) == []
            rows = list(session.scalars(select(AuditEvent)))
            assert len(rows) == 1
            assert rows[0].action == "mcp.stage.restore_reset"
            assert rows[0].actor == "system"
            assert rows[0].resource == "mcp_stage_enabled"
            assert rows[0].outcome == "ok"
            assert rows[0].details == {
                "reason": "restore",
                "receipts_deleted": "true",
                "payloads_cleared": "true",
            }

        with app.state.session_factory() as session:
            second = force_stage_flag_off(
                session,
                reason="restore",
                audit_mode="savepoint",
                stage_store=store,
                snapshot_setter=snapshots.append,
            )
            assert second is False
            session.commit()
            assert len(list(session.scalars(select(AuditEvent)))) == 1

        store_flag = StoreStub({})
        with app.state.session_factory() as session:
            flag_row = session.get(InstanceSetting, FLAG_KEY)
            assert flag_row is not None
            flag_row.value = "1"
            flag_row.updated_at = datetime(2026, 12, 20, 10, 0)
            session.commit()
        with app.state.session_factory() as session:
            reset_flag_only = force_stage_flag_off(
                session,
                reason="flag_only",
                audit_mode="savepoint",
                stage_store=store_flag,
            )
            assert reset_flag_only is True
            session.commit()
        with app.state.session_factory() as session:
            latest = list(session.scalars(select(AuditEvent).order_by(AuditEvent.created_at)))
            assert latest[-1].details == {
                "reason": "flag_only",
                "receipts_deleted": "false",
                "payloads_cleared": "false",
            }

        with app.state.session_factory() as session:
            owner = session.get(McpBinding, binding_id)
            assert owner is not None
            session.add(
                _make_receipt(
                    profile_id=profile_id,
                    binding_id=binding_id,
                    binding_epoch=owner.epoch,
                )
            )
            session.commit()
        with app.state.session_factory() as session:
            reset_receipts = force_stage_flag_off(
                session,
                reason="already_zero_receipts",
                audit_mode="savepoint",
                stage_store=StoreStub({}),
            )
            assert reset_receipts is True
            session.commit()
        with app.state.session_factory() as session:
            latest = list(session.scalars(select(AuditEvent).order_by(AuditEvent.created_at)))
            assert latest[-1].details == {
                "reason": "already_zero_receipts",
                "receipts_deleted": "true",
                "payloads_cleared": "false",
            }

        import app.services.mcp.stage_flag as stage_flag_module
        from app.auth.stores import StudyAuditSink

        audit_sink_original = StudyAuditSink

        class FailingSink:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                del args, kwargs

            def record_in_session(self, session: Any, event: Any) -> None:
                del session, event
                raise RuntimeError("audit down")

        with app.state.session_factory() as session:
            flag_row = session.get(InstanceSetting, FLAG_KEY)
            assert flag_row is not None
            flag_row.value = "1"
            flag_row.updated_at = datetime(2026, 12, 20, 10, 0)
            session.commit()
        monkeypatch.setattr(stage_flag_module, "StudyAuditSink", FailingSink)
        snapshots.clear()
        with app.state.session_factory() as session:
            reset_commit = force_stage_flag_off(
                session,
                reason="commit_failure",
                audit_mode="commit_then_audit",
                stage_store=StoreStub({}),
                snapshot_setter=snapshots.append,
            )
            assert reset_commit is True
        with app.state.session_factory() as session:
            live = read_live_stage_flag_snapshot(session)
            assert live is not None and live[0] == "0"
            assert snapshots and snapshots[-1] == live
            assert all(
                row.details.get("reason") != "commit_failure"
                for row in session.scalars(select(AuditEvent))
                if isinstance(row.details, dict)
            )

        with app.state.session_factory() as session:
            flag_row = session.get(InstanceSetting, FLAG_KEY)
            assert flag_row is not None
            flag_row.value = "1"
            flag_row.updated_at = datetime(2026, 12, 20, 10, 0)
            session.commit()
        with app.state.session_factory() as session:
            reset_savepoint = force_stage_flag_off(
                session,
                reason="savepoint_failure",
                audit_mode="savepoint",
                stage_store=StoreStub({}),
            )
            assert reset_savepoint is True
            session.commit()
        with app.state.session_factory() as session:
            live = read_live_stage_flag_snapshot(session)
            assert live is not None and live[0] == "0"
            assert all(
                row.details.get("reason") != "savepoint_failure"
                for row in session.scalars(select(AuditEvent))
                if isinstance(row.details, dict)
            )
        monkeypatch.setattr(stage_flag_module, "StudyAuditSink", audit_sink_original)


def test_restore_marker_and_row_none_child_fail_closed_then_boot_resets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    data_dir = Path(app.state.settings.data_dir)
    with _loopback_client(app):
        _cookie, _csrf, profile_id = mint_session(app, "epoch-child@study.local")
        token, binding_id = mint_binding_token(
            app,
            profile_id=profile_id,
            scopes=["study.stage"],
            stage_enabled=True,
        )
        with app.state.session_factory() as session:
            binding = session.get(McpBinding, binding_id)
            assert binding is not None
            existing = session.get(McpEpoch, "current")
            assert existing is not None
            existing.epoch = 3
            existing.restore_marker = "marker-old"
            flag_row = session.get(InstanceSetting, FLAG_KEY)
            assert flag_row is not None
            flag_row.value = "1"
            session.commit()
        marker_path = data_dir / binding_service.EPOCH_MARKER_FILENAME
        marker_path.unlink(missing_ok=True)
        with app.state.session_factory() as session:
            before_epoch = session.get(McpEpoch, "current").epoch
            before_flag = session.get(InstanceSetting, FLAG_KEY).value
            session.execute(delete(AuditEvent))
            session.commit()
        with pytest.raises(McpEpochNotReady):
            ensure_epoch_ready(
                app.state.session_factory,
                data_dir=data_dir,
                initialize_if_missing=True,
            )
        assert not marker_path.exists()
        with app.state.session_factory() as session:
            assert session.get(McpEpoch, "current").epoch == before_epoch
            assert session.get(InstanceSetting, FLAG_KEY).value == before_flag
            assert list(session.scalars(select(AuditEvent))) == []

        with app.state.session_factory() as session:
            session.execute(delete(McpEpoch))
            session.commit()
        marker_path.write_text(
            json.dumps({"marker": "marker-old", "epoch": 3}),
            encoding="utf-8",
        )
        with pytest.raises(McpEpochNotReady):
            ensure_epoch_ready(
                app.state.session_factory,
                data_dir=data_dir,
                initialize_if_missing=True,
                manage_stage_flag=True,
                stage_flag_callback=None,
            )
        with app.state.session_factory() as session:
            assert session.get(McpEpoch, "current") is None
            assert session.get(InstanceSetting, FLAG_KEY).value == before_flag
        assert marker_path.is_file()

        snapshots: list[Any] = []

        def callback(session: Any, reason: str) -> bool:
            return force_stage_flag_off(
                session,
                reason=reason,
                audit_mode="savepoint",
                stage_store=None,
            )

        result = ensure_epoch_ready(
            app.state.session_factory,
            data_dir=data_dir,
            initialize_if_missing=True,
            manage_stage_flag=True,
            stage_flag_callback=callback,
            snapshot_setter=snapshots.append,
        )
        assert result.bumped is True and result.epoch == 4
        assert marker_path.is_file()
        with app.state.session_factory() as session:
            live = read_live_stage_flag_snapshot(session)
            assert live is not None and live[0] == "0"
            assert snapshots[-1] == live
            audits = list(session.scalars(select(AuditEvent)))
            assert audits and audits[-1].action == "mcp.stage.restore_reset"
            try:
                binding_service.verify_binding_token(session, token)
                raise AssertionError("binding must be revoked after owner reset")
            except McpError as error:
                assert error.code == "unauthorized"


def test_duplicate_envelope_key_rejected_via_local_stage() -> None:
    with pytest.raises(ValueError):
        local_stage_client.parse_strict_json_object(
            b'{"v":1,"tool":"study_stage_selection","tool":"study_stage_selection","arguments":{}}'
        )
    assert local_stage_client.parse_strict_json_object(
        b'{"v":1,"tool":"study_stage_selection","arguments":{}}'
    ) == {"v": 1, "tool": "study_stage_selection", "arguments": {}}


def test_stage_flag_absent_row_corrupt_generation_and_missing_trigger_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _cookie, _csrf, profile_id = mint_session(app, "repair-stage@study.local")
        mint_binding_token(
            app,
            profile_id=profile_id,
            scopes=["study.stage"],
            stage_enabled=True,
        )
        with app.state.session_factory() as session:
            session.execute(
                text("DELETE FROM instance_settings WHERE key = :key"),
                {"key": FLAG_KEY},
            )
            session.execute(
                text("UPDATE instance_settings SET value = 'bad' WHERE key = :key"),
                {"key": GENERATION_KEY},
            )
            session.commit()
        with app.state.session_factory() as session:
            assert read_live_stage_flag_snapshot(session) is None
            session.execute(text("DROP TRIGGER IF EXISTS trg_mcp_stage_enabled_upd"))
            session.commit()
        snapshots: list[Any] = []
        with app.state.session_factory() as session:
            reset = force_stage_flag_off(
                session,
                reason="repair",
                audit_mode="savepoint",
                stage_store=None,
                snapshot_setter=snapshots.append,
            )
            assert reset is True
            session.commit()
        with app.state.session_factory() as session:
            live = read_live_stage_flag_snapshot(session)
            assert live is not None and live[0] == "0"
            assert snapshots[-1] == live
            trigger_names = {
                str(row[0])
                for row in session.execute(
                    text(
                        "SELECT name FROM sqlite_master WHERE type = 'trigger' "
                        "AND name LIKE 'trg_mcp_stage_enabled%'"
                    )
                )
            }
            assert trigger_names == {"trg_mcp_stage_enabled_ins", "trg_mcp_stage_enabled_upd"}
            audit_rows = list(session.scalars(select(AuditEvent)))
            assert audit_rows[-1].details == {
                "reason": "repair",
                "receipts_deleted": "false",
                "payloads_cleared": "false",
            }
        with app.state.session_factory() as session:
            flag_row = session.get(InstanceSetting, FLAG_KEY)
            assert flag_row is not None
            flag_row.value = "1"
            flag_row.updated_at = datetime(2026, 12, 20, 10, 0)
            session.commit()
            live_after = read_live_stage_flag_snapshot(session)
            assert live_after is not None
            before_generation = live_after[2]
        with app.state.session_factory() as session:
            reset_again = force_stage_flag_off(
                session,
                reason="repair_again",
                audit_mode="savepoint",
                stage_store=None,
            )
            assert reset_again is True
            session.commit()
        with app.state.session_factory() as session:
            final = read_live_stage_flag_snapshot(session)
            assert final is not None and final[0] == "0"
            assert final[2] == before_generation + 1


def test_pair_and_exchange_stage_scope_gated_by_effective_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    enabled = _make_app(tmp_path / "enabled", monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(enabled) as client:
        cookie, csrf, profile_id = mint_session(enabled, "pair-stage@study.local")
        headers = {
            "Cookie": cookie,
            "X-CSRF-Token": csrf,
            "X-Profile-Id": profile_id,
        }
        paired = client.post(
            "/api/v1/me/mcp-clients/pair",
            json={
                "client_id": "stage-harness",
                "client_kind": "harness",
                "scopes": ["study.stage"],
            },
            headers=headers,
        )
        assert paired.status_code == 200, paired.text
        assert paired.json()["scopes"] == ["study.stage"]
        code = paired.json()["code"]
        exchange_client = AnonymousTestClient(
            enabled,
            base_url="http://127.0.0.1:8123",
            headers={
                "Host": "127.0.0.1:8123",
                "Origin": "http://127.0.0.1:8123",
            },
            client=("127.0.0.1", 50001),
        )
        exchanged = exchange_client.post(
            "/api/v1/me/mcp-clients/exchange",
            json={
                "code": code,
                "client_id": "stage-harness",
                "client_kind": "harness",
            },
        )
        assert exchanged.status_code == 200, exchanged.text
        assert "study.stage" in exchanged.json()["scopes"]

    disabled = _make_app(tmp_path / "disabled", monkeypatch, mcp_stage_enabled=False)
    with _loopback_client(disabled, port=8191) as client:
        cookie, csrf, profile_id = mint_session(disabled, "pair-off@study.local")
        headers = {
            "Cookie": cookie,
            "X-CSRF-Token": csrf,
            "X-Profile-Id": profile_id,
        }
        rejected = client.post(
            "/api/v1/me/mcp-clients/pair",
            json={
                "client_id": "stage-harness",
                "client_kind": "harness",
                "scopes": ["study.stage"],
            },
            headers=headers,
        )
        assert rejected.status_code in {400, 422}, rejected.text


@pytest.fixture
def allow_loopback_sockets(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    saved = {name: socket.socket.__dict__.get(name) for name in ("connect", "connect_ex")}
    original_create = socket.create_connection
    default_timeout: Any = cast(Any, socket)._GLOBAL_DEFAULT_TIMEOUT

    def real_create_connection(
        address: tuple[str, int],
        timeout: float | object = default_timeout,
        source_address: tuple[str, int] | None = None,
    ) -> socket.socket:
        del source_address
        host, port = address
        last_error: OSError | None = None
        for family, socktype, proto, _canon, sockaddr in socket.getaddrinfo(
            host, port, 0, socket.SOCK_STREAM
        ):
            sock = socket.socket(family, socktype, proto)
            try:
                if timeout is not default_timeout:
                    sock.settimeout(cast(float, timeout))
                sock.connect(sockaddr)
                return sock
            except OSError as error:
                last_error = error
                sock.close()
        if last_error is not None:
            raise last_error
        raise OSError("connect failed")

    for name, original in saved.items():
        if original is not None:
            delattr(socket.socket, name)
    monkeypatch.setattr(socket, "create_connection", real_create_connection)
    try:
        yield
    finally:
        for name, original in saved.items():
            if original is not None:
                setattr(socket.socket, name, original)
        monkeypatch.setattr(socket, "create_connection", original_create)


def test_stale_discovery_port_reuse_does_not_leak_bearer_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    allow_loopback_sockets: None,
) -> None:
    del allow_loopback_sockets
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    port = int(listener.getsockname()[1])
    listener.listen(1)
    listener.settimeout(3.0)
    seen: list[bytes] = []

    def serve() -> None:
        try:
            conn, _addr = listener.accept()
        except OSError:
            return
        conn.settimeout(2.0)
        try:
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 8192:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            seen.append(data)
            conn.sendall(
                b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n"
                b"Cache-Control: no-store\r\nConnection: close\r\n\r\n"
            )
        finally:
            conn.close()
            listener.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    write_discovery(
        data_dir,
        host="127.0.0.1",
        port=port,
        boot_id=new_boot_id(),
        capability=new_capability(),
    )
    token_sentinel = "STAGE-SENTINEL-BEARER-TOKEN-0123456789"
    result = forward_stage_selection(token_sentinel, _stage_body()["arguments"], data_dir=data_dir)
    thread.join(timeout=3.0)
    assert result == {"error": "stage_unavailable"}
    assert seen
    lower = seen[0].lower()
    assert b"authorization" not in lower
    assert token_sentinel.encode() not in seen[0]
    assert b"x-stage-client-nonce" in lower


def test_same_connection_handshake_no_bearer_to_replacement_listener(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    allow_loopback_sockets: None,
) -> None:
    del allow_loopback_sockets
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    capability = new_capability()
    boot_id = new_boot_id()
    identity = process_identity()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    port = int(listener.getsockname()[1])
    listener.listen(2)
    listener.settimeout(3.0)
    seen: list[bytes] = []

    def serve() -> None:
        try:
            conn, _addr = listener.accept()
        except OSError:
            return
        conn.settimeout(2.0)
        try:
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 8192:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            seen.append(data)
            client_nonce = ""
            for line in data.decode("latin-1").split("\r\n"):
                if line.lower().startswith("x-stage-client-nonce:"):
                    client_nonce = line.split(":", 1)[1].strip()
            server_nonce = new_handshake_nonce()
            proof = compute_server_proof(
                capability,
                nonce=client_nonce,
                boot_id=boot_id,
                pid=identity.pid,
                started_at=identity.started_at,
                executable=identity.executable,
            )
            response = (
                "HTTP/1.1 401 Unauthorized\r\n"
                "Content-Length: 0\r\n"
                "Cache-Control: no-store\r\n"
                f"X-Stage-Server-Proof: {proof}\r\n"
                f"X-Stage-Server-Nonce: {server_nonce}\r\n"
                "Connection: close\r\n\r\n"
            ).encode()
            conn.sendall(response)
        finally:
            conn.close()
        listener.settimeout(0.5)
        try:
            second, _addr = listener.accept()
            second.settimeout(0.2)
            try:
                seen.append(second.recv(4096))
            finally:
                second.close()
        except OSError:
            pass
        finally:
            listener.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    write_discovery(
        data_dir,
        host="127.0.0.1",
        port=port,
        boot_id=boot_id,
        capability=capability,
        pid=identity.pid,
        started_at=identity.started_at,
        executable=identity.executable,
    )
    token_sentinel = "STAGE-SENTINEL-BEARER-NO-RECONNECT"
    result = forward_stage_selection(token_sentinel, _stage_body()["arguments"], data_dir=data_dir)
    thread.join(timeout=3.0)
    assert result == {"error": "stage_unavailable"}
    assert all(token_sentinel.encode() not in blob for blob in seen)
    assert len(seen) <= 1


def test_real_uvicorn_and_stdio_child_forward_stage_selection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    allow_loopback_sockets: None,
) -> None:
    del allow_loopback_sockets
    import uvicorn

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SA_SHELL", raising=False)
    monkeypatch.delenv("SA_BROWSER_ENTRYPOINT", raising=False)
    data_dir = tmp_path / "data"
    config_dir = tmp_path / "config"
    app = create_app(
        Settings(
            data_dir=data_dir,
            config_dir=config_dir,
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
            public_url="http://testserver",
            identity_mode=IdentityMode.DESKTOP,
            mcp_stage_enabled=True,
        )
    )
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    app.state.stage_ipc_host = "127.0.0.1"
    app.state.stage_ipc_port = port
    ensure_epoch_ready(
        app.state.session_factory,
        data_dir=data_dir,
        initialize_if_missing=True,
    )
    _cookie, _csrf, profile_id = mint_session(app, "stdio-stage@study.local")
    token, _binding_id = mint_binding_token(
        app,
        profile_id=profile_id,
        scopes=["study.stage"],
        stage_enabled=True,
    )
    expected = {
        "receipt_id": str(uuid.uuid4()),
        "status": "staged",
        "expires_at": "2099-01-01T00:00:00Z",
        "claim_path": f"/selections?receipt={uuid.uuid4()}",
    }
    calls = _stub_service(monkeypatch, expected)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            access_log=False,
        )
    )
    thread = threading.Thread(target=server.run, name="stage-uvicorn", daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if getattr(app.state, "boot_complete", False) and getattr(
                app.state, "stage_ipc_capability", None
            ):
                try:
                    if read_discovery(data_dir).port == port:
                        break
                except StageDiscoveryError:
                    pass
            if not thread.is_alive():
                raise AssertionError("uvicorn stopped before ready")
            time.sleep(0.05)
        else:
            raise AssertionError("uvicorn stage server not ready")
        direct = forward_stage_selection(
            token,
            _stage_body()["arguments"],
            data_dir=data_dir,
        )
        assert direct == expected
        assert calls

        async def scenario() -> None:
            env = dict(os.environ)
            env["SA_DATA_DIR"] = str(data_dir)
            env["SA_CONFIG_DIR"] = str(config_dir)
            env["HOME"] = str(tmp_path / "home")
            env["SA_MCP_BINDING_TOKEN"] = token
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "studyassistant", "mcp"],
                cwd=str(Path(__file__).resolve().parent.parent),
                env=env,
            )
            async with (
                stdio_client(params) as (read, write),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                tools = await session.list_tools()
                assert "study_stage_selection" in {tool.name for tool in tools.tools}
                result = await session.call_tool(
                    "study_stage_selection",
                    _stage_body()["arguments"],
                )
                content = ""
                for item in result.content:
                    value = getattr(item, "text", None)
                    if isinstance(value, str):
                        content = value
                        break
                parsed = json.loads(content)
                assert parsed == expected

        anyio.run(scenario)
        assert len(calls) >= 2
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        if thread.is_alive():
            server.force_exit = True
            thread.join(timeout=2)


def test_desktop_unsupported_platform_503_and_handler_requires_preauth_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    monkeypatch.setattr("app.middleware.is_supported_platform", lambda platform=None: False)
    with _loopback_client(app) as client:
        response = client.post(LOCAL_STAGE_PATH, json={})
        assert response.status_code == 503
        assert response.json() == {"error": "stage_unavailable"}
        assert response.headers.get("cache-control") == "no-store"

    marker_app = _make_app(tmp_path / "marker", monkeypatch, mcp_stage_enabled=True)
    request = StarletteRequest(
        {
            "type": "http",
            "method": "POST",
            "path": LOCAL_STAGE_PATH,
            "raw_path": LOCAL_STAGE_PATH.encode("ascii"),
            "query_string": b"",
            "headers": [],
            "app": marker_app,
            "state": {},
            "client": ("127.0.0.1", 50000),
            "scheme": "http",
            "server": ("127.0.0.1", 8123),
        }
    )
    hidden = anyio.run(local_mcp_stage._handle_local_stage, request)
    assert hidden.status_code == 404
    body = hidden.body
    assert isinstance(body, bytes)
    assert json.loads(body) == {"detail": "Not found"}


def test_local_stage_path_variants_and_methods_never_bypass_preauth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    variants: list[tuple[str, str, list[tuple[str, str]] | None]] = [
        ("POST", f"{LOCAL_STAGE_PATH}/", None),
        ("GET", LOCAL_STAGE_PATH, None),
        ("POST", f"{LOCAL_STAGE_PATH}?x=1", None),
        ("POST", "/api/v1/local//mcp-stage", None),
        ("POST", "/api/v1/local%2fmcp-stage", None),
        (
            "POST",
            LOCAL_STAGE_PATH,
            [("Host", "127.0.0.1:8123"), ("Host", "127.0.0.1:8123")],
        ),
    ]
    for desktop in (True, False):
        app = _make_app(
            tmp_path / f"case-{desktop}",
            monkeypatch,
            desktop=desktop,
            mcp_stage_enabled=True,
        )
        with _loopback_client(app) as client:
            for method, url, headers in variants:
                response = client.request(method, url, headers=headers)
                assert response.status_code != 401, (desktop, method, url, response.text)
                if desktop:
                    assert response.status_code == 400, (
                        method,
                        url,
                        response.status_code,
                        response.text,
                    )
                else:
                    assert response.status_code in {403, 404}, (
                        method,
                        url,
                        response.status_code,
                    )


def test_discovery_cleanup_keeps_other_live_data_dir_instance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    data_a = tmp_path / "data-a"
    data_b = tmp_path / "data-b"
    data_a.mkdir()
    data_b.mkdir()
    boot_a = new_boot_id()
    boot_b = new_boot_id()
    write_discovery(
        data_a,
        host="127.0.0.1",
        port=18010,
        boot_id=boot_a,
        capability=new_capability(),
    )
    write_discovery(
        data_b,
        host="127.0.0.1",
        port=18011,
        boot_id=boot_b,
        capability=new_capability(),
    )
    removed = cleanup_stale_discovery(data_a, current_boot_id=new_boot_id())
    assert discovery_path(data_a) in removed
    assert not discovery_path(data_a).exists()
    assert discovery_path(data_b).exists()
    assert read_discovery(data_b).boot_id == boot_b
    write_discovery(
        data_a,
        host="127.0.0.1",
        port=18012,
        boot_id=new_boot_id(),
        capability=new_capability(),
    )
    assert discovery_path(data_b).exists()
    assert read_discovery(data_a).port == 18012
    assert read_discovery(data_b).port == 18011


def test_platform_darwin_fallback_unknown_posix_and_host_port_numeric(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert {"linux", "darwin"} == SUPPORTED_PLATFORMS
    assert is_supported_platform("linux")
    assert is_supported_platform("darwin")
    assert not is_supported_platform("win32")
    assert not is_supported_platform("freebsd")
    assert not is_supported_platform("openbsd7")
    with pytest.raises(UnsupportedPlatformError):
        process_identity(platform="freebsd")
    with pytest.raises(UnsupportedPlatformError):
        write_discovery(
            tmp_path / "unknown",
            host="127.0.0.1",
            port=18000,
            boot_id=new_boot_id(),
            capability=new_capability(),
            platform="freebsd",
        )
    assert loopback_host_header_allowed("127.0.0.1:8200")
    assert loopback_host_header_allowed("[::1]:8200")
    assert loopback_host_header_allowed("::1")
    assert not loopback_host_header_allowed("127.0.0.1:abc")
    assert not loopback_host_header_allowed("[::1]:abc")
    assert not loopback_host_header_allowed("127.0.0.1:")
    assert not loopback_host_header_allowed("localhost:8200")
    assert not loopback_host_header_allowed("127.0.0.1:8200:1")

    monkeypatch.setenv("HOME", str(tmp_path / "darwin-home"))
    data_dir = tmp_path / "darwin-data"
    data_dir.mkdir()
    boot_id = new_boot_id()
    capability = new_capability()
    darwin_identity = process_identity(platform="darwin")
    assert darwin_identity.started_at == ""
    discovery = write_discovery(
        data_dir,
        host="127.0.0.1",
        port=19000,
        boot_id=boot_id,
        capability=capability,
        pid=darwin_identity.pid,
        started_at=darwin_identity.started_at,
        executable=darwin_identity.executable,
        platform="darwin",
    )
    assert "Library/Application Support/StudyAssistant-runtime" in str(discovery.path)
    loaded = read_discovery(data_dir, platform="darwin")
    assert loaded.started_at == ""
    assert loaded.pid == os.getpid()
    assert loaded.capability == capability
    nonce = new_handshake_nonce()
    server_nonce = new_handshake_nonce()
    proof = compute_server_proof(
        loaded.capability,
        nonce=nonce,
        boot_id=loaded.boot_id,
        pid=loaded.pid,
        started_at=loaded.started_at,
        executable=loaded.executable,
    )
    client_proof = compute_client_proof(
        loaded.capability,
        server_nonce=server_nonce,
        client_nonce=nonce,
    )
    assert len(proof) == 64 and len(client_proof) == 64
    assert validate_process_identity(
        pid=loaded.pid,
        started_at=loaded.started_at,
        executable=loaded.executable,
        platform="darwin",
    )
    assert not validate_process_identity(
        pid=2_000_000_000,
        started_at="",
        executable=loaded.executable,
        platform="darwin",
    )
    assert remove_discovery(data_dir, boot_id=boot_id, platform="darwin") is True
    assert not discovery.path.exists()


def test_stage_binding_requires_boot_snapshot_effective_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=False)
    with _loopback_client(app):
        _cookie, _csrf, profile_id = mint_session(app, "snapshot-stage@study.local")
        token, binding_id = mint_binding_token(
            app,
            profile_id=profile_id,
            scopes=["study.stage"],
            stage_enabled=True,
        )
        boot_snapshot = app.state.mcp_stage_flag_snapshot
        assert boot_snapshot is not None and boot_snapshot[0] == "0"
        with app.state.session_factory() as session:
            flag_row = session.get(InstanceSetting, FLAG_KEY)
            assert flag_row is not None
            flag_row.value = "1"
            flag_row.updated_at = datetime(2026, 12, 20, 10, 0)
            session.commit()
        with app.state.session_factory() as session:
            live = read_live_stage_flag_snapshot(session)
            assert live is not None and live[0] == "1"
            assert not effective_stage_flag(session, boot_snapshot)
            with pytest.raises(McpError) as error:
                binding_service.verify_binding_token(
                    session,
                    token,
                    required_scope="study.stage",
                    stage_snapshot=boot_snapshot,
                )
            assert error.value.code == "forbidden_scope"
            with pytest.raises(McpError) as no_snapshot:
                binding_service.verify_binding_token(
                    session,
                    token,
                    required_scope="study.stage",
                )
            assert no_snapshot.value.code == "forbidden_scope"
            resolved = binding_service.verify_binding_token(session, token, required_scope=None)
            with pytest.raises(McpError) as recheck_error:
                binding_service.recheck_binding_for_use(
                    session,
                    resolved,
                    required_scope="study.stage",
                    stage_snapshot=boot_snapshot,
                )
            assert recheck_error.value.code == "forbidden_scope"
            with pytest.raises(McpError) as recheck_no_snapshot:
                binding_service.recheck_binding_for_use(
                    session,
                    resolved,
                    required_scope="study.stage",
                )
            assert recheck_no_snapshot.value.code == "forbidden_scope"
            assert effective_stage_flag(session, live) is True
            allowed = binding_service.verify_binding_token(
                session,
                token,
                required_scope="study.stage",
                stage_snapshot=live,
            )
            assert allowed.binding_id == binding_id


def test_stage_audit_redaction_exact_typed_keys_and_unknown_args_ignored() -> None:
    from typing import get_type_hints

    from app.domain.payloads import McpAuditDetails

    operation_id = str(uuid.uuid4())
    course_id = str(uuid.uuid4())
    node_id = str(uuid.uuid4())
    question = "STAGE-SENTINEL-QUESTION-0123456789"
    label = "STAGE-SENTINEL-LABEL-0123456789"
    text = "STAGE-SENTINEL-SELECTION-0123456789"
    unknown = "STAGE-SENTINEL-UNKNOWN-0123456789"
    args: dict[str, Any] = {
        "client_operation_id": operation_id,
        "approved_until": "2099-01-01T00:00:00Z",
        "intent": "explain",
        "question": question,
        "course_id": course_id,
        "node_id": node_id,
        "selection": {
            "kind": "text",
            "label": label,
            "language": "python",
            "text": text,
            "redacted": False,
            "locator": {"start": [0, 0], "end": [0, 5], "revision": "snapshot"},
        },
        "query": unknown,
        "title": unknown,
        "body_md": unknown,
        "forged_extra": unknown,
    }
    details = binding_service.redact_tool_args("study_stage_selection", args)
    assert set(details) == {
        "intent",
        "selection_kind",
        "byte_size",
        "has_question",
        "question_length",
        "label_length",
        "locator_present",
        "redacted",
        "client_operation_id_sha256",
        "suggested_course_id",
        "suggested_node_id",
    }
    assert details["intent"] == "explain"
    assert details["selection_kind"] == "text"
    assert details["byte_size"] == len(text.encode("utf-8"))
    assert details["has_question"] is True
    assert details["question_length"] == len(question)
    assert details["label_length"] == len(label)
    assert details["locator_present"] is True
    assert details["redacted"] is False
    assert (
        details["client_operation_id_sha256"] == hashlib.sha256(operation_id.encode()).hexdigest()
    )
    assert details["suggested_course_id"] == course_id
    assert details["suggested_node_id"] == node_id
    serialized = json.dumps(details)
    for value in (question, label, text):
        assert value not in serialized
        assert hashlib.sha256(value.encode()).hexdigest() not in serialized
    assert unknown not in serialized
    assert hashlib.sha256(unknown.encode()).hexdigest() not in serialized
    assert "query" not in details and "title" not in details and "body_md" not in details
    assert "forged_extra" not in details

    for denied_args in (
        {"intent": "explain", "query": unknown, "title": unknown, "body_md": unknown},
        {"selection": {"kind": "text", "text": text}, "query": unknown},
        {"intent": "unknown", "question": question, "sentinel": unknown},
    ):
        denied_details = binding_service.redact_tool_args("study_stage_selection", denied_args)
        denied_serialized = json.dumps(denied_details)
        assert unknown not in denied_serialized
        assert hashlib.sha256(unknown.encode()).hexdigest() not in denied_serialized
        assert question not in denied_serialized
        assert text not in denied_serialized
        assert hashlib.sha256(text.encode()).hexdigest() not in denied_serialized
    typed_keys = set(get_type_hints(McpAuditDetails))
    assert set(details) <= typed_keys


def test_same_connection_success_with_connection_close_response(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    allow_loopback_sockets: None,
) -> None:
    del allow_loopback_sockets
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    capability = new_capability()
    boot_id = new_boot_id()
    identity = process_identity()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    port = int(listener.getsockname()[1])
    listener.listen(1)
    listener.settimeout(3.0)
    expected = {
        "receipt_id": str(uuid.uuid4()),
        "status": "staged",
        "expires_at": "2099-01-01T00:00:00Z",
        "claim_path": "/selections?receipt=00000000-0000-4000-8000-000000000000",
    }
    seen: list[str] = []

    def serve() -> None:
        conn, _addr = listener.accept()
        conn.settimeout(3.0)
        buffer = b""

        def read_request() -> tuple[str, dict[str, str]] | None:
            nonlocal buffer
            while b"\r\n\r\n" not in buffer:
                chunk = conn.recv(4096)
                if not chunk:
                    return None
                buffer += chunk
            head, remainder = buffer.split(b"\r\n\r\n", 1)
            lines = head.decode("latin-1").split("\r\n")
            headers: dict[str, str] = {}
            for line in lines[1:]:
                key, value = line.split(":", 1)
                headers[key.lower()] = value.strip()
            length = int(headers.get("content-length", "0") or "0")
            while len(remainder) < length:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                remainder += chunk
            buffer = remainder[length:]
            return lines[0], headers

        try:
            handshake = read_request()
            assert handshake is not None
            seen.append(handshake[0])
            client_nonce = handshake[1]["x-stage-client-nonce"]
            server_nonce = new_handshake_nonce()
            proof = compute_server_proof(
                capability,
                nonce=client_nonce,
                boot_id=boot_id,
                pid=identity.pid,
                started_at=identity.started_at,
                executable=identity.executable,
            )
            conn.sendall(
                (
                    "HTTP/1.1 401 Unauthorized\r\n"
                    "Content-Length: 0\r\n"
                    "Cache-Control: no-store\r\n"
                    f"X-Stage-Server-Proof: {proof}\r\n"
                    f"X-Stage-Server-Nonce: {server_nonce}\r\n\r\n"
                ).encode()
            )
            authenticated = read_request()
            assert authenticated is not None
            seen.append(authenticated[0])
            assert "authorization" in authenticated[1]
            assert "x-stage-client-proof" in authenticated[1]
            body = json.dumps(expected, ensure_ascii=False).encode("utf-8")
            conn.sendall(
                (
                    "HTTP/1.1 200 OK\r\n"
                    "Content-Type: application/json\r\n"
                    f"Content-Length: {len(body)}\r\n"
                    "Cache-Control: no-store\r\n"
                    "Connection: close\r\n\r\n"
                ).encode()
                + body
            )
        finally:
            conn.close()
            listener.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    write_discovery(
        data_dir,
        host="127.0.0.1",
        port=port,
        boot_id=boot_id,
        capability=capability,
        pid=identity.pid,
        started_at=identity.started_at,
        executable=identity.executable,
    )
    result = forward_stage_selection(
        "STAGE-SENTINEL-BEARER-CLOSE-OK",
        _stage_body()["arguments"],
        data_dir=data_dir,
    )
    thread.join(timeout=3.0)
    assert result == expected
    assert len(seen) == 2


class _StageStoreStub:
    def __init__(self, entries: dict[str, str]) -> None:
        self.entries = entries

    def entry_count(self) -> int:
        return len(self.entries)

    def clear_all(self) -> None:
        self.entries.clear()


def _quiesce_app(app: FastAPI) -> None:
    for name in ("scans", "external_scans", "backups", "jobs"):
        scheduler = getattr(app.state, name, None)
        stop = getattr(scheduler, "stop", None)
        if callable(stop):
            stop()


def _build_stage_flag_on_backup(
    app: FastAPI, tmp_path: Path, *, delete_epoch: bool = True
) -> bytes:
    with app.state.session_factory() as session:
        flag_row = session.get(InstanceSetting, FLAG_KEY)
        assert flag_row is not None
        flag_row.value = "1"
        flag_row.updated_at = datetime(2026, 12, 20, 10, 0)
        if delete_epoch:
            session.execute(delete(McpEpoch))
        session.commit()
    _quiesce_app(app)
    return build_backup(app.state.settings.db_path, app.state.blobs)


def _restore_audits(app: FastAPI) -> list[AuditEvent]:
    with app.state.session_factory() as session:
        return list(
            session.scalars(
                select(AuditEvent)
                .where(AuditEvent.action == "mcp.stage.restore_reset")
                .order_by(AuditEvent.created_at)
            )
        )


def test_restore_flag_on_with_epoch_row_resets_flag_and_audits_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with TestClient(app) as client:
        with app.state.session_factory() as session:
            epoch_row = session.get(McpEpoch, "current")
            assert epoch_row is not None
            before_epoch = epoch_row.epoch
        package = _build_stage_flag_on_backup(app, tmp_path, delete_epoch=False)
        store = _StageStoreStub({"r1": "payload"})
        app.state.stage_selections = store
        restored = client.post(
            "/api/v1/backup/restore",
            files={"file": ("backup.zip", package, "application/zip")},
        )
        assert restored.status_code == 200, restored.text
        assert app.state.mcp_store_ready is True
        assert store.entries == {}
        with app.state.session_factory() as session:
            snapshot = read_live_stage_flag_snapshot(session)
            assert snapshot is not None and snapshot[0] == "0"
            restored_epoch = session.get(McpEpoch, "current")
            assert restored_epoch is not None and restored_epoch.epoch == before_epoch + 1
            assert app.state.mcp_stage_flag_snapshot == snapshot
        audits = _restore_audits(app)
        assert len(audits) == 1
        assert audits[0].details == {
            "reason": "restore",
            "receipts_deleted": "false",
            "payloads_cleared": "false",
        }


def test_restore_flag_on_no_epoch_row_resets_flag_and_audits_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with TestClient(app) as client:
        package = _build_stage_flag_on_backup(app, tmp_path, delete_epoch=True)
        store = _StageStoreStub({"r1": "payload"})
        app.state.stage_selections = store
        restored = client.post(
            "/api/v1/backup/restore",
            files={"file": ("backup.zip", package, "application/zip")},
        )
        assert restored.status_code == 200, restored.text
        assert app.state.mcp_store_ready is True
        assert store.entries == {}
        with app.state.session_factory() as session:
            snapshot = read_live_stage_flag_snapshot(session)
            assert snapshot is not None and snapshot[0] == "0"
            epoch_row = session.get(McpEpoch, "current")
            assert epoch_row is not None and epoch_row.epoch == 1
            assert app.state.mcp_stage_flag_snapshot == snapshot
        audits = _restore_audits(app)
        assert len(audits) == 1
        assert audits[0].details == {
            "reason": "restore",
            "receipts_deleted": "false",
            "payloads_cleared": "false",
        }


def test_restore_post_swap_validation_failure_still_resets_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with TestClient(app) as client:
        package = _build_stage_flag_on_backup(app, tmp_path)
        store = _StageStoreStub({"r1": "payload"})
        app.state.stage_selections = store

        def _fail_seed(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("post-swap validation injected failure")

        monkeypatch.setattr("app.api.backup.get_or_create_default", _fail_seed)
        failed = client.post(
            "/api/v1/backup/restore",
            files={"file": ("backup.zip", package, "application/zip")},
        )
        assert failed.status_code == 503, failed.text
        assert failed.json()["detail"]["code"] == "mcp_restore_unavailable"
        assert app.state.mcp_store_ready is False
        assert not (
            Path(app.state.settings.data_dir) / binding_service.EPOCH_MARKER_FILENAME
        ).exists()
        assert store.entries == {}
        with app.state.session_factory() as session:
            snapshot = read_live_stage_flag_snapshot(session)
            assert snapshot is not None and snapshot[0] == "0"
            assert app.state.mcp_stage_flag_snapshot == snapshot
        audits = _restore_audits(app)
        assert len(audits) == 1
        assert audits[0].details == {
            "reason": "restore",
            "receipts_deleted": "false",
            "payloads_cleared": "false",
        }


def test_restore_recover_failure_still_resets_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with TestClient(app) as client:
        package = _build_stage_flag_on_backup(app, tmp_path)
        store = _StageStoreStub({"r1": "payload"})
        app.state.stage_selections = store

        def _fail_recovery(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("recovery injected failure")

        monkeypatch.setattr("app.services.mcp.bindings.recover_after_restore", _fail_recovery)
        failed = client.post(
            "/api/v1/backup/restore",
            files={"file": ("backup.zip", package, "application/zip")},
        )
        assert failed.status_code == 503, failed.text
        assert failed.json()["detail"]["code"] == "mcp_restore_unavailable"
        assert app.state.mcp_store_ready is False
        assert not (
            Path(app.state.settings.data_dir) / binding_service.EPOCH_MARKER_FILENAME
        ).exists()
        assert store.entries == {}
        with app.state.session_factory() as session:
            snapshot = read_live_stage_flag_snapshot(session)
            assert snapshot is not None and snapshot[0] == "0"
            assert app.state.mcp_stage_flag_snapshot == snapshot
        audits = _restore_audits(app)
        assert len(audits) == 1
        assert audits[0].details == {
            "reason": "restore",
            "receipts_deleted": "false",
            "payloads_cleared": "false",
        }


def test_restore_post_swap_blob_write_failure_resets_flag_and_preserves_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with TestClient(app) as _client:
        _cookie, _csrf, profile_id = mint_session(app, "restore-blob@study.local")
        _token, binding_id = mint_binding_token(
            app,
            profile_id=profile_id,
            scopes=["study.stage"],
            stage_enabled=True,
        )
        with app.state.session_factory() as session:
            binding = session.get(McpBinding, binding_id)
            assert binding is not None
            session.add(
                _make_receipt(
                    profile_id=profile_id,
                    binding_id=binding_id,
                    binding_epoch=binding.epoch,
                )
            )
            app.state.blobs.put(b"restore-blob-write-failure", mime="text/plain", session=session)
            session.commit()
        package = _build_stage_flag_on_backup(app, tmp_path)
        store = _StageStoreStub({"r1": "payload"})
        app.state.stage_selections = store
        blobs_root = app.state.blobs.local_root().resolve()
        original_write_bytes = Path.write_bytes

        def _fail_blob_write(self: Path, data: bytes) -> int:
            if self.resolve().is_relative_to(blobs_root):
                raise RuntimeError("injected blob write failure")
            return original_write_bytes(self, data)

        monkeypatch.setattr(Path, "write_bytes", _fail_blob_write)
        request = StarletteRequest(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/v1/backup/restore",
                "headers": [],
                "query_string": b"",
                "app": app,
                "client": ("127.0.0.1", 50000),
                "scheme": "http",
                "server": ("127.0.0.1", 8123),
            }
        )
        with pytest.raises(HTTPException) as raised:
            backup_api.apply_restore(request, package)
        assert raised.value.status_code == 503
        detail = raised.value.detail
        assert isinstance(detail, dict)
        assert detail["code"] == "mcp_restore_unavailable"
        assert isinstance(raised.value.__cause__, RuntimeError)
        assert "injected blob write failure" in str(raised.value.__cause__)
        assert app.state.mcp_store_ready is False
        assert store.entries == {}
        assert not (
            Path(app.state.settings.data_dir) / binding_service.EPOCH_MARKER_FILENAME
        ).exists()
        with app.state.session_factory() as session:
            snapshot = read_live_stage_flag_snapshot(session)
            assert snapshot is not None and snapshot[0] == "0"
            assert app.state.mcp_stage_flag_snapshot == snapshot
            assert list(session.scalars(select(ContextReceipt))) == []
        audits = _restore_audits(app)
        assert len(audits) == 1
        assert audits[0].details == {
            "reason": "restore",
            "receipts_deleted": "true",
            "payloads_cleared": "false",
        }


def test_restore_post_swap_failure_guards_store_clear_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _FailAfterPreSwapClearStore:
        def __init__(self) -> None:
            self.entries = {"r1": "payload"}
            self.calls = 0

        def clear_all(self) -> None:
            self.calls += 1
            if self.calls > 1:
                raise RuntimeError("injected store clear failure")
            self.entries.clear()

    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with TestClient(app) as client:
        package = _build_stage_flag_on_backup(app, tmp_path)
        store = _FailAfterPreSwapClearStore()
        app.state.stage_selections = store

        def _fail_seed(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("post-swap validation injected failure")

        monkeypatch.setattr("app.api.backup.get_or_create_default", _fail_seed)
        failed = client.post(
            "/api/v1/backup/restore",
            files={"file": ("backup.zip", package, "application/zip")},
        )
        assert failed.status_code == 503, failed.text
        assert failed.json()["detail"]["code"] == "stage_flag_reset_failed"
        assert "post-swap validation injected failure" not in failed.text
        assert "injected store clear failure" not in failed.text
        assert app.state.mcp_store_ready is False
        assert store.entries == {}
        assert store.calls >= 2
        assert app.state.mcp_stage_flag_snapshot is None


def test_pre_swap_restore_validation_leaves_flag_and_store_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with TestClient(app) as client:
        store = _StageStoreStub({"r1": "payload"})
        app.state.stage_selections = store
        before = app.state.mcp_stage_flag_snapshot
        invalid = client.post(
            "/api/v1/backup/restore",
            files={"file": ("backup.zip", b"not-a-backup-archive", "application/zip")},
        )
        assert invalid.status_code == 422, invalid.text
        assert app.state.mcp_stage_flag_snapshot == before
        assert store.entries == {"r1": "payload"}
        with app.state.session_factory() as session:
            snapshot = read_live_stage_flag_snapshot(session)
            assert snapshot is not None and snapshot[0] == "1"
        assert _restore_audits(app) == []


def test_force_restore_bump_row_none_no_artifacts_resets_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    data_dir = Path(app.state.settings.data_dir)
    with _loopback_client(app):
        with app.state.session_factory() as session:
            session.execute(delete(McpEpoch))
            session.commit()
        marker_path = data_dir / binding_service.EPOCH_MARKER_FILENAME
        marker_path.unlink(missing_ok=True)
        snapshots: list[Any] = []

        def callback(session: Any, reason: str) -> bool:
            return force_stage_flag_off(
                session,
                reason=reason,
                audit_mode="savepoint",
            )

        result = ensure_epoch_ready(
            app.state.session_factory,
            data_dir=data_dir,
            initialize_if_missing=True,
            force_restore_bump=True,
            manage_stage_flag=True,
            stage_flag_callback=callback,
            snapshot_setter=snapshots.append,
        )
        assert result.bumped is True and result.epoch == 1
        assert marker_path.is_file()
        with app.state.session_factory() as session:
            snapshot = read_live_stage_flag_snapshot(session)
            assert snapshot is not None and snapshot[0] == "0"
            assert snapshots and snapshots[-1] == snapshot
        audits = _restore_audits(app)
        assert len(audits) == 1
        details = audits[0].details
        assert details is not None
        assert details["reason"] == "restore"
        assert details["receipts_deleted"] == "false"
        assert details["payloads_cleared"] == "false"
