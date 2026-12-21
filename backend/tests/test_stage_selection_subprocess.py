"""Plan 243 H1B T2b real stdio-child forwarding subprocess tests."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import anyio
import pytest
from conftest import AnonymousTestClient, mint_binding_token, mint_session
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from nx_auth.instance import IdentityMode
from sqlalchemy import select
from test_stage_selection import _stage_arguments

from app.core.config import Settings
from app.domain.models import ContextReceipt, McpAudit, StudyEvidence
from app.main import create_app
from app.services.mcp import bindings as binding_service
from app.services.mcp.bindings import ensure_epoch_ready
from app.services.mcp.local_stage_client import forward_stage_selection
from app.services.mcp.local_stage_discovery import (
    StageDiscoveryError,
    new_boot_id,
    new_capability,
    read_discovery,
    write_discovery,
)
from app.services.mcp.stage_flag import FLAG_KEY
from app.services.platform.backup import build_backup


@pytest.fixture
def allow_loopback_sockets(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    saved = {name: socket.socket.__dict__.get(name) for name in ("connect", "connect_ex")}
    original_create = socket.create_connection

    def real_create_connection(
        address: tuple[str, int],
        timeout: float | None = None,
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
                if timeout is not None:
                    sock.settimeout(timeout)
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


def _free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def _start_server(app: Any, data_dir: Path, port: int) -> tuple[Any, threading.Thread]:
    import uvicorn

    app.state.stage_ipc_host = "127.0.0.1"
    app.state.stage_ipc_port = port
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            access_log=False,
        )
    )
    thread = threading.Thread(target=server.run, name="stage-subprocess-uvicorn", daemon=True)
    thread.start()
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
    return server, thread


def _stop_server(server: Any, thread: threading.Thread) -> None:
    server.should_exit = True
    thread.join(timeout=10)
    if thread.is_alive():
        server.force_exit = True
        thread.join(timeout=2)


def _api_client(app: Any, email: str, *, family: bool = True) -> tuple[Any, str, str, str]:
    cookie, csrf, profile = mint_session(app, email, family=family)
    return (
        AnonymousTestClient(
            app,
            headers={
                "Cookie": cookie,
                "X-CSRF-Token": csrf,
                "X-Profile-Id": profile,
            },
        ),
        cookie,
        csrf,
        profile,
    )


def _settings(tmp_path: Path, *, data_dir: Path, config_dir: Path) -> Settings:
    return Settings(
        data_dir=data_dir,
        config_dir=config_dir,
        spa_dist=tmp_path / "no-spa",
        log_level="WARNING",
        app_env="test",
        public_url="http://testserver",
        identity_mode=IdentityMode.DESKTOP,
        mcp_stage_enabled=True,
    )


def test_real_stdio_child_forwards_to_app_claim_restart_restore_revoke_logout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    allow_loopback_sockets: None,
) -> None:
    del allow_loopback_sockets
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SA_SHELL", raising=False)
    monkeypatch.delenv("SA_BROWSER_ENTRYPOINT", raising=False)
    data_dir = tmp_path / "data"
    config_dir = tmp_path / "config"
    app = create_app(_settings(tmp_path, data_dir=data_dir, config_dir=config_dir))
    ensure_epoch_ready(
        app.state.session_factory,
        data_dir=data_dir,
        initialize_if_missing=True,
    )
    port = _free_port()
    client, _cookie, _csrf, profile_id = _api_client(app, "stdio-t2b@study.local")
    token, binding_id = mint_binding_token(
        app,
        profile_id=profile_id,
        scopes=["study.stage"],
        stage_enabled=True,
        client_id="stdio-t2b",
    )
    server, thread = _start_server(app, data_dir, port)
    server2: Any = None
    thread2: threading.Thread | None = None
    try:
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

        async def run_flow() -> None:
            async with (
                stdio_client(params) as (read, write),
                ClientSession(read, write) as client_session,
            ):
                await client_session.initialize()
                tools = await client_session.list_tools()
                assert "study_stage_selection" in {tool.name for tool in tools.tools}
                # Explicit null optional field presence is preserved through the
                # stdio wrapper and rejected as invalid_request (not dropped).
                null_result = await client_session.call_tool(
                    "study_stage_selection",
                    {
                        "client_operation_id": str(uuid.uuid4()),
                        "approved_until": "2099-01-01T00:00:00Z",
                        "intent": "explain",
                        "selection": {
                            "kind": "text",
                            "text": "Null optional selection",
                            "redacted": False,
                        },
                        "question": None,
                    },
                )
                null_content = cast(Any, null_result.content[0]).text if null_result.content else ""
                assert json.loads(null_content) == {"error": "invalid_request"}

                async def stage(text: str) -> dict[str, Any]:
                    args = {
                        "client_operation_id": str(uuid.uuid4()),
                        "approved_until": "2099-01-01T00:00:00Z",
                        "intent": "explain",
                        "selection": {
                            "kind": "text",
                            "label": "Stdio label",
                            "text": text,
                            "redacted": False,
                            "locator": {
                                "start": [0, 0],
                                "end": [0, 5],
                                "revision": "snapshot",
                            },
                        },
                    }
                    result = await client_session.call_tool("study_stage_selection", args)
                    content = cast(Any, result.content[0]).text if result.content else ""
                    return cast(dict[str, Any], json.loads(content))

                staged = await stage("Child selection one")
                assert staged["status"] == "staged", staged
                receipt1 = staged["receipt_id"]

                def _claim_consume_receipt1() -> str:
                    with app.state.session_factory() as db:
                        audits = list(
                            db.scalars(
                                select(McpAudit).where(
                                    McpAudit.tool == "study_stage_selection",
                                    McpAudit.outcome == "ok",
                                )
                            )
                        )
                        assert len(audits) == 1
                        assert audits[0].created_via == "local_ipc"
                        assert "Child selection one" not in json.dumps(audits[0].details)
                    nonce = "s" * 40
                    claimed = client.post(
                        f"/api/v1/staged-selections/{receipt1}/claim",
                        json={"claim_nonce": nonce},
                    )
                    assert claimed.status_code == 200, claimed.text
                    assert claimed.json()["selection"]["text"] == "Child selection one"
                    consumed = client.post(
                        f"/api/v1/staged-selections/{receipt1}/consume",
                        json={"claim_nonce": nonce, "retention": "excerpt"},
                    )
                    assert consumed.status_code == 200, consumed.text
                    with app.state.session_factory() as db:
                        evidence = db.get(StudyEvidence, consumed.json()["result_evidence_id"])
                        assert evidence is not None
                        assert evidence.quote == "Child selection one"
                        assert evidence.locator_schema_version == 3
                        assert evidence.client_binding_id == binding_id
                    return str(consumed.json()["result_evidence_id"])

                await anyio.to_thread.run_sync(_claim_consume_receipt1)
                staged2 = await stage("Child selection logout")
                receipt2 = staged2["receipt_id"]

                def _logout() -> None:
                    logout = client.post("/api/v1/auth/logout")
                    assert logout.status_code == 200, logout.text
                    assert app.state.stage_selections.get(receipt2) is None
                    with app.state.session_factory() as db:
                        row2 = db.get(ContextReceipt, receipt2)
                        assert row2 is not None
                        assert row2.status == "expired"
                        assert row2.expire_reason == "session_ended"

                await anyio.to_thread.run_sync(_logout)
                staged3 = await stage("Child selection restart")
                receipt3 = staged3["receipt_id"]

                def _restart() -> Any:
                    nonlocal server2, thread2
                    _stop_server(server, thread)
                    app2 = create_app(_settings(tmp_path, data_dir=data_dir, config_dir=config_dir))
                    port2 = _free_port()
                    server2, thread2 = _start_server(app2, data_dir, port2)
                    with app2.state.session_factory() as db:
                        row3 = db.get(ContextReceipt, receipt3)
                        assert row3 is not None
                        assert row3.status == "expired"
                        assert row3.expire_reason == "payload_unavailable"
                    return app2

                app2 = await anyio.to_thread.run_sync(_restart)
                staged4 = await stage("Child selection after restart")
                assert staged4["status"] == "staged", staged4
                receipt4 = staged4["receipt_id"]

                def _revoke_and_restore(app2: Any) -> None:
                    with app2.state.session_factory() as db:
                        audits = list(
                            db.scalars(
                                select(McpAudit).where(McpAudit.tool == "study_stage_selection")
                            )
                        )
                        assert all(row.created_via == "local_ipc" for row in audits)
                    client2, _c2, _csrf2, _profile2 = _api_client(app2, "stdio-t2b@study.local")
                    revoked = client2.post(f"/api/v1/me/mcp-clients/{binding_id}/revoke")
                    assert revoked.status_code == 200, revoked.text
                    assert app2.state.stage_selections.get(receipt4) is None
                    with app2.state.session_factory() as db:
                        row4 = db.get(ContextReceipt, receipt4)
                        assert row4 is not None
                        assert row4.status == "revoked"
                        assert row4.expire_reason == "binding_revoked"
                    for name in ("scans", "external_scans", "backups", "jobs"):
                        scheduler = getattr(app2.state, name, None)
                        stop = getattr(scheduler, "stop", None)
                        if callable(stop):
                            stop()
                    package = build_backup(app2.state.settings.db_path, app2.state.blobs)
                    restored = client2.post(
                        "/api/v1/backup/restore",
                        files={"file": ("backup.zip", package, "application/zip")},
                    )
                    assert restored.status_code == 200, restored.text
                    from app.domain.models import InstanceSetting

                    with app2.state.session_factory() as db:
                        flag = db.get(InstanceSetting, FLAG_KEY)
                        assert flag is not None and flag.value == "0"
                        assert list(db.scalars(select(ContextReceipt))) == []
                    assert app2.state.stage_selections.entry_count() == 0

                await anyio.to_thread.run_sync(lambda: _revoke_and_restore(app2))
                after_revoke = await stage("Child selection revoked")
                assert after_revoke == {"error": "unauthorized"}

        anyio.run(run_flow)
    finally:
        if server2 is not None and thread2 is not None:
            _stop_server(server2, thread2)
        else:
            _stop_server(server, thread)


def test_stage_fails_closed_when_app_not_running_or_discovery_stale(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    allow_loopback_sockets: None,
) -> None:
    del allow_loopback_sockets
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    token = "STAGE-SENTINEL-TOKEN-STALE"
    arguments = _stage_arguments()
    # Missing discovery.
    assert forward_stage_selection(token, arguments, data_dir=data_dir) == {
        "error": "stage_unavailable"
    }
    # Stale port / app not running.
    stale_port = _free_port()
    write_discovery(
        data_dir,
        host="127.0.0.1",
        port=stale_port,
        boot_id=new_boot_id(),
        capability=new_capability(),
    )
    assert forward_stage_selection(token, arguments, data_dir=data_dir) == {
        "error": "stage_unavailable"
    }
    # Unrelated listener cannot produce the HMAC proof and never sees the token.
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
        try:
            conn.settimeout(2.0)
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

    worker = threading.Thread(target=serve, daemon=True)
    worker.start()
    write_discovery(
        data_dir,
        host="127.0.0.1",
        port=port,
        boot_id=new_boot_id(),
        capability=new_capability(),
    )
    result = forward_stage_selection(token, arguments, data_dir=data_dir)
    worker.join(timeout=3)
    assert result == {"error": "stage_unavailable"}
    assert seen
    assert token.encode() not in seen[0]
    assert b"authorization" not in seen[0].lower()
    # Corrupt/stale discovery JSON fails closed too.
    from app.services.mcp.local_stage_discovery import discovery_path

    discovery_path(data_dir).write_text("{not-json", encoding="utf-8")
    assert forward_stage_selection(token, arguments, data_dir=data_dir) == {
        "error": "stage_unavailable"
    }


def test_child_run_mcp_stdio_epoch_unavailable_before_serving_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SA_SHELL", raising=False)
    monkeypatch.delenv("SA_BROWSER_ENTRYPOINT", raising=False)
    data_dir = tmp_path / "data"
    config_dir = tmp_path / "config"
    app = create_app(_settings(tmp_path, data_dir=data_dir, config_dir=config_dir))
    with TestClient(app):
        pass
    marker = data_dir / binding_service.EPOCH_MARKER_FILENAME
    marker.unlink(missing_ok=True)
    env = dict(os.environ)
    env["SA_DATA_DIR"] = str(data_dir)
    env["SA_CONFIG_DIR"] = str(config_dir)
    env["HOME"] = str(tmp_path / "home")
    env["SA_MCP_BINDING_TOKEN"] = "some-token"
    completed = subprocess.run(
        [sys.executable, "-m", "studyassistant", "mcp"],
        cwd=str(Path(__file__).resolve().parent.parent),
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert completed.returncode != 0
    assert "epoch_unavailable" in completed.stderr.decode("utf-8", errors="replace")
    assert not marker.exists()
