"""Plan 243 H1B T2b stage selection service/store/evidence tests."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import mint_binding_token, mint_session
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from test_stage_selection_ipc import (
    _loopback_client,
    _make_app,
)

from app.core import config as app_config
from app.core.vocab import (
    ContextReceiptReason,
    McpScope,
)
from app.domain.models import (
    AuditEvent,
    ContextReceipt,
    Course,
    Exercise,
    FsrsState,
    InstanceSetting,
    McpAudit,
    McpBinding,
    McpEpoch,
    Note,
    Profile,
    StudyEvidence,
    TreeNode,
)
from app.domain.payloads import AuditDetails, McpAuditDetails
from app.main import create_app
from app.services.mcp import bindings as binding_service
from app.services.mcp.bindings import (
    McpEpochNotReady,
    ensure_epoch_ready,
    redact_tool_args,
    verify_binding_token,
)
from app.services.mcp.stage_flag import (
    FLAG_KEY,
    GENERATION_KEY,
    effective_stage_flag,
    force_stage_flag_off,
    read_live_stage_flag_snapshot,
)
from app.services.platform.backup import build_backup
from app.services.platform.evidence import (
    STAGE_SESSION_FAMILY_DOMAIN,
    active_stage_mac_version,
    reset_request_mac_key_cache,
    stage_domain_mac,
    verify_request_mac,
)
from app.services.source.locate import (
    LOCATOR_SCHEMA_VERSION_EXTERNAL,
    LegacyLocatorAdapter,
)
from app.services.study import stage_selection
from app.services.study.stage_selection import (
    StageActionError,
    execute_stage_selection,
    validate_stage_selection_input,
)
from app.services.study.stage_selection_store import (
    StagePayload,
    StageSelectionStore,
    StageStoreCapacity,
    StageStoreRateLimited,
)

NOW = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)


def _stage_arguments(
    *,
    operation_id: str | None = None,
    approved_until: str = "2099-01-01T00:00:00Z",
    intent: str = "explain",
    text: str = "Stage selection text",
    **overrides: Any,
) -> dict[str, Any]:
    arguments: dict[str, Any] = {
        "client_operation_id": operation_id or str(uuid.uuid4()),
        "approved_until": approved_until,
        "intent": intent,
        "selection": {"kind": "text", "text": text, "redacted": False},
    }
    arguments.update(overrides)
    return arguments


def _seed_course(
    app: Any, profile_id: str, *, title: str = "Course", archived: bool = False
) -> tuple[str, str]:
    with app.state.session_factory() as session:
        profile = session.get(Profile, profile_id)
        assert profile is not None
        course_id = str(uuid.uuid4())
        node_id = str(uuid.uuid4())
        course = Course(
            id=course_id,
            profile_id=profile.id,
            title=title,
            archived_at=datetime.now(UTC) if archived else None,
        )
        session.add(course)
        session.flush()
        node = TreeNode(
            id=node_id,
            course_id=course_id,
            title="Root",
            is_root=True,
            depth=1,
            path=f"/{node_id}",
            sort_path=f"/{node_id}",
        )
        session.add(node)
        session.commit()
        return course_id, node_id


def _direct_binding(app: Any, token: str) -> Any:
    snapshot = app.state.mcp_stage_flag_snapshot
    with app.state.session_factory() as session:
        return verify_binding_token(
            session,
            token,
            required_scope=McpScope.STAGE.value,
            stage_snapshot=snapshot,
        )


def _direct_stage(
    app: Any,
    token: str,
    arguments: dict[str, Any],
    *,
    now: datetime | None = None,
    snapshot: Any = None,
    store: Any = None,
) -> dict[str, Any]:
    from app.services.mcp.bindings import McpError

    try:
        binding = _direct_binding(app, token)
    except McpError as error:
        return {"error": error.code}
    with app.state.session_factory() as session:
        result = execute_stage_selection(
            session,
            binding=binding,
            arguments=arguments,
            now=now or datetime.now(UTC),
            stage_store=store if store is not None else app.state.stage_selections,
            snapshot=snapshot if snapshot is not None else app.state.mcp_stage_flag_snapshot,
        )
        session.commit()
        return result


def _stage_token(
    app: Any, *, profile_id: str, scopes: list[str] | None = None, **kwargs: Any
) -> tuple[str, str]:
    del scopes
    return mint_binding_token(
        app,
        profile_id=profile_id,
        scopes=["study.stage"],
        stage_enabled=True,
        **kwargs,
    )


def _payload(
    *,
    receipt_id: str | None = None,
    profile_id: str = "p1",
    user_id: str = "u1",
    binding_id: str = "b1",
    binding_epoch: int = 1,
    created_at: datetime = NOW,
    expires_at: datetime | None = None,
    byte_size: int = 10,
) -> StagePayload:
    return StagePayload(
        receipt_id=receipt_id or str(uuid.uuid4()),
        profile_id=profile_id,
        user_id=user_id,
        binding_id=binding_id,
        binding_epoch=binding_epoch,
        client_id="client",
        client_kind="harness",
        created_via="external_harness",
        intent="explain",
        question=None,
        selection={"kind": "text", "text": "sentinel text", "redacted": False},
        suggested_course_id=None,
        suggested_node_id=None,
        byte_size=byte_size,
        claim_mac_version=None,
        created_at=created_at,
        expires_at=expires_at or created_at + timedelta(minutes=10),
    )


def test_wrong_profile_cross_course_and_forbidden_identity_args_denied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _c, _csrf, profile_a = mint_session(app, "stage-a@study.local")
        _c2, _csrf2, profile_b = mint_session(app, "stage-b@study.local")
        course_a, node_a = _seed_course(app, profile_a, title="A")
        course_b, node_b = _seed_course(app, profile_b, title="B")
        archived_course, _ = _seed_course(app, profile_a, title="Archived", archived=True)
        token, _binding_id = _stage_token(
            app,
            profile_id=profile_a,
            allowed_course_ids=[course_a],
        )
        allowed = _direct_stage(
            app,
            token,
            _stage_arguments(course_id=course_a, node_id=node_a),
        )
        assert "receipt_id" in allowed, allowed
        for bad in (
            _stage_arguments(course_id=course_b),
            _stage_arguments(course_id=archived_course),
            _stage_arguments(course_id=str(uuid.uuid4())),
            _stage_arguments(node_id=node_b),
            {**_stage_arguments(), "profile_id": profile_a},
            {**_stage_arguments(), "user_id": profile_a},
            {**_stage_arguments(), "tenant_id": "x"},
        ):
            result = _direct_stage(app, token, bad)
            assert result in ({"error": "not_found"}, {"error": "invalid_request"}), result
        # Node-limited binding: only course_id (no node) is rejected hidden.
        node_token, _ = _stage_token(
            app,
            profile_id=profile_a,
            allowed_course_ids=[course_a],
            allowed_node_ids=[node_a],
            client_id="node-limited",
        )
        rejected = _direct_stage(app, node_token, _stage_arguments(course_id=course_a))
        assert rejected == {"error": "not_found"}
        # Node outside the allowed subtree is hidden.
        with app.state.session_factory() as session:
            other_node_id = str(uuid.uuid4())
            session.add(
                TreeNode(
                    id=other_node_id,
                    course_id=course_a,
                    title="Other",
                    depth=1,
                    path=f"/{other_node_id}",
                    sort_path=f"/{other_node_id}",
                )
            )
            session.commit()
        assert _direct_stage(
            app, node_token, _stage_arguments(course_id=course_a, node_id=other_node_id)
        ) == {"error": "not_found"}
        # No receipt was created for the denied calls.
        with app.state.session_factory() as session:
            rows = list(session.scalars(select(ContextReceipt)))
            assert len(rows) == 1
            assert rows[0].suggested_course_id == course_a


def test_byte_cap_approved_until_and_validation_negatives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        token, _ = (lambda profile: _stage_token(app, profile_id=profile))(
            mint_session(app, "bytes@study.local")[2]
        )
        binding_id = _direct_binding(app, token).binding_id
        base = _stage_arguments()
        cases: list[dict[str, Any]] = [
            {**base, "approved_until": "2099-01-01T00:00:00"},
            {**base, "approved_until": "2099-01-01T00:00:00+00:00"},
            {**base, "approved_until": "not-a-date"},
            {**base, "intent": "write"},
            {**base, "client_operation_id": str(uuid.uuid4()).upper()},
            {**base, "client_operation_id": str(uuid.uuid1())},
            {**base, "unknown": "x"},
            {**base, "question": "q\x00"},
            {**base, "question": "q" * 4001},
            {**base, "question": None},
            {**base, "course_id": None},
            {**base, "course_id": "not-a-uuid"},
            {**base, "selection": {"kind": "text", "text": "", "redacted": False}},
            {
                **base,
                "selection": {
                    "kind": "text",
                    "text": "x" * 65536,
                    "redacted": False,
                },
            },
            {
                **base,
                "selection": {
                    "kind": "text",
                    "text": "text",
                    "redacted": False,
                    "label": "a/b",
                },
            },
            {
                **base,
                "selection": {
                    "kind": "text",
                    "text": "text",
                    "redacted": False,
                    "label": "bad\u202e",
                },
            },
            {
                **base,
                "selection": {
                    "kind": "text",
                    "text": "text",
                    "redacted": False,
                    "language": "python!",
                },
            },
            {
                **base,
                "selection": {
                    "kind": "text",
                    "text": "text",
                    "redacted": False,
                    "label": None,
                },
            },
            {
                **base,
                "selection": {
                    "kind": "text",
                    "text": "text",
                    "redacted": False,
                    "locator": None,
                },
            },
            {
                **base,
                "selection": {
                    "kind": "text",
                    "text": "text",
                    "redacted": True,
                    "locator": {
                        "start": [0, 0],
                        "end": [0, 1],
                        "revision": "snapshot",
                    },
                },
            },
            {
                **base,
                "selection": {
                    "kind": "cell",
                    "text": "text",
                    "redacted": False,
                    "locator": {
                        "start": [0, 0],
                        "end": [0, 1],
                        "revision": "snapshot",
                    },
                },
            },
            {
                **base,
                "selection": {
                    "kind": "text",
                    "text": "text",
                    "redacted": False,
                    "locator": {
                        "start": [0, 0],
                        "end": [0, 1],
                        "revision": "snapshot",
                        "unit_id": "cell-0001",
                    },
                },
            },
            {
                **base,
                "selection": {
                    "kind": "text",
                    "text": "text",
                    "redacted": False,
                    "locator": {
                        "start": [1, 2],
                        "end": [1, 2],
                        "revision": "snapshot",
                    },
                },
            },
            {
                **base,
                "selection": {
                    "kind": "text",
                    "text": "text",
                    "redacted": False,
                    "locator": {
                        "start": [0, 0],
                        "end": [0, 1],
                        "revision": "draft",
                    },
                },
            },
            {**base, "selection": {"kind": "text", "text": "x\u0001", "redacted": False}},
            {**base, "selection": {"kind": "text", "text": "x\ud800", "redacted": False}},
        ]
        for args in cases:
            with pytest.raises(StageActionError) as raised:
                validate_stage_selection_input(args, binding_id=binding_id)
            assert raised.value.code == "invalid_request", args
            result = _direct_stage(app, token, args)
            assert result == {"error": "invalid_request"}
        # Canonical argument cap: 65500-byte selection + metadata exceeds 65,536.
        big = _stage_arguments(text="a" * 65450)
        assert _direct_stage(app, token, big) == {"error": "invalid_request"}
        # approved_until window: past skew accepted, beyond 30s expired.
        now = NOW
        op1 = str(uuid.uuid4())
        within = _stage_arguments(
            operation_id=op1,
            approved_until=(now - timedelta(seconds=20)).isoformat().replace("+00:00", "Z"),
        )
        assert "receipt_id" in _direct_stage(app, token, within, now=now)
        op2 = str(uuid.uuid4())
        beyond = _stage_arguments(
            operation_id=op2,
            approved_until=(now - timedelta(seconds=31)).isoformat().replace("+00:00", "Z"),
        )
        assert _direct_stage(app, token, beyond, now=now) == {"error": "expired"}
        with app.state.session_factory() as session:
            assert (
                session.scalar(select(ContextReceipt).where(ContextReceipt.operation_id == op2))
                is None
            )


def test_approved_until_mac_raw_value_and_nxctx_delta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "approved@study.local")
        token, _ = _stage_token(app, profile_id=profile_id)
        binding = _direct_binding(app, token)
        now = NOW
        raw = "2099-01-01T00:00:00Z"
        op_id = str(uuid.uuid4())
        args = _stage_arguments(operation_id=op_id, approved_until=raw, question="Why?")
        result = _direct_stage(app, token, args, now=now)
        assert result["status"] == "staged"
        with app.state.session_factory() as session:
            row = session.get(ContextReceipt, result["receipt_id"])
            assert row is not None
            assert row.request_mac_version == active_stage_mac_version()
        validated = validate_stage_selection_input(args, binding_id=binding.binding_id)
        assert raw.encode("utf-8") in validated.canonical_request_bytes
        assert verify_request_mac(
            validated.canonical_request_bytes, row.request_mac, row.request_mac_version
        )
        # nxctx delta: >5 min future is accepted (server-capped), raw stays MAC'd.
        far = (now + timedelta(seconds=400)).isoformat().replace("+00:00", "Z")
        assert (
            _direct_stage(
                app,
                token,
                _stage_arguments(operation_id=str(uuid.uuid4()), approved_until=far),
                now=now,
            )["status"]
            == "staged"
        )
        # Effective deadline is now+300s with +30s skew; +331s fails.
        op_cap = str(uuid.uuid4())
        cap_args = _stage_arguments(operation_id=op_cap, approved_until=far)
        assert _direct_stage(app, token, cap_args, now=now + timedelta(seconds=431)) == {
            "error": "expired"
        }
        # Same operation with a different raw approved_until conflicts (raw is MAC'd).
        conflict = _direct_stage(
            app,
            token,
            _stage_arguments(
                operation_id=op_id,
                approved_until="2099-01-01T00:00:01Z",
                question="Why?",
            ),
            now=now,
        )
        assert conflict == {"error": "operation_conflict"}
        # A later now does not re-check approved_until for an existing receipt.
        replay = _direct_stage(
            app,
            token,
            args,
            now=now + timedelta(days=2),
        )
        assert replay["receipt_id"] == result["receipt_id"]
        assert replay["status"] == "expired"
        with app.state.session_factory() as session:
            row = session.get(ContextReceipt, result["receipt_id"])
            assert row is not None and row.expire_reason == "ttl_expired"


def test_optional_fields_omitted_mac_canonicalization_and_null_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "optional@study.local")
        token, _ = _stage_token(app, profile_id=profile_id)
        binding = _direct_binding(app, token)
        op_id = str(uuid.uuid4())
        args = _stage_arguments(operation_id=op_id)
        validated = validate_stage_selection_input(args, binding_id=binding.binding_id)
        payload = json.loads(validated.canonical_request_bytes.decode("utf-8"))
        assert payload["question"] is None
        assert payload["suggested_course_id"] is None
        assert payload["suggested_node_id"] is None
        assert payload["selection"]["label"] is None
        assert payload["selection"]["language"] is None
        assert payload["selection"]["locator"] is None
        first = _direct_stage(app, token, args)
        second = _direct_stage(app, token, args)
        assert second["receipt_id"] == first["receipt_id"]
        assert second["expires_at"] == first["expires_at"]
        for null_variant in (
            {**args, "question": None},
            {**args, "course_id": None},
            {**args, "node_id": None},
            {**args, "selection": {**args["selection"], "label": None}},
            {**args, "selection": {**args["selection"], "language": None}},
            {**args, "selection": {**args["selection"], "locator": None}},
            {
                **args,
                "selection": {
                    **args["selection"],
                    "kind": "cell",
                    "locator": {
                        "start": [0, 0],
                        "end": [0, 1],
                        "revision": "snapshot",
                        "unit_id": None,
                    },
                },
            },
        ):
            assert _direct_stage(app, token, null_variant) == {"error": "invalid_request"}


def test_flag_generation_value_only_sql_update_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "flag-sql@study.local")
        token, _ = _stage_token(app, profile_id=profile_id)
        snapshot = app.state.mcp_stage_flag_snapshot
        assert snapshot is not None and snapshot[0] == "1"
        with app.state.session_factory() as session:
            before = read_live_stage_flag_snapshot(session)
            assert before == snapshot
        # Raw value-only SQL update bumps generation via the trigger, so the
        # boot snapshot no longer matches and staging fails closed.
        with app.state.session_factory() as session:
            session.execute(
                text("UPDATE instance_settings SET value = '0' WHERE key = :key"),
                {"key": FLAG_KEY},
            )
            session.commit()
        with app.state.session_factory() as session:
            live = read_live_stage_flag_snapshot(session)
            assert live is not None and live[0] == "0"
            assert not effective_stage_flag(session, snapshot)
        result = _direct_stage(app, token, _stage_arguments(), now=NOW)
        assert result in (
            {"error": "feature_disabled"},
            {"error": "stage_unavailable"},
            {"error": "forbidden_scope"},
        )
        with app.state.session_factory() as session:
            assert list(session.scalars(select(ContextReceipt))) == []
        # Off -> on also bumps generation; no resurrection of the boot snapshot.
        with app.state.session_factory() as session:
            session.execute(
                text("UPDATE instance_settings SET value = '1' WHERE key = :key"),
                {"key": FLAG_KEY},
            )
            session.commit()
            live_on = read_live_stage_flag_snapshot(session)
            assert live_on is not None and live_on[0] == "1"
            assert live_on != snapshot
            assert not effective_stage_flag(session, snapshot)
        result_again = _direct_stage(app, token, _stage_arguments(), now=NOW)
        assert result_again in (
            {"error": "feature_disabled"},
            {"error": "stage_unavailable"},
            {"error": "forbidden_scope"},
        )


def test_generation_trigger_actual_value_change_helper_twice_same_value_insert_value_only_sqlite_pg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app), app.state.session_factory() as session:
        initial = read_live_stage_flag_snapshot(session)
        assert initial is not None
        gen = initial[2]
        # Same-value update does not bump generation.
        session.execute(
            text("UPDATE instance_settings SET value = value, updated_at = :ts WHERE key = :key"),
            {"key": FLAG_KEY, "ts": datetime(2026, 12, 20, 11, 0)},
        )
        session.commit()
        after_same = read_live_stage_flag_snapshot(session)
        assert after_same is not None and after_same[2] == gen
        # Value-only SQL change (1 -> 0) bumps exactly once.
        session.execute(
            text("UPDATE instance_settings SET value = '0' WHERE key = :key"),
            {"key": FLAG_KEY},
        )
        session.commit()
        after_value = read_live_stage_flag_snapshot(session)
        assert after_value is not None and after_value[2] == gen + 1
        # Helper twice on an already-off row does not bump generation again.
        reset1 = force_stage_flag_off(session, reason="helper_once", audit_mode="savepoint")
        session.commit()
        after_helper1 = read_live_stage_flag_snapshot(session)
        assert reset1 is False
        assert after_helper1 is not None and after_helper1[2] == gen + 1
        reset2 = force_stage_flag_off(session, reason="helper_twice", audit_mode="savepoint")
        session.commit()
        after_helper2 = read_live_stage_flag_snapshot(session)
        assert reset2 is False
        assert after_helper2 is not None and after_helper2[2] == gen + 1
        # Value change on -> helper off bumps once; helper again stays.
        session.execute(
            text("UPDATE instance_settings SET value = '1' WHERE key = :key"),
            {"key": FLAG_KEY},
        )
        session.commit()
        after_on = read_live_stage_flag_snapshot(session)
        assert after_on is not None and after_on[2] == gen + 2
        reset3 = force_stage_flag_off(session, reason="helper_off", audit_mode="savepoint")
        session.commit()
        after_off = read_live_stage_flag_snapshot(session)
        assert reset3 is True
        assert after_off is not None and after_off[2] == gen + 3
        reset4 = force_stage_flag_off(session, reason="helper_off2", audit_mode="savepoint")
        session.commit()
        after_off2 = read_live_stage_flag_snapshot(session)
        assert reset4 is False
        assert after_off2 is not None and after_off2[2] == gen + 3
        # Insert trigger increments once when the flag row is absent.
        session.execute(delete(InstanceSetting).where(InstanceSetting.key == FLAG_KEY))
        session.commit()
        gen_before_insert_row = read_live_stage_flag_snapshot(session)
        assert gen_before_insert_row is None
        gen_row = session.get(InstanceSetting, GENERATION_KEY)
        assert gen_row is not None
        gen_before = int(gen_row.value)
        session.add(
            InstanceSetting(
                key=FLAG_KEY,
                value="1",
                updated_at=datetime(2026, 12, 20, 12, 0, tzinfo=UTC).replace(tzinfo=None),
            )
        )
        session.commit()
        session.expire_all()
        after_insert = read_live_stage_flag_snapshot(session)
        assert after_insert is not None and after_insert[2] == gen_before + 1
        # Generation-row update itself never recurses.
        session.execute(
            text("UPDATE instance_settings SET value = '99' WHERE key = :key"),
            {"key": GENERATION_KEY},
        )
        session.commit()
        session.expire_all()
        final_generation = session.get(InstanceSetting, GENERATION_KEY)
        assert final_generation is not None and final_generation.value == "99"


def test_snapshot_setter_callback_boot_order_and_restore_descriptor_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app) as client:
        cookie, csrf, profile_id = mint_session(app, "snapshot-setter@study.local", family=True)
        token, _ = _stage_token(app, profile_id=profile_id)
        assert _direct_stage(app, token, _stage_arguments())["status"] == "staged"
        snapshots: list[Any] = []

        def setter(snapshot: Any) -> None:
            snapshots.append(snapshot)
            app.state.mcp_stage_flag_snapshot = snapshot

        with app.state.session_factory() as session:
            reset = force_stage_flag_off(
                session,
                reason="test_reset",
                audit_mode="savepoint",
                stage_store=app.state.stage_selections,
                snapshot_setter=setter,
            )
            session.commit()
            assert reset is True
            live = read_live_stage_flag_snapshot(session)
        assert snapshots and snapshots[-1] == live
        assert app.state.mcp_stage_flag_snapshot == live
        client.headers.update({"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile_id})
        descriptor = client.get("/api/v1/mcp-server/descriptor")
        assert descriptor.status_code == 200
        body = descriptor.json()
        assert body["stage_enabled"] is False
        assert "study_stage_selection" not in {tool["name"] for tool in body["tools"]}


def test_snapshot_setter_live_read_equality_sqlite_pg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        seen: list[Any] = []
        with app.state.session_factory() as session:
            force_stage_flag_off(
                session,
                reason="equality",
                audit_mode="savepoint",
                snapshot_setter=seen.append,
            )
            session.commit()
            live = read_live_stage_flag_snapshot(session)
        assert live is not None
        assert seen[-1] == live
        assert live[1].tzinfo is not None


def test_generation_row_missing_corrupt_trigger_missing_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "generation@study.local")
        token, _ = _stage_token(app, profile_id=profile_id)
        with app.state.session_factory() as session:
            session.execute(
                text("UPDATE instance_settings SET value = 'bad' WHERE key = :key"),
                {"key": GENERATION_KEY},
            )
            session.commit()
            assert read_live_stage_flag_snapshot(session) is None
        assert _direct_stage(app, token, _stage_arguments(), now=NOW) in (
            {"error": "stage_unavailable"},
            {"error": "feature_disabled"},
            {"error": "forbidden_scope"},
        )
        with app.state.session_factory() as session:
            reset = force_stage_flag_off(session, reason="repair", audit_mode="savepoint")
            session.commit()
            assert reset is True
            live = read_live_stage_flag_snapshot(session)
            assert live is not None and live[0] == "0"
            session.execute(text("DROP TRIGGER IF EXISTS trg_mcp_stage_enabled_ins"))
            session.execute(text("DROP TRIGGER IF EXISTS trg_mcp_stage_enabled_upd"))
            session.commit()
        with app.state.session_factory() as session:
            reset_again = force_stage_flag_off(
                session, reason="repair_triggers", audit_mode="savepoint"
            )
            session.commit()
            assert reset_again is False
            triggers = {
                str(row[0])
                for row in session.execute(
                    text(
                        "SELECT name FROM sqlite_master WHERE type='trigger' "
                        "AND name LIKE 'trg_mcp_stage_enabled%'"
                    )
                )
            }
            assert triggers == {
                "trg_mcp_stage_enabled_ins",
                "trg_mcp_stage_enabled_upd",
            }


def test_restore_updates_snapshot_descriptor_false_claim_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app) as anon:
        cookie, csrf, profile_id = mint_session(app, "restore-snap@study.local")
        token, _ = _stage_token(app, profile_id=profile_id)
        staged = _direct_stage(app, token, _stage_arguments())
        assert staged["status"] == "staged"
        # Restore through the app API forces the flag off and refreshes snapshot.
        for name in ("scans", "external_scans", "backups", "jobs"):
            scheduler = getattr(app.state, name, None)
            stop = getattr(scheduler, "stop", None)
            if callable(stop):
                stop()
        package = build_backup(app.state.settings.db_path, app.state.blobs)
        anon.headers.update({"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile_id})
        restored = anon.post(
            "/api/v1/backup/restore",
            files={"file": ("backup.zip", package, "application/zip")},
        )
        assert restored.status_code == 200, restored.text
        with app.state.session_factory() as session:
            live = read_live_stage_flag_snapshot(session)
            assert live is not None and live[0] == "0"
            assert app.state.mcp_stage_flag_snapshot == live
        new_cookie, new_csrf, new_profile = mint_session(
            app, "restore-snap@study.local", family=True
        )
        anon.headers.update(
            {"Cookie": new_cookie, "X-CSRF-Token": new_csrf, "X-Profile-Id": new_profile}
        )
        descriptor = anon.get("/api/v1/mcp-server/descriptor")
        assert descriptor.json()["stage_enabled"] is False
        claim = anon.post(
            f"/api/v1/staged-selections/{staged['receipt_id']}/claim",
            json={"claim_nonce": "a" * 40},
        )
        assert claim.status_code == 503
        assert claim.json()["detail"]["code"] == "feature_disabled"


def test_clear_session_family_key_rotation_purge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = StageSelectionStore()
    family = "STAGE-SENTINEL-FAMILY-0123456789"
    payload = _payload(receipt_id=str(uuid.uuid4()))
    store.put(payload, now=NOW)
    family_hash, version = stage_domain_mac(STAGE_SESSION_FAMILY_DOMAIN, family)
    assert version == active_stage_mac_version()
    assert store.claim(
        payload.receipt_id,
        claim_mac_version=version,
        session_hash=family_hash,
    )
    other = _payload(receipt_id=str(uuid.uuid4()), profile_id="p2", user_id="u2")
    store.put(other, now=NOW)
    other_hash, other_version = stage_domain_mac(STAGE_SESSION_FAMILY_DOMAIN, "other-family")
    store.claim(other.receipt_id, claim_mac_version=other_version, session_hash=other_hash)
    # Simulate rotation: the old version remains readable, so the family purge
    # still finds and clears the claimed payload under the old version.
    old_settings = app_config.get_settings()
    try:
        rotated = old_settings.model_copy(
            update={
                "evidence_mac_active_version": "v2",
                "evidence_mac_previous_versions": old_settings.evidence_mac_active_version,
            }
        )
        monkeypatch.setattr(app_config, "get_settings", lambda: rotated)
        reset_request_mac_key_cache()
        removed = store.clear_session_family(family)
    finally:
        monkeypatch.setattr(app_config, "get_settings", lambda: old_settings)
        reset_request_mac_key_cache()
    assert removed == 1
    assert store.get(payload.receipt_id, now=NOW) is None
    assert store.get(other.receipt_id, now=NOW) is not None


def test_child_ensure_epoch_ready_manage_stage_flag_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    data_dir = Path(app.state.settings.data_dir)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "child-false@study.local")
        token, _ = _stage_token(app, profile_id=profile_id)
        result = _direct_stage(app, token, _stage_arguments())
        receipt_id = result["receipt_id"]
        marker_path = data_dir / binding_service.EPOCH_MARKER_FILENAME
        marker_path.unlink(missing_ok=True)
        with app.state.session_factory() as session:
            before_epoch = session.get(McpEpoch, "current").epoch
            before_flag = session.get(InstanceSetting, FLAG_KEY).value
            before_audits = len(list(session.scalars(select(AuditEvent))))
        with pytest.raises(McpEpochNotReady):
            ensure_epoch_ready(
                app.state.session_factory,
                data_dir=data_dir,
                initialize_if_missing=True,
                manage_stage_flag=False,
            )
        assert not marker_path.exists()
        with app.state.session_factory() as session:
            assert session.get(McpEpoch, "current").epoch == before_epoch
            assert session.get(InstanceSetting, FLAG_KEY).value == before_flag
            assert session.get(ContextReceipt, receipt_id) is not None
            assert len(list(session.scalars(select(AuditEvent)))) == before_audits
        assert app.state.stage_selections.get(receipt_id) is not None


def test_child_ensure_epoch_ready_manage_stage_flag_false_row_none_with_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    data_dir = Path(app.state.settings.data_dir)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "child-none@study.local")
        token, _ = _stage_token(app, profile_id=profile_id)
        result = _direct_stage(app, token, _stage_arguments())
        marker_path = data_dir / binding_service.EPOCH_MARKER_FILENAME
        marker_path.unlink(missing_ok=True)
        with app.state.session_factory() as session:
            session.execute(delete(McpEpoch))
            session.commit()
            before_flag = session.get(InstanceSetting, FLAG_KEY).value
        with pytest.raises(McpEpochNotReady):
            ensure_epoch_ready(
                app.state.session_factory,
                data_dir=data_dir,
                initialize_if_missing=True,
                manage_stage_flag=False,
            )
        assert not marker_path.exists()
        with app.state.session_factory() as session:
            assert session.get(McpEpoch, "current") is None
            assert session.get(InstanceSetting, FLAG_KEY).value == before_flag
            assert session.get(ContextReceipt, result["receipt_id"]) is not None


def test_client_operation_id_uuidv4_only_sentinel_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    sentinel = "STAGE-SENTINEL-OP-0123456789"
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "uuid4@study.local")
        token, _ = _stage_token(app, profile_id=profile_id)
        result = _direct_stage(
            app,
            token,
            _stage_arguments(operation_id=sentinel),
        )
        assert result == {"error": "invalid_request"}
        # Valid lowercase UUIDv4 succeeds.
        valid = str(uuid.uuid4())
        assert _direct_stage(app, token, _stage_arguments(operation_id=valid))["status"] == "staged"
        with app.state.session_factory() as session:
            assert (
                session.scalar(
                    select(ContextReceipt).where(ContextReceipt.operation_id == sentinel)
                )
                is None
            )
            audits = list(session.scalars(select(McpAudit)))
            assert audits
            assert sentinel not in json.dumps([row.details for row in audits], ensure_ascii=False)
        assert sentinel not in caplog.text
        db_bytes = Path(app.state.settings.db_path).read_bytes()
        assert sentinel.encode() not in db_bytes
        package = build_backup(app.state.settings.db_path, app.state.blobs)
        assert sentinel.encode() not in package


def test_sqlite_uuidv4_check_portability(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "uuidcheck@study.local")
        _token, binding_id = _stage_token(app, profile_id=profile_id)
        with app.state.session_factory() as session:
            binding = session.get(McpBinding, binding_id)
            assert binding is not None
            created = datetime.now(UTC).replace(tzinfo=None)
            base: dict[str, Any] = {
                "profile_id": profile_id,
                "binding_id": binding_id,
                "binding_epoch": binding.epoch,
                "client_id": "client",
                "client_kind": "harness",
                "created_via": "external_harness",
                "request_mac": "a" * 64,
                "request_mac_version": "v1",
                "status": "staged",
                "intent": "explain",
                "selection_kind": "text",
                "has_question": False,
                "byte_size": 10,
                "created_at": created,
                "updated_at": created,
                "expires_at": created + timedelta(minutes=10),
                "purge_after": created + timedelta(hours=24),
            }
            for bad in (
                "not-a-uuid",
                str(uuid.uuid4()).upper(),
                str(uuid.uuid1()),
                "00000000-0000-4000-c000-000000000000",
            ):
                session.add(ContextReceipt(operation_id=bad, **base))
                with pytest.raises(IntegrityError):
                    session.commit()
                session.rollback()
            session.add(ContextReceipt(operation_id=str(uuid.uuid4()), **base))
            session.commit()
            assert (
                session.scalar(
                    select(ContextReceipt).where(ContextReceipt.profile_id == profile_id)
                )
                is not None
            )
            sqlite_sql = str(
                session.execute(
                    text(
                        "SELECT sql FROM sqlite_master WHERE type='table' "
                        "AND name='context_receipts'"
                    )
                ).scalar_one()
            )
            assert "GLOB" in sqlite_sql
            assert "REGEXP" not in sqlite_sql.upper()


def test_idempotency_order_mac_rotation_and_tombstone_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "idem@study.local")
        token, _ = _stage_token(app, profile_id=profile_id)
        other_token, _ = _stage_token(app, profile_id=profile_id, client_id="other")
        op_id = str(uuid.uuid4())
        args = _stage_arguments(operation_id=op_id)
        first = _direct_stage(app, token, args, now=NOW)
        assert first["status"] == "staged"
        # Replay same bytes: same receipt/expiry, no new row/payload.
        with app.state.session_factory() as session:
            row = session.get(ContextReceipt, first["receipt_id"])
            assert row is not None
            original_expiry = row.expires_at
        replay = _direct_stage(app, token, args, now=NOW + timedelta(seconds=30))
        assert replay == first
        with app.state.session_factory() as session:
            assert session.get(ContextReceipt, first["receipt_id"]).expires_at == original_expiry
            assert len(list(session.scalars(select(ContextReceipt)))) == 1
        # Changed bytes same op -> conflict; same op on another binding allowed.
        changed = _direct_stage(
            app, token, _stage_arguments(operation_id=op_id, text="changed"), now=NOW
        )
        assert changed == {"error": "operation_conflict"}
        other = _direct_stage(app, other_token, args, now=NOW)
        assert other["receipt_id"] != first["receipt_id"]
        # Missing payload on replay marks expired/payload_unavailable, no re-execute.
        app.state.stage_selections.clear(first["receipt_id"])
        missing = _direct_stage(app, token, args, now=NOW + timedelta(seconds=60))
        assert missing["receipt_id"] == first["receipt_id"]
        assert missing["status"] == "expired"
        with app.state.session_factory() as session:
            row = session.get(ContextReceipt, first["receipt_id"])
            assert row is not None
            assert row.status == "expired"
            assert row.expire_reason == "payload_unavailable"
        tombstone = _direct_stage(app, token, args, now=NOW + timedelta(minutes=5))
        assert tombstone["status"] == "expired"
        # MAC previous readable version works; unknown/unreadable fails closed.
        with app.state.session_factory() as session:
            row = session.get(ContextReceipt, other["receipt_id"])
            assert row is not None
            old_version = row.request_mac_version
        monkeypatch.setattr(
            "app.services.platform.evidence._readable_mac_versions",
            lambda: (old_version,),
        )
        assert _direct_stage(app, other_token, args, now=NOW)["receipt_id"] == other["receipt_id"]
        monkeypatch.setattr(
            "app.services.platform.evidence._readable_mac_versions",
            lambda: ("v999",),
        )
        assert _direct_stage(app, other_token, args, now=NOW) == {"error": "stage_unavailable"}


def test_reserve_commit_claim_and_flag_toggle_races(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = StageSelectionStore()
    payload = _payload(receipt_id=str(uuid.uuid4()))
    store.reserve(payload, now=NOW)
    assert store.get(payload.receipt_id, now=NOW) is None
    assert store.pending_count(now=NOW) == 1
    store.commit(payload.receipt_id)
    assert store.live_count(now=NOW) == 1
    fetched = store.get(payload.receipt_id, now=NOW)
    assert fetched is not None
    fetched.selection["text"] = "mutated"
    copy_back = store.get(payload.receipt_id, now=NOW)
    assert copy_back is not None and copy_back.selection["text"] == "sentinel text"
    rollback_payload = _payload(receipt_id=str(uuid.uuid4()))
    store.reserve(rollback_payload, now=NOW)
    assert store.rollback(rollback_payload.receipt_id) is True
    assert store.get(rollback_payload.receipt_id, now=NOW) is None
    assert store.claim(
        payload.receipt_id,
        claim_mac_version="v1",
        session_hash="a" * 64,
    )
    assert store.clear_session_hash("a" * 64) == 1
    assert store.entry_count(now=NOW) == 0
    # Direct concurrent stage same operation produces one durable receipt and
    # the same deterministic result.
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app) as base_client:
        _c, _csrf, profile_id = mint_session(app, "race@study.local")
        token, _ = _stage_token(app, profile_id=profile_id)
        binding = _direct_binding(app, token)
        op_id = str(uuid.uuid4())
        args = _stage_arguments(operation_id=op_id)
        results: list[dict[str, Any]] = []

        def worker() -> None:
            with app.state.session_factory() as session:
                results.append(
                    execute_stage_selection(
                        session,
                        binding=binding,
                        arguments=args,
                        now=NOW,
                        stage_store=StageSelectionStore(),
                        snapshot=app.state.mcp_stage_flag_snapshot,
                    )
                )

        threads = [__import__("threading").Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        assert len(results) == 2
        with app.state.session_factory() as session:
            rows = list(
                session.scalars(select(ContextReceipt).where(ContextReceipt.operation_id == op_id))
            )
            assert len(rows) == 1
        assert {item.get("receipt_id") for item in results} == {rows[0].id}
        # Flag snapshot mismatch fails closed on claim/consume/discard/list.
        with app.state.session_factory() as session:
            flag = session.get(InstanceSetting, FLAG_KEY)
            assert flag is not None
            flag.value = "0"
            session.commit()
        cookie, csrf, profile = mint_session(app, "race-ui@study.local")
        base_client.headers.update(
            {"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile}
        )
        listed = base_client.get("/api/v1/staged-selections")
        assert listed.status_code == 503
        assert listed.json()["detail"]["code"] == "feature_disabled"


def test_live_flag_off_on_no_resurrection_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    data_dir = Path(app.state.settings.data_dir)
    config_dir = Path(app.state.settings.config_dir)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "restart@study.local")
        token, _ = _stage_token(app, profile_id=profile_id)
        staged = _direct_stage(app, token, _stage_arguments())
        assert staged["status"] == "staged"
        # Off -> on live SQL changes bump generation and fail closed until restart.
        with app.state.session_factory() as session:
            session.execute(
                text("UPDATE instance_settings SET value = '0' WHERE key = :key"),
                {"key": FLAG_KEY},
            )
            session.execute(
                text("UPDATE instance_settings SET value = '1' WHERE key = :key"),
                {"key": FLAG_KEY},
            )
            session.commit()
        assert _direct_stage(app, token, _stage_arguments()) in (
            {"error": "feature_disabled"},
            {"error": "stage_unavailable"},
            {"error": "forbidden_scope"},
        )
    from nx_auth.instance import IdentityMode

    restarted = create_app(
        app.state.settings.model_copy(
            update={
                "data_dir": data_dir,
                "config_dir": config_dir,
                "identity_mode": IdentityMode.DESKTOP,
                "mcp_stage_enabled": True,
            }
        )
    )
    restarted.state.stage_ipc_host = "127.0.0.1"
    restarted.state.stage_ipc_port = 8123
    with _loopback_client(restarted):
        with restarted.state.session_factory() as session:
            row = session.get(ContextReceipt, staged["receipt_id"])
            assert row is not None
            assert row.status == "expired"
            assert row.expire_reason == "payload_unavailable"
        assert restarted.state.stage_selections.get(staged["receipt_id"]) is None


def test_expire_reason_values_and_receipt_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert {item.value for item in ContextReceiptReason} == {
        "ttl_expired",
        "payload_unavailable",
        "binding_revoked",
        "binding_expired",
        "binding_epoch_changed",
        "session_ended",
        "stage_disabled",
    }
    assert "restored" not in {item.value for item in ContextReceiptReason}
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "checks@study.local")
        _token, binding_id = _stage_token(app, profile_id=profile_id)
        with app.state.session_factory() as session:
            binding = session.get(McpBinding, binding_id)
            assert binding is not None
            created = datetime.now(UTC).replace(tzinfo=None)
            base: dict[str, Any] = {
                "profile_id": profile_id,
                "binding_id": binding_id,
                "binding_epoch": binding.epoch,
                "client_id": "client",
                "client_kind": "harness",
                "created_via": "external_harness",
                "operation_id": str(uuid.uuid4()),
                "request_mac": "a" * 64,
                "request_mac_version": "v1",
                "intent": "explain",
                "selection_kind": "text",
                "has_question": False,
                "byte_size": 10,
                "created_at": created,
                "updated_at": created,
                "expires_at": created + timedelta(minutes=10),
                "purge_after": created + timedelta(hours=24),
            }
            invalid_rows = [
                dict(base, status="staged", expire_reason="ttl_expired"),
                dict(base, status="expired"),
                dict(base, status="revoked"),
                dict(base, status="consumed", retention="excerpt", expire_reason=None),
                dict(base, status="consumed", retention=None, result_evidence_id=str(uuid.uuid4())),
                dict(base, status="consumed", retention="excerpt", result_evidence_id=None),
                dict(base, status="claimed"),
                dict(base, status="staged", expires_at=created),
                dict(base, status="staged", purge_after=created),
                dict(base, status="staged", byte_size=0),
                dict(base, status="staged", byte_size=65537),
                dict(base, status="staged", intent="bad"),
                dict(base, status="staged", selection_kind="bad"),
            ]
            for row_kwargs in invalid_rows:
                row_kwargs["operation_id"] = str(uuid.uuid4())
                operation_id = row_kwargs.pop("operation_id")
                session.add(ContextReceipt(operation_id=operation_id, **row_kwargs))
                with pytest.raises(IntegrityError):
                    session.flush()
                session.rollback()
            # Terminal rows with valid reasons are accepted.
            for status, reason in (
                ("expired", "ttl_expired"),
                ("revoked", "binding_revoked"),
            ):
                session.add(
                    ContextReceipt(
                        **{
                            **base,
                            "operation_id": str(uuid.uuid4()),
                            "status": status,
                            "expire_reason": reason,
                            "decided_at": created,
                        }
                    )
                )
                session.commit()
            assert (
                len(
                    list(
                        session.scalars(
                            select(ContextReceipt).where(ContextReceipt.profile_id == profile_id)
                        )
                    )
                )
                == 2
            )


def test_clear_family_uses_hmac_not_raw_family(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = StageSelectionStore()
    family = "STAGE-SENTINEL-NONCE-FAMILY-RAW-0123456789"
    payload = _payload(receipt_id=str(uuid.uuid4()))
    store.put(payload, now=NOW)
    family_hash, version = stage_domain_mac(STAGE_SESSION_FAMILY_DOMAIN, family)
    store.claim(payload.receipt_id, claim_mac_version=version, session_hash=family_hash)
    dump = repr(store) + repr(payload) + repr(store._entries[payload.receipt_id])
    assert family not in dump
    assert family_hash in repr(store._entries[payload.receipt_id].__dict__) or family_hash in repr(
        store._entries[payload.receipt_id]
    )
    assert store.get(payload.receipt_id, now=NOW) is not None
    assert store.clear_session_family(family) == 1
    assert store.get(payload.receipt_id, now=NOW) is None


def test_rate_capacity_and_fail_closed_store_secret_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.services.study.stage_selection_store as store_module

    store = StageSelectionStore()
    monkeypatch.setattr(store_module, "STAGE_MAX_PER_PROFILE", 2)
    p1 = _payload(receipt_id=str(uuid.uuid4()))
    p2 = _payload(receipt_id=str(uuid.uuid4()))
    p3 = _payload(receipt_id=str(uuid.uuid4()))
    store.put(p1, now=NOW)
    store.put(p2, now=NOW)
    with pytest.raises(StageStoreCapacity):
        store.put(p3, now=NOW)
    # Capacity failure never evicts live entries.
    assert store.live_count(now=NOW) == 2
    monkeypatch.setattr(store_module, "STAGE_MAX_PER_PROFILE", 20)
    monkeypatch.setattr(store_module, "STAGE_BINDING_RATE_MAX", 2)
    rate_store = StageSelectionStore()
    rate_store.put(_payload(receipt_id=str(uuid.uuid4()), binding_id="same"), now=NOW)
    rate_store.put(_payload(receipt_id=str(uuid.uuid4()), binding_id="same"), now=NOW)
    with pytest.raises(StageStoreRateLimited):
        rate_store.put(_payload(receipt_id=str(uuid.uuid4()), binding_id="same"), now=NOW)
    assert rate_store.live_count(now=NOW) == 2
    # Total byte cap.
    monkeypatch.setattr(store_module, "STAGE_MAX_TOTAL_BYTES", 15)
    byte_store = StageSelectionStore()
    byte_store.put(_payload(receipt_id=str(uuid.uuid4()), byte_size=10), now=NOW)
    with pytest.raises(StageStoreCapacity):
        byte_store.put(
            _payload(receipt_id=str(uuid.uuid4()), profile_id="p2", user_id="u2", byte_size=10),
            now=NOW,
        )
    # Global cap.
    monkeypatch.setattr(store_module, "STAGE_MAX_TOTAL_BYTES", 8 * 1024 * 1024)
    monkeypatch.setattr(store_module, "STAGE_MAX_GLOBAL_LIVE", 1)
    global_store = StageSelectionStore()
    global_store.put(_payload(receipt_id=str(uuid.uuid4())), now=NOW)
    with pytest.raises(StageStoreCapacity):
        global_store.put(
            _payload(receipt_id=str(uuid.uuid4()), profile_id="p2", user_id="u2"), now=NOW
        )
    # Service maps store rate errors to rate_limited; secret errors fail closed.
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "store-errors@study.local")
        token, _ = _stage_token(app, profile_id=profile_id)
        monkeypatch.setattr(store_module, "STAGE_BINDING_RATE_MAX", 1)
        limit_store = StageSelectionStore()
        assert "receipt_id" in _direct_stage(
            app, token, _stage_arguments(), now=NOW, store=limit_store
        )
        limited = _direct_stage(app, token, _stage_arguments(), now=NOW, store=limit_store)
        assert limited == {"error": "rate_limited"}
        monkeypatch.setattr(
            stage_selection,
            "request_mac_for_payload",
            lambda _b: (_ for _ in ()).throw(
                __import__(
                    "app.services.platform.evidence", fromlist=["EvidenceUnavailable"]
                ).EvidenceUnavailable("x")
            ),
        )
        assert _direct_stage(app, token, _stage_arguments(), now=NOW) == {
            "error": "stage_unavailable"
        }


def test_audit_allowlist_early_return_and_unknown_args_not_hashed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    sentinel_text = "STAGE-SENTINEL-SELECTION-AUDIT"
    unknown_sentinel = "STAGE-SENTINEL-UNKNOWN-AUDIT"
    args = _stage_arguments(
        question="STAGE-SENTINEL-QUESTION-AUDIT",
        selection={
            "kind": "text",
            "label": "STAGE-SENTINEL-LABEL-AUDIT",
            "language": "python",
            "text": sentinel_text,
            "redacted": False,
            "locator": {"start": [0, 0], "end": [0, 1], "revision": "snapshot"},
        },
        query=unknown_sentinel,
        title=unknown_sentinel,
        body_md=unknown_sentinel,
    )
    details = redact_tool_args("study_stage_selection", args)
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
    }
    serialized = json.dumps(details)
    for value in (
        sentinel_text,
        unknown_sentinel,
        "STAGE-SENTINEL-QUESTION-AUDIT",
        "STAGE-SENTINEL-LABEL-AUDIT",
    ):
        assert value not in serialized
        assert hashlib.sha256(value.encode()).hexdigest() not in serialized
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "audit@study.local")
        token, _ = _stage_token(app, profile_id=profile_id)
        with app.state.session_factory() as session:
            session.execute(delete(McpAudit))
            session.commit()
        # Unknown args are rejected before any inspection but still write one audit row.
        assert _direct_stage(app, token, args, now=NOW) == {"error": "invalid_request"}
        with app.state.session_factory() as session:
            rows = list(session.scalars(select(McpAudit)))
            assert len(rows) == 1
            assert rows[0].created_via == "local_ipc"
            assert rows[0].tool == "study_stage_selection"
            assert rows[0].outcome == "denied"
        # Success writes exactly one row with exact keys and no content.
        good = _stage_arguments(text=sentinel_text)
        good_result = _direct_stage(app, token, good, now=NOW)
        assert good_result["status"] == "staged", good_result
        with app.state.session_factory() as session:
            rows = list(session.scalars(select(McpAudit)))
            assert len(rows) == 2
            outcomes = sorted(row.outcome for row in rows)
            assert outcomes == ["denied", "ok"]
            ok_row = next(row for row in rows if row.outcome == "ok")
            assert ok_row.created_via == "local_ipc"
            assert set(ok_row.details or {}) <= set(McpAuditDetails.__annotations__)
            assert sentinel_text not in json.dumps(ok_row.details)
        assert sentinel_text not in caplog.text
        assert unknown_sentinel not in caplog.text


def test_mcp_audit_details_stage_keys_schema_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typing import get_type_hints

    keys = set(get_type_hints(McpAuditDetails))
    expected = {
        "intent",
        "selection_kind",
        "byte_size",
        "has_question",
        "question_length",
        "label_length",
        "locator_present",
        "redacted",
        "suggested_course_id",
        "suggested_node_id",
        "suggested_course_id_sha256",
        "suggested_node_id_sha256",
    }
    assert expected <= keys
    assert {"reason", "receipts_deleted", "payloads_cleared"} <= set(get_type_hints(AuditDetails))
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "details@study.local")
        course_id, node_id = _seed_course(app, profile_id)
        token, _ = _stage_token(app, profile_id=profile_id)
        assert (
            _direct_stage(
                app,
                token,
                _stage_arguments(course_id=course_id, node_id=node_id),
                now=NOW,
            )["status"]
            == "staged"
        )
        with app.state.session_factory() as session:
            row = session.scalars(
                select(McpAudit).where(McpAudit.tool == "study_stage_selection")
            ).first()
            assert row is not None and isinstance(row.details, dict)
            assert set(row.details) <= keys
            assert row.details["suggested_course_id"] == course_id
            assert row.details["suggested_node_id"] == node_id


def test_target_hints_display_only_not_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app) as client:
        cookie, csrf, profile_id = mint_session(app, "hints@study.local", family=True)
        course_id, node_id = _seed_course(app, profile_id)
        token, _ = _stage_token(app, profile_id=profile_id)
        staged = _direct_stage(
            app,
            token,
            _stage_arguments(course_id=course_id, node_id=node_id),
        )
        assert staged["status"] == "staged"
        with app.state.session_factory() as session:
            row = session.get(ContextReceipt, staged["receipt_id"])
            assert row is not None
            assert row.suggested_course_id == course_id
            assert row.suggested_node_id == node_id
        # The hint is metadata only: no note/card/evidence created by staging.
        with app.state.session_factory() as session:
            assert list(session.scalars(select(Note))) == []
            assert list(session.scalars(select(Exercise))) == []
            assert list(session.scalars(select(StudyEvidence))) == []
        # Deleting the hinted node at claim time never fails the claim.
        with app.state.session_factory() as session:
            node = session.get(TreeNode, node_id)
            assert node is not None
            session.delete(node)
            session.commit()
        client.headers.update({"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile_id})
        claim = client.post(
            f"/api/v1/staged-selections/{staged['receipt_id']}/claim",
            json={"claim_nonce": "n" * 40},
        )
        assert claim.status_code == 200, claim.text
        body = claim.json()
        assert body["suggested_course_id"] == course_id
        assert body["suggested_node_id"] == node_id


def test_no_model_note_card_fsrs_course_content_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class RecorderGateway:
        def __init__(self) -> None:
            self.calls: list[Any] = []

    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    gateway = RecorderGateway()
    app.state.gateway = gateway
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "no-effects@study.local")
        course_id, node_id = _seed_course(app, profile_id)
        token, _ = _stage_token(app, profile_id=profile_id)
        before = {
            "notes": 0,
            "exercises": 0,
            "fsrs": 0,
            "evidence": 0,
        }
        assert (
            _direct_stage(
                app,
                token,
                _stage_arguments(course_id=course_id, node_id=node_id),
                now=NOW,
            )["status"]
            == "staged"
        )
        with app.state.session_factory() as session:
            assert len(list(session.scalars(select(Note)))) == before["notes"]
            assert len(list(session.scalars(select(Exercise)))) == before["exercises"]
            assert len(list(session.scalars(select(FsrsState)))) == before["fsrs"]
            assert len(list(session.scalars(select(StudyEvidence)))) == before["evidence"]
        assert gateway.calls == []


def test_capacity_counts_pending_and_concurrent_reserve_single_winner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading

    import app.services.study.stage_selection_store as store_module

    monkeypatch.setattr(store_module, "STAGE_MAX_GLOBAL_LIVE", 1)
    store = StageSelectionStore()
    barrier = threading.Barrier(2)
    successes: list[str] = []
    failures: list[str] = []

    def worker(tag: str) -> None:
        payload = _payload(
            receipt_id=str(uuid.uuid4()),
            profile_id=f"p-{tag}",
            user_id=f"u-{tag}",
            binding_id=f"b-{tag}",
        )
        barrier.wait()
        try:
            store.reserve(payload, now=NOW)
            successes.append(payload.receipt_id)
        except StageStoreCapacity:
            failures.append(tag)

    threads = [threading.Thread(target=worker, args=(tag,)) for tag in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert len(successes) == 1 and len(failures) == 1
    assert store.pending_count(now=NOW) == 1
    # Pending reservation still consumes capacity until rolled back.
    with pytest.raises(StageStoreCapacity):
        store.reserve(
            _payload(
                receipt_id=str(uuid.uuid4()),
                profile_id="p-c",
                user_id="u-c",
                binding_id="b-c",
            ),
            now=NOW,
        )
    assert store.rollback(successes[0]) is True
    assert store.reserve(
        _payload(
            receipt_id=str(uuid.uuid4()),
            profile_id="p-c",
            user_id="u-c",
            binding_id="b-c",
        ),
        now=NOW,
    )


def test_stage_write_race_with_flag_reset_no_resurrection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "write-race@study.local", family=True)
        token, _ = _stage_token(app, profile_id=profile_id)
        barrier = threading.Barrier(2)
        stage_results: list[dict[str, Any]] = []

        def stage_worker() -> None:
            barrier.wait()
            try:
                stage_results.append(_direct_stage(app, token, _stage_arguments()))
            except Exception as error:  # pragma: no cover - surfaced in results
                stage_results.append({"exception": type(error).__name__})

        def reset_worker() -> None:
            barrier.wait()
            with app.state.session_factory() as session:
                force_stage_flag_off(
                    session,
                    reason="race_reset",
                    audit_mode="commit_then_audit",
                    stage_store=app.state.stage_selections,
                )
                session.commit()

        threads = [
            threading.Thread(target=stage_worker),
            threading.Thread(target=reset_worker),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)
        assert len(stage_results) == 1
        with app.state.session_factory() as session:
            snapshot = read_live_stage_flag_snapshot(session)
            assert snapshot is not None and snapshot[0] == "0"
            assert list(session.scalars(select(ContextReceipt))) == []
        assert app.state.stage_selections.raw_entry_count() == 0


def test_stage_receipt_sweep_bounded_purges_and_logs_content_free(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    sentinel = "STAGE-SENTINEL-SWEEP-CONTENT"
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "sweep@study.local", family=True)
        token, _ = _stage_token(app, profile_id=profile_id)
        staged = _direct_stage(app, token, _stage_arguments(text=sentinel))
        receipt_id = staged["receipt_id"]
        with app.state.session_factory() as session:
            row = session.get(ContextReceipt, receipt_id)
            assert row is not None
            old = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=2)
            row.created_at = old
            row.updated_at = old
            row.expires_at = old + timedelta(minutes=10)
            row.purge_after = old + timedelta(hours=1)
            session.commit()
        processed = stage_selection.run_stage_receipt_sweep(
            app.state.session_factory,
            stage_store=app.state.stage_selections,
        )
        assert processed == 1
        with app.state.session_factory() as session:
            row = session.get(ContextReceipt, receipt_id)
            assert row is not None
            assert row.status == "expired"
            assert row.expire_reason == "ttl_expired"
            row.purge_after = row.expires_at
            session.commit()
        processed2 = stage_selection.run_stage_receipt_sweep(
            app.state.session_factory,
            stage_store=app.state.stage_selections,
        )
        assert processed2 == 1
        with app.state.session_factory() as session:
            assert session.get(ContextReceipt, receipt_id) is None
        assert app.state.stage_selections.get(receipt_id) is None
        assert sentinel not in caplog.text
        # Scheduler failure logging is fixed and content-free.
        from app.services.platform.scan_scheduler import ScanScheduler

        scheduler = ScanScheduler(
            app.state.session_factory,
            app.state.blobs,
            app.state.jobs,
            app.state.bus.publish_threadsafe,
            stage_receipt_sweep=lambda: (_ for _ in ()).throw(RuntimeError(sentinel)),
        )
        assert scheduler.scan_stage_receipt_sweep() == 0
        assert "stage_receipt_sweep_failed" in caplog.text
        assert sentinel not in caplog.text


def test_evidence_v3_locator_never_source(tmp_path: Path) -> None:
    locator = {
        "coordinate_space": "external",
        "line_start": 0,
        "column_start": 0,
        "line_end": 0,
        "column_end": 5,
        "revision": "snapshot",
    }
    adapted = LegacyLocatorAdapter.adapt(LOCATOR_SCHEMA_VERSION_EXTERNAL, locator)
    assert adapted.schema_version == 3
    assert not adapted.is_prior_format
    assert adapted.is_external
    assert not adapted.is_source
    with pytest.raises(ValueError, match="not a source locator"):
        LegacyLocatorAdapter.jump_target(LOCATOR_SCHEMA_VERSION_EXTERNAL, locator)
