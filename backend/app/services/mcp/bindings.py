"""MCP binding store, epoch/restore recovery, pairing and redacted audit.

Plan 258 T3.1 / ADR-0088. This is the single authority for:
- ``ensure_epoch_ready()`` (fail-closed store/epoch/restore-marker recovery),
- one-time hashed pairing codes and exchange for opaque per-binding tokens,
- token verification with server-derived user/profile/scope/allowlist bounds,
- rotate/revoke/audit rows and atomic replay claims.

Raw tokens/codes are returned to the caller once and never stored or logged;
only SHA-256 hex digests are persisted.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from ...core.vocab import (
    McpAuditOutcome,
    McpAuditVia,
    McpClientKind,
    McpRevocationKind,
    McpScope,
    StudyProposalStaleReason,
    StudyProposalStatus,
)
from ...domain.models import (
    AuthSession,
    ContextReceipt,
    McpAudit,
    McpBinding,
    McpEpoch,
    McpGrant,
    McpPairingCode,
    McpPayload,
    McpReceipt,
    McpReplay,
    McpRevocation,
    Profile,
    StudyProposal,
    User,
)
from ...domain.payloads import McpAuditDetails
from .stage_flag import (
    StageSnapshot,
    effective_stage_flag,
    read_live_stage_flag_snapshot,
)
from .tool_registry import STUDY_TOOL_ALLOWLIST

SESSION = sessionmaker[Session]
EPOCH_KEY = "current"
LOCAL_STAGE_PATH = "/api/v1/local/mcp-stage"
EPOCH_MARKER_FILENAME = "mcp_epoch_marker.json"
EXCHANGE_DENIAL_RETENTION_SECONDS = 3600
EXCHANGE_DENIAL_COALESCE_SECONDS = 60
MAX_EXCHANGE_DENIAL_AUDITS = 50
PAIRING_TTL_SECONDS = 300
MAX_PAIRING_TTL_SECONDS = 300
MIN_PAIRING_TTL_SECONDS = 30
BINDING_TTL_DAYS = 30
MAX_ALLOWLIST_ITEMS = 100
MAX_SCOPES = 3
ENABLED_SCOPES = frozenset({McpScope.READ.value, McpScope.PROPOSE.value})
H0_ENABLED_SCOPES = ENABLED_SCOPES
CLOSED_SCOPES = frozenset(member.value for member in McpScope)
_AUDIT_TOOLS = frozenset(STUDY_TOOL_ALLOWLIST) | frozenset(
    {
        "mcp.pairing.issue",
        "mcp.pairing.exchange",
        "mcp.binding.rotate",
        "mcp.binding.revoke",
    }
)

_SAFE_REF_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SAFE_THUMBPRINT_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_CONTEXT_SCOPES = frozenset({"subtree", "node", "course"})
_STAGE_INTENTS = frozenset({"explain", "quiz", "quote", "theory"})
_STAGE_SELECTION_KINDS = frozenset({"text", "code", "cell"})
_UUIDV4_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


class McpError(Exception):
    """Typed MCP service failure (bounded/redacted detail)."""

    code = "internal_error"
    status = 500

    def __init__(
        self, detail: str | None = None, *, code: str | None = None, status: int | None = None
    ) -> None:
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status
        self.detail = detail or self.code
        super().__init__(self.detail)


class McpStoreUnavailable(McpError):
    code = "epoch_unavailable"
    status = 503


class McpEpochNotReady(McpError):
    code = "epoch_unavailable"
    status = 503


class McpInvalidRequest(McpError):
    code = "invalid_request"
    status = 400


class McpAuthError(McpError):
    code = "unauthorized"
    status = 401


class McpForbidden(McpError):
    code = "forbidden_scope"
    status = 403


class McpNotFound(McpError):
    code = "not_found"
    status = 404


class McpConflict(McpError):
    code = "operation_conflict"
    status = 409


@dataclass(frozen=True)
class ResolvedBinding:
    binding_id: str
    user_id: str
    profile_id: str
    client_id: str
    client_kind: str
    scopes: tuple[str, ...]
    allowed_course_ids: tuple[str, ...] | None
    allowed_node_ids: tuple[str, ...] | None
    expires_at: datetime
    epoch: int
    legacy_local_only: bool  # gate-allow: legacy
    token_hash: str = ""


@dataclass(frozen=True)
class EpochReady:
    epoch: int
    bumped: bool = False
    initialized: bool = False


def _now(now: datetime | None = None) -> datetime:
    return now if now is not None else datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", errors="surrogatepass")).hexdigest()


def marker_path(data_dir: Path) -> Path:
    return Path(data_dir) / EPOCH_MARKER_FILENAME


def _read_marker_file(data_dir: Path) -> tuple[str, int] | None:
    path = marker_path(data_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    marker = payload.get("marker")
    epoch = payload.get("epoch")
    if not isinstance(marker, str) or not marker:
        return None
    if not isinstance(epoch, int) or epoch < 1:
        return None
    return marker, epoch


def _write_marker_file(data_dir: Path, *, marker: str, epoch: int) -> None:
    path = marker_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    payload = json.dumps({"marker": marker, "epoch": epoch}, sort_keys=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, payload.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)


def _new_marker() -> str:
    return secrets.token_urlsafe(32)


def invalidate_restore_marker(data_dir: Path) -> None:
    """Durably force a restore-marker mismatch on the next boot/ensure.

    Removing the deployment marker makes an initialized restored DB fail
    ``ensure_epoch_ready`` closed (missing marker ⇒ epoch bump + revocation),
    even if the restored DB's own marker/epoch matches the running process.
    """
    path = marker_path(data_dir)
    path.unlink(missing_ok=True)
    path.with_name(path.name + ".tmp").unlink(missing_ok=True)


def _record_revocation(
    session: Session,
    kind: McpRevocationKind,
    identifier: str,
    *,
    epoch: int | None,
    reason: str,
    now: datetime,
) -> None:
    session.add(
        McpRevocation(
            kind=kind.value,
            identifier=identifier[:200] or "*",
            epoch=epoch,
            reason=reason[:100],
            revoked_at=now,
        )
    )


def _expire_pending_proposals(
    session: Session,
    *,
    reason: StudyProposalStaleReason,
    now: datetime,
    binding_id: str | None = None,
    epoch: int | None = None,
) -> None:
    statement = update(StudyProposal).where(
        StudyProposal.status == StudyProposalStatus.PENDING.value
    )
    if binding_id is not None:
        statement = statement.where(StudyProposal.binding_id == binding_id)
    if epoch is not None:
        binding_ids = list(session.scalars(select(McpBinding.id).where(McpBinding.epoch == epoch)))
        if not binding_ids:
            return
        statement = statement.where(StudyProposal.binding_id.in_(binding_ids))
    session.execute(
        statement.values(
            status=StudyProposalStatus.EXPIRED.value,
            stale_reason=reason.value,
            decided_at=now,
            updated_at=now,
        )
    )


def _revoke_all_artifacts(
    session: Session, *, prior_epoch: int, new_epoch: int, reason: str, now: datetime
) -> None:
    session.execute(
        update(McpBinding)
        .where(McpBinding.revoked_at.is_(None))
        .values(revoked_at=now, revoked_reason=reason, updated_at=now)
    )
    session.execute(update(McpGrant).where(McpGrant.revoked_at.is_(None)).values(revoked_at=now))
    session.execute(delete(McpReplay))
    session.execute(delete(McpPairingCode))
    session.execute(delete(McpReceipt))
    session.execute(delete(McpPayload))
    session.execute(delete(ContextReceipt))
    _expire_pending_proposals(
        session,
        reason=StudyProposalStaleReason.BINDING_EPOCH_CHANGED,
        now=now,
    )
    # A restore/epoch bump also ends every restored auth session/refresh
    # family: revoke live families and bump token versions so old session
    # access/refresh tokens cannot be replayed after the swap.
    session.execute(
        update(AuthSession).where(AuthSession.revoked_at.is_(None)).values(revoked_at=now)
    )
    session.execute(update(User).values(token_version=User.token_version + 1))
    _record_revocation(
        session,
        McpRevocationKind.EPOCH,
        str(prior_epoch),
        epoch=new_epoch,
        reason=reason,
        now=now,
    )
    for kind in (
        McpRevocationKind.BINDING,
        McpRevocationKind.FAMILY,
        McpRevocationKind.RECEIPT,
        McpRevocationKind.PAYLOAD,
        McpRevocationKind.REPLAY,
    ):
        _record_revocation(session, kind, "*", epoch=new_epoch, reason=reason, now=now)


def ensure_epoch_ready(
    session_factory: SESSION,
    *,
    data_dir: Path | None = None,
    expected_epoch: int | None = None,
    restore_marker: str | None = None,
    initialize_if_missing: bool = False,
    force_restore_bump: bool = False,
    also_revoke: Callable[[Session], None] | None = None,
    now: datetime | None = None,
    manage_stage_flag: bool = False,
    stage_flag_callback: Callable[[Session, str], bool] | None = None,
    snapshot_setter: Callable[[StageSnapshot | None], None] | None = None,
) -> EpochReady:
    """Fail-closed epoch/restore-marker readiness before serving MCP.

    - store unavailable (DB error) -> ``McpStoreUnavailable`` (503/deny);
    - uninitialized and not allowed to initialize -> ``McpEpochNotReady``;
    - missing/mismatched restore marker or epoch mismatch (including a
      restored backup) -> increment epoch, revoke old bindings/grants, clear
      replay/pairing artifacts and record family/receipt/payload revocations
      before serving.

    The stdio child and other non-owner callers leave ``manage_stage_flag``
    false (or omit the callback): mismatch/row-none-with-artifacts raises
    ``McpEpochNotReady`` before any DB/marker/flag/receipt mutation so app
    boot owns the reset. Owner boot/restore passes true + callback + setter.
    """
    current = _now(now)
    owner_reset_ready = bool(manage_stage_flag and stage_flag_callback is not None)

    def _notify_snapshot(session: Session) -> None:
        if snapshot_setter is None:
            return
        session.flush()
        session.expire_all()
        snapshot_setter(read_live_stage_flag_snapshot(session))

    try:
        with session_factory() as session:
            row = session.get(McpEpoch, EPOCH_KEY)
            file_marker = _read_marker_file(data_dir) if data_dir is not None else None
            if row is None:
                if not initialize_if_missing:
                    raise McpEpochNotReady("mcp epoch store is not initialized")
                has_artifacts = any(
                    session.scalars(select(model.id).limit(1)).first() is not None
                    for model in (
                        McpBinding,
                        McpPairingCode,
                        McpReplay,
                        McpReceipt,
                        McpPayload,
                        StudyProposal,
                        ContextReceipt,
                    )
                )
                existing_epochs = [
                    int(value)
                    for value in session.scalars(select(McpBinding.epoch))
                    if value is not None
                ]
                file_epoch = file_marker[1] if file_marker is not None else 0
                prior_epoch = max([0, *existing_epochs, file_epoch])
                needs_revoke = prior_epoch >= 1 or has_artifacts or force_restore_bump
                if needs_revoke and not owner_reset_ready:
                    raise McpEpochNotReady("mcp epoch store needs owner reset")
                initial_epoch = prior_epoch + 1 if needs_revoke else 1
                initial_marker = _new_marker()
                row = McpEpoch(
                    key=EPOCH_KEY,
                    epoch=initial_epoch,
                    restore_marker=initial_marker,
                    last_reason="restore_marker_mismatch" if needs_revoke else "initialize",
                    initialized_at=current,
                    updated_at=current,
                )
                session.add(row)
                session.flush()
                if needs_revoke:
                    assert stage_flag_callback is not None
                    stage_flag_callback(
                        session,
                        "restore" if force_restore_bump else "boot_marker_mismatch",
                    )
                    _revoke_all_artifacts(
                        session,
                        prior_epoch=prior_epoch,
                        new_epoch=initial_epoch,
                        reason="restore_marker_mismatch",
                        now=current,
                    )
                    if also_revoke is not None:
                        also_revoke(session)
                if data_dir is not None:
                    _write_marker_file(data_dir, marker=initial_marker, epoch=initial_epoch)
                if needs_revoke:
                    _notify_snapshot(session)
                session.commit()
                return EpochReady(
                    epoch=initial_epoch,
                    initialized=True,
                    bumped=needs_revoke,
                )

            marker_mismatch = False
            if restore_marker is not None and row.restore_marker != restore_marker:
                marker_mismatch = True
            if expected_epoch is not None and row.epoch != expected_epoch:
                marker_mismatch = True
            if data_dir is not None and (
                file_marker is None
                or file_marker[0] != row.restore_marker
                or file_marker[1] != row.epoch
            ):
                marker_mismatch = True
            if force_restore_bump:
                marker_mismatch = True
            if not marker_mismatch:
                return EpochReady(epoch=row.epoch)
            if not owner_reset_ready:
                raise McpEpochNotReady("mcp epoch store needs owner reset")

            prior_epoch = row.epoch
            new_epoch = prior_epoch + 1
            new_marker = _new_marker()
            reason = (
                "restore"
                if force_restore_bump
                else (
                    "epoch_bump"
                    if expected_epoch is not None and row.epoch != expected_epoch
                    else "boot_marker_mismatch"
                )
            )
            row.epoch = new_epoch
            row.restore_marker = new_marker
            row.last_reason = "restore_marker_mismatch"
            row.updated_at = current
            session.flush()
            assert stage_flag_callback is not None
            stage_flag_callback(session, reason)
            _revoke_all_artifacts(
                session,
                prior_epoch=prior_epoch,
                new_epoch=new_epoch,
                reason="restore_marker_mismatch",
                now=current,
            )
            if also_revoke is not None:
                also_revoke(session)
            if data_dir is not None:
                _write_marker_file(data_dir, marker=new_marker, epoch=new_epoch)
            _notify_snapshot(session)
            session.commit()
            return EpochReady(epoch=new_epoch, bumped=True)
    except McpError:
        raise
    except SQLAlchemyError as error:
        raise McpStoreUnavailable("mcp binding store unavailable") from error


def recover_after_restore(
    session_factory: SESSION,
    *,
    data_dir: Path,
    now: datetime | None = None,
    manage_stage_flag: bool = False,
    stage_flag_callback: Callable[[Session, str], bool] | None = None,
    snapshot_setter: Callable[[StageSnapshot | None], None] | None = None,
) -> EpochReady:
    """Force the restoration epoch bump after a database restore."""
    return ensure_epoch_ready(
        session_factory,
        data_dir=data_dir,
        initialize_if_missing=True,
        force_restore_bump=True,
        now=now,
        manage_stage_flag=manage_stage_flag,
        stage_flag_callback=stage_flag_callback,
        snapshot_setter=snapshot_setter,
    )


def _current_epoch(session: Session) -> McpEpoch:
    row = session.get(McpEpoch, EPOCH_KEY)
    if row is None:
        raise McpEpochNotReady("mcp epoch store is not initialized")
    return row


def _validate_scope_list(scopes: list[str], *, stage_enabled: bool = False) -> list[str]:
    if not isinstance(scopes, list) or not scopes or len(scopes) > MAX_SCOPES:
        raise McpInvalidRequest("scopes must be a non-empty bounded list")
    enabled = set(ENABLED_SCOPES)
    if stage_enabled:
        enabled.add(McpScope.STAGE.value)
    cleaned: list[str] = []
    for scope in scopes:
        if scope not in CLOSED_SCOPES:
            raise McpInvalidRequest("unknown scope")
        if scope not in enabled:
            raise McpInvalidRequest("scope is not enabled")
        if scope in cleaned:
            raise McpInvalidRequest("duplicate scope")
        cleaned.append(scope)
    return cleaned


def _validate_client_id(client_id: str) -> str:
    if not isinstance(client_id, str) or not client_id.strip():
        raise McpInvalidRequest("client_id required")
    value = client_id.strip()
    if len(value) > 200 or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise McpInvalidRequest("client_id invalid")
    return value


def _validate_client_kind(client_kind: str) -> str:
    if client_kind not in {member.value for member in McpClientKind}:
        raise McpInvalidRequest("client_kind invalid")
    return client_kind


def _validate_allowlist(values: list[str] | None, field: str) -> list[str] | None:
    if values is None:
        return None
    if not isinstance(values, list) or len(values) > MAX_ALLOWLIST_ITEMS:
        raise McpInvalidRequest(f"{field} must be a bounded list")
    cleaned: list[str] = []
    for item in values:
        if not isinstance(item, str) or not _SAFE_REF_RE.fullmatch(item):
            raise McpInvalidRequest(f"{field} contains an invalid id")
        if item in cleaned:
            raise McpInvalidRequest(f"{field} contains duplicate ids")
        cleaned.append(item)
    return cleaned


def _validate_thumbprint(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _SAFE_THUMBPRINT_RE.fullmatch(value):
        raise McpInvalidRequest("client_key_thumbprint invalid")
    return value


def _validate_label(label: str | None) -> str | None:
    if label is None:
        return None
    if not isinstance(label, str):
        raise McpInvalidRequest("client_label invalid")
    value = label.strip()
    if len(value) > 200 or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise McpInvalidRequest("client_label invalid")
    return value or None


def _safe_ref_or_digest(value: object) -> tuple[str | None, str | None]:
    """Return ``(safe_id, sha256)`` for an untrusted arg id/ref."""
    if not isinstance(value, str) or not value:
        return None, None
    digest = sha256_hex(value)
    try:
        UUID(value)
    except ValueError:
        return None, digest
    return value, None


def redact_tool_args(tool: str, args: dict[str, Any]) -> McpAuditDetails:
    """Strictly redact tool args: ids/refs/enums/counts/digests only."""
    if tool == "study_stage_selection":
        stage_details: McpAuditDetails = {}
        intent = args.get("intent")
        if isinstance(intent, str) and intent in _STAGE_INTENTS:
            stage_details["intent"] = intent
        selection = args.get("selection")
        if isinstance(selection, dict):
            kind = selection.get("kind")
            if isinstance(kind, str) and kind in _STAGE_SELECTION_KINDS:
                stage_details["selection_kind"] = kind
            redacted = selection.get("redacted")
            if isinstance(redacted, bool):
                stage_details["redacted"] = redacted
            label = selection.get("label")
            if isinstance(label, str):
                stage_details["label_length"] = len(label)
            stage_details["locator_present"] = bool(isinstance(selection.get("locator"), dict))
            text = selection.get("text")
            if isinstance(text, str):
                try:
                    stage_details["byte_size"] = len(text.encode("utf-8"))
                except UnicodeEncodeError:
                    stage_details["byte_size"] = len(text.encode("utf-8", errors="surrogatepass"))
            else:
                stage_details["byte_size"] = 0
        else:
            stage_details["byte_size"] = 0
            stage_details["locator_present"] = False
        question = args.get("question")
        if isinstance(question, str):
            stage_details["has_question"] = True
            stage_details["question_length"] = len(question)
        else:
            stage_details["has_question"] = False
        operation_id = args.get("client_operation_id")
        if isinstance(operation_id, str) and _UUIDV4_RE.fullmatch(operation_id):
            stage_details["client_operation_id_sha256"] = sha256_hex(operation_id)
        for arg_name, field_name in (
            ("course_id", "suggested_course_id"),
            ("node_id", "suggested_node_id"),
        ):
            if arg_name not in args:
                continue
            raw_ref = args.get(arg_name)
            if not isinstance(raw_ref, str) or not raw_ref:
                continue
            safe, digest = _safe_ref_or_digest(raw_ref)
            if safe is not None:
                if field_name == "suggested_course_id":
                    stage_details["suggested_course_id"] = safe
                else:
                    stage_details["suggested_node_id"] = safe
            elif digest is not None:
                if field_name == "suggested_course_id":
                    stage_details["suggested_course_id_sha256"] = digest
                else:
                    stage_details["suggested_node_id_sha256"] = digest
        return stage_details
    details: McpAuditDetails = {}
    for key, digest_key in (
        ("node_id", "node_id_sha256"),
        ("course_id", "course_id_sha256"),
        ("proposal_id", "proposal_id_sha256"),
    ):
        if key in args:
            safe, digest = _safe_ref_or_digest(args.get(key))
            if safe is not None:
                details[key] = safe  # type: ignore[literal-required]
            elif digest is not None:
                details[digest_key] = digest  # type: ignore[literal-required]
    if "include_children" in args and isinstance(args.get("include_children"), bool):
        details["include_children"] = args["include_children"]
    if "max_chunks" in args and isinstance(args.get("max_chunks"), int):
        details["max_chunks"] = max(0, min(32, int(args["max_chunks"])))
    if "scope" in args and isinstance(args.get("scope"), str) and args["scope"] in _CONTEXT_SCOPES:
        details["scope"] = args["scope"]
    query = args.get("query")
    if isinstance(query, str):
        details["query_length"] = len(query)
        details["query_sha256"] = sha256_hex(query)
    if tool in {"study_propose_note", "study_propose_card"}:
        details["proposal_kind"] = "note" if tool.endswith("_note") else "card"
    operation_id = args.get("client_operation_id")
    if isinstance(operation_id, str):
        details["client_operation_id_sha256"] = sha256_hex(operation_id)
    if "evidence_ids" in args and isinstance(args.get("evidence_ids"), list):
        evidence_ids = args.get("evidence_ids") or []
        details["evidence_count"] = len(evidence_ids)
        safe_ids = [
            item[:64] for item in evidence_ids[:MAX_ALLOWLIST_ITEMS] if isinstance(item, str)
        ]
        details["evidence_ids_sha256"] = sha256_hex(
            json.dumps(safe_ids, ensure_ascii=False, separators=(",", ":"))
        )
    for field, length_key, digest_key in (
        ("title", "title_length", "title_sha256"),
        ("body_md", "body_length", "body_sha256"),
        ("front_md", "front_length", "front_sha256"),
        ("back_md", "back_length", "back_sha256"),
    ):
        value = args.get(field)
        if isinstance(value, str):
            details[length_key] = len(value)  # type: ignore[literal-required]
            details[digest_key] = sha256_hex(value)  # type: ignore[literal-required]
    tags = args.get("tags")
    if isinstance(tags, list):
        safe_tags = [tag[:60] for tag in tags[:MAX_ALLOWLIST_ITEMS] if isinstance(tag, str)]
        details["tags_count"] = len(tags)
        details["tags_sha256"] = sha256_hex(
            json.dumps(safe_tags, ensure_ascii=False, separators=(",", ":"))
        )
    # No other argument can enter the audit row (never raw content/args).
    return details


def record_audit(
    session: Session,
    *,
    binding_id: str | None = None,
    user_id: str | None = None,
    profile_id: str | None = None,
    created_via: McpAuditVia,
    tool: str,
    outcome: McpAuditOutcome,
    details: McpAuditDetails | None = None,
    now: datetime | None = None,
) -> McpAudit:
    safe_tool = tool if tool in _AUDIT_TOOLS else "mcp.unknown"
    row = McpAudit(
        binding_id=binding_id,
        user_id=user_id,
        profile_id=profile_id,
        created_via=created_via.value,
        tool=safe_tool[:80],
        outcome=outcome.value,
        details=details,
        created_at=_now(now),
    )
    session.add(row)
    session.flush()
    return row


def record_exchange_denial(
    session: Session,
    *,
    client_id: str,
    client_kind: str,
    reason: str,
    now: datetime | None = None,
) -> McpAudit | None:
    """Bounded/coalesced redacted denial audit for pairing exchange.

    - prunes exchange denial rows older than the retention window;
    - coalesces repeated ``rate_limited`` denials per client identity within
      the coalesce window;
    - caps the total retained exchange-denial rows so a flood cannot grow the
      audit table without bound; never stores code/thumbprint.
    """
    current = _now(now)
    digest = sha256_hex(client_id)
    filters = (
        McpAudit.tool == "mcp.pairing.exchange",
        McpAudit.outcome == McpAuditOutcome.DENIED.value,
        McpAudit.created_via == McpAuditVia.EXCHANGE.value,
    )
    existing = list(
        session.scalars(
            select(McpAudit)
            .where(*filters)
            .order_by(McpAudit.created_at.desc(), McpAudit.id.desc())
        )
    )
    retention_cutoff = current - timedelta(seconds=EXCHANGE_DENIAL_RETENTION_SECONDS)
    expired = [row.id for row in existing if _as_utc(row.created_at) < retention_cutoff]
    if expired:
        session.execute(delete(McpAudit).where(McpAudit.id.in_(expired)))
        expired_set = set(expired)
        existing = [row for row in existing if row.id not in expired_set]
    if reason == "rate_limited":
        coalesce_cutoff = current - timedelta(seconds=EXCHANGE_DENIAL_COALESCE_SECONDS)
        for row in existing:
            if _as_utc(row.created_at) < coalesce_cutoff:
                continue
            details = row.details if isinstance(row.details, dict) else {}
            if (
                details.get("reason") == "rate_limited"
                and details.get("client_id_sha256") == digest
            ):
                return None
    row = record_audit(
        session,
        created_via=McpAuditVia.EXCHANGE,
        tool="mcp.pairing.exchange",
        outcome=McpAuditOutcome.DENIED,
        details={
            "client_kind": client_kind,
            "client_id_sha256": digest,
            "reason": reason[:80],
        },
        now=current,
    )
    retained = [row.id, *[item.id for item in existing]]
    if len(retained) > MAX_EXCHANGE_DENIAL_AUDITS:
        session.execute(
            delete(McpAudit).where(McpAudit.id.in_(retained[MAX_EXCHANGE_DENIAL_AUDITS:]))
        )
    session.flush()
    return row


def pair_client(
    session: Session,
    *,
    user_id: str,
    profile_id: str,
    client_id: str,
    client_kind: str,
    scopes: list[str],
    client_label: str | None = None,
    allowed_course_ids: list[str] | None = None,
    allowed_node_ids: list[str] | None = None,
    ttl_seconds: int = PAIRING_TTL_SECONDS,
    now: datetime | None = None,
    stage_enabled: bool = False,
) -> tuple[McpPairingCode, str]:
    """Issue a one-time, hashed, <=5 min pairing code bound to profile/client."""
    current = _now(now)
    profile = session.get(Profile, profile_id)
    if profile is None or profile.user_id != user_id:
        raise McpForbidden("profile not allowed")
    user = session.get(User, user_id)
    if user is None or not user.is_active:
        raise McpForbidden("user not active")
    clean_client = _validate_client_id(client_id)
    clean_kind = _validate_client_kind(client_kind)
    clean_scopes = _validate_scope_list(scopes, stage_enabled=stage_enabled)
    clean_label = _validate_label(client_label)
    courses = _validate_allowlist(allowed_course_ids, "allowed_course_ids")
    nodes = _validate_allowlist(allowed_node_ids, "allowed_node_ids")
    if not isinstance(ttl_seconds, int) or isinstance(ttl_seconds, bool):
        raise McpInvalidRequest("ttl_seconds invalid")
    if ttl_seconds < MIN_PAIRING_TTL_SECONDS or ttl_seconds > MAX_PAIRING_TTL_SECONDS:
        raise McpInvalidRequest("ttl_seconds out of bounds")
    code = secrets.token_urlsafe(32)
    row = McpPairingCode(
        code_hash=sha256_hex(code),
        user_id=user_id,
        profile_id=profile_id,
        client_id=clean_client,
        client_kind=clean_kind,
        client_label=clean_label,
        scopes=clean_scopes,
        allowed_course_ids=courses,
        allowed_node_ids=nodes,
        expires_at=current + timedelta(seconds=ttl_seconds),
        created_at=current,
    )
    session.add(row)
    session.flush()
    record_audit(
        session,
        user_id=user_id,
        profile_id=profile_id,
        created_via=McpAuditVia.MANAGEMENT,
        tool="mcp.pairing.issue",
        outcome=McpAuditOutcome.OK,
        details={
            "client_kind": clean_kind,
            "client_id_sha256": sha256_hex(clean_client),
        },
        now=current,
    )
    return row, code


def _resolve_allowlists(
    binding: McpBinding, grant: McpGrant
) -> tuple[tuple[str, ...] | None, tuple[str, ...] | None]:
    def combine(first: list[str] | None, second: list[str] | None) -> tuple[str, ...] | None:
        if first is None and second is None:
            return None
        if first is None:
            return tuple(second or ())
        if second is None:
            return tuple(first)
        second_set = set(second)
        return tuple(item for item in first if item in second_set)

    return (
        combine(binding.allowed_course_ids, grant.allowed_course_ids),
        combine(binding.allowed_node_ids, grant.allowed_node_ids),
    )


def exchange_pairing_code(
    session: Session,
    *,
    code: str,
    client_id: str,
    client_kind: str,
    client_key_thumbprint: str | None = None,
    now: datetime | None = None,
    stage_enabled: bool = False,
) -> tuple[McpBinding, str]:
    """Exchange a one-time pairing code for a per-binding opaque token."""
    current = _now(now)
    if not isinstance(code, str) or not code or len(code) > 256:
        raise McpAuthError("invalid pairing code")
    clean_client = _validate_client_id(client_id)
    clean_kind = _validate_client_kind(client_kind)
    clean_thumbprint = _validate_thumbprint(client_key_thumbprint)
    code_hash = sha256_hex(code)
    row = session.scalars(
        select(McpPairingCode).where(McpPairingCode.code_hash == code_hash).limit(1)
    ).first()
    if row is None:
        raise McpAuthError("invalid pairing code")
    if row.client_id != clean_client or row.client_kind != clean_kind:
        raise McpAuthError("invalid pairing code")
    if row.consumed_at is not None:
        raise McpAuthError("pairing code already used")
    if _as_utc(row.expires_at) <= current:
        raise McpAuthError("pairing code expired")
    try:
        _validate_scope_list(list(row.scopes or []), stage_enabled=stage_enabled)
    except McpInvalidRequest as error:
        raise McpForbidden("forbidden_scope") from error
    consumed = session.execute(
        update(McpPairingCode)
        .where(McpPairingCode.id == row.id, McpPairingCode.consumed_at.is_(None))
        .values(consumed_at=current)
    )
    if getattr(consumed, "rowcount", 0) != 1:
        raise McpAuthError("pairing code already used")
    user = session.get(User, row.user_id)
    profile = session.get(Profile, row.profile_id)
    if user is None or not user.is_active or profile is None or profile.user_id != row.user_id:
        raise McpAuthError("pairing code invalid")
    epoch_row = _current_epoch(session)
    if is_epoch_revoked(session, epoch_row.epoch):
        raise McpAuthError("binding epoch revoked")
    token = secrets.token_urlsafe(48)
    binding = McpBinding(
        user_id=row.user_id,
        profile_id=row.profile_id,
        client_id=row.client_id,
        client_kind=row.client_kind,
        client_label=row.client_label,
        client_key_thumbprint=clean_thumbprint,
        token_hash=sha256_hex(token),
        scopes=list(row.scopes),
        allowed_course_ids=list(row.allowed_course_ids)
        if row.allowed_course_ids is not None
        else None,
        allowed_node_ids=list(row.allowed_node_ids) if row.allowed_node_ids is not None else None,
        expires_at=current + timedelta(days=BINDING_TTL_DAYS),
        epoch=epoch_row.epoch,
        legacy_local_only=False,  # gate-allow: legacy
        created_at=current,
        updated_at=current,
    )
    session.add(binding)
    session.flush()
    for scope in row.scopes:
        session.add(
            McpGrant(
                binding_id=binding.id,
                profile_id=binding.profile_id,
                scope=scope,
                allowed_course_ids=list(row.allowed_course_ids)
                if row.allowed_course_ids is not None
                else None,
                allowed_node_ids=list(row.allowed_node_ids)
                if row.allowed_node_ids is not None
                else None,
                expires_at=None,
                created_at=current,
            )
        )
    session.flush()
    record_audit(
        session,
        binding_id=binding.id,
        user_id=binding.user_id,
        profile_id=binding.profile_id,
        created_via=McpAuditVia.EXCHANGE,
        tool="mcp.pairing.exchange",
        outcome=McpAuditOutcome.OK,
        details={
            "client_kind": binding.client_kind,
            "client_id_sha256": sha256_hex(binding.client_id),
            "epoch": binding.epoch,
        },
        now=current,
    )
    return binding, token


def verify_binding_token(
    session: Session,
    token: str,
    *,
    required_scope: str | None = McpScope.READ.value,
    touch: bool = False,
    now: datetime | None = None,
    stage_snapshot: StageSnapshot | None = None,
) -> ResolvedBinding:
    """Resolve and verify an opaque local binding token; fail closed."""
    current = _now(now)
    if not isinstance(token, str) or not token or len(token) > 512:
        raise McpAuthError("invalid binding token")
    token_hash = sha256_hex(token)
    binding = session.scalars(
        select(McpBinding).where(McpBinding.token_hash == token_hash).limit(1)
    ).first()
    if binding is None:
        raise McpAuthError("invalid binding token")
    if binding.revoked_at is not None:
        raise McpAuthError("binding revoked")
    if _as_utc(binding.expires_at) <= current:
        raise McpAuthError("binding expired")
    user = session.get(User, binding.user_id)
    profile = session.get(Profile, binding.profile_id)
    if user is None or not user.is_active or profile is None or profile.user_id != binding.user_id:
        raise McpAuthError("binding owner invalid")
    epoch_row = _current_epoch(session)
    if binding.epoch != epoch_row.epoch:
        raise McpAuthError("binding epoch stale")
    if is_epoch_revoked(session, binding.epoch):
        raise McpAuthError("binding epoch revoked")
    if is_revoked(session, McpRevocationKind.BINDING.value, binding.id):
        raise McpAuthError("binding revoked")
    if is_revoked(session, McpRevocationKind.TOKEN.value, token_hash):
        raise McpAuthError("binding token revoked")
    courses: tuple[str, ...] | None = None
    nodes: tuple[str, ...] | None = None
    if required_scope is not None:
        if required_scope == McpScope.STAGE.value and not effective_stage_flag(
            session, stage_snapshot
        ):
            raise McpForbidden("forbidden_scope")
        if required_scope not in (binding.scopes or []):
            raise McpForbidden("forbidden_scope")
        grant = session.scalars(
            select(McpGrant)
            .where(
                McpGrant.binding_id == binding.id,
                McpGrant.scope == required_scope,
            )
            .limit(1)
        ).first()
        if grant is None or grant.revoked_at is not None:
            raise McpForbidden("forbidden_scope")
        if grant.profile_id != binding.profile_id:
            raise McpForbidden("forbidden_profile", code="forbidden_profile")
        if grant.expires_at is not None and _as_utc(grant.expires_at) <= current:
            raise McpForbidden("forbidden_scope")
        courses, nodes = _resolve_allowlists(binding, grant)
    if touch:
        binding.last_used_at = current
        session.flush()
    active_scopes = tuple(scope for scope in binding.scopes or [] if scope in CLOSED_SCOPES)
    return ResolvedBinding(
        binding_id=binding.id,
        user_id=binding.user_id,
        profile_id=binding.profile_id,
        client_id=binding.client_id,
        client_kind=binding.client_kind,
        scopes=active_scopes,
        allowed_course_ids=courses,
        allowed_node_ids=nodes,
        expires_at=_as_utc(binding.expires_at),
        epoch=binding.epoch,
        legacy_local_only=bool(binding.legacy_local_only),  # gate-allow: legacy
        token_hash=binding.token_hash,
    )


def recheck_binding_for_use(
    session: Session,
    binding: ResolvedBinding,
    *,
    required_scope: str,
    now: datetime | None = None,
    stage_snapshot: StageSnapshot | None = None,
) -> ResolvedBinding:
    """Defence-in-depth recheck of the binding/grant/profile at tool use."""
    current = _now(now)
    row = session.get(McpBinding, binding.binding_id)
    if row is None or row.revoked_at is not None:
        raise McpAuthError("binding revoked")
    if binding.token_hash and row.token_hash != binding.token_hash:
        raise McpAuthError("binding token rotated")
    if row.user_id != binding.user_id or row.profile_id != binding.profile_id:
        raise McpForbidden("forbidden_profile", code="forbidden_profile")
    if _as_utc(row.expires_at) <= current:
        raise McpAuthError("binding expired")
    user = session.get(User, row.user_id)
    profile = session.get(Profile, row.profile_id)
    if user is None or not user.is_active or profile is None or profile.user_id != row.user_id:
        raise McpAuthError("binding owner invalid")
    epoch_row = _current_epoch(session)
    if row.epoch != epoch_row.epoch or binding.epoch != epoch_row.epoch:
        raise McpAuthError("binding epoch stale")
    if is_epoch_revoked(session, row.epoch):
        raise McpAuthError("binding epoch revoked")
    if is_revoked(session, McpRevocationKind.BINDING.value, row.id):
        raise McpAuthError("binding revoked")
    if is_revoked(session, McpRevocationKind.TOKEN.value, row.token_hash):
        raise McpAuthError("binding token revoked")
    if required_scope == McpScope.STAGE.value and not effective_stage_flag(session, stage_snapshot):
        raise McpForbidden("forbidden_scope")
    if required_scope not in (row.scopes or []) or required_scope not in binding.scopes:
        raise McpForbidden("forbidden_scope")
    grant = session.scalars(
        select(McpGrant)
        .where(
            McpGrant.binding_id == row.id,
            McpGrant.scope == required_scope,
        )
        .limit(1)
    ).first()
    if grant is None or grant.revoked_at is not None:
        raise McpForbidden("forbidden_scope")
    if grant.profile_id != row.profile_id:
        raise McpForbidden("forbidden_profile", code="forbidden_profile")
    if grant.expires_at is not None and _as_utc(grant.expires_at) <= current:
        raise McpForbidden("forbidden_scope")
    courses, nodes = _resolve_allowlists(row, grant)
    active_scopes = tuple(scope for scope in row.scopes or [] if scope in CLOSED_SCOPES)
    return ResolvedBinding(
        binding_id=row.id,
        user_id=row.user_id,
        profile_id=row.profile_id,
        client_id=row.client_id,
        client_kind=row.client_kind,
        scopes=active_scopes,
        allowed_course_ids=courses,
        allowed_node_ids=nodes,
        expires_at=_as_utc(row.expires_at),
        epoch=row.epoch,
        legacy_local_only=bool(row.legacy_local_only),  # gate-allow: legacy
        token_hash=row.token_hash,
    )


def list_bindings(
    session: Session, *, user_id: str, profile_id: str | None = None
) -> list[McpBinding]:
    statement = select(McpBinding).where(McpBinding.user_id == user_id)
    if profile_id is not None:
        statement = statement.where(McpBinding.profile_id == profile_id)
    return list(session.scalars(statement.order_by(McpBinding.created_at.desc())))


def _owned_binding(session: Session, *, user_id: str, binding_id: str) -> McpBinding:
    binding = session.get(McpBinding, binding_id)
    if binding is None or binding.user_id != user_id:
        raise McpNotFound("binding not found")
    return binding


def rotate_binding(
    session: Session,
    *,
    user_id: str,
    binding_id: str,
    now: datetime | None = None,
) -> tuple[McpBinding, str]:
    current = _now(now)
    binding = _owned_binding(session, user_id=user_id, binding_id=binding_id)
    if binding.revoked_at is not None:
        raise McpForbidden("binding revoked")
    epoch_row = _current_epoch(session)
    if binding.epoch != epoch_row.epoch:
        raise McpForbidden("binding epoch stale")
    prior_hash = binding.token_hash
    token = secrets.token_urlsafe(48)
    binding.token_hash = sha256_hex(token)
    binding.expires_at = current + timedelta(days=BINDING_TTL_DAYS)
    binding.updated_at = current
    _record_revocation(
        session,
        McpRevocationKind.TOKEN,
        prior_hash,
        epoch=binding.epoch,
        reason="rotated",
        now=current,
    )
    record_audit(
        session,
        binding_id=binding.id,
        user_id=binding.user_id,
        profile_id=binding.profile_id,
        created_via=McpAuditVia.MANAGEMENT,
        tool="mcp.binding.rotate",
        outcome=McpAuditOutcome.OK,
        details={
            "client_kind": binding.client_kind,
            "client_id_sha256": sha256_hex(binding.client_id),
            "epoch": binding.epoch,
        },
        now=current,
    )
    session.flush()
    return binding, token


def revoke_binding(
    session: Session,
    *,
    user_id: str,
    binding_id: str,
    reason: str = "revoked",
    now: datetime | None = None,
    stage_store: Any | None = None,
) -> McpBinding:
    current = _now(now)
    binding = _owned_binding(session, user_id=user_id, binding_id=binding_id)
    if binding.revoked_at is None:
        binding.revoked_at = current
        binding.revoked_reason = reason[:100]
        binding.updated_at = current
    session.execute(
        update(McpGrant)
        .where(McpGrant.binding_id == binding.id, McpGrant.revoked_at.is_(None))
        .values(revoked_at=current)
    )
    session.execute(
        update(ContextReceipt)
        .where(
            ContextReceipt.binding_id == binding.id,
            ContextReceipt.status.in_(["staged", "claimed"]),
        )
        .values(
            status="revoked",
            expire_reason="binding_revoked",
            decided_at=current,
            purge_after=current + timedelta(seconds=86_400),
            updated_at=current,
            claimed_at=None,
            claim_nonce_hash=None,
            claim_session_hash=None,
            claim_mac_version=None,
        )
    )
    _expire_pending_proposals(
        session,
        reason=StudyProposalStaleReason.BINDING_REVOKED,
        now=current,
        binding_id=binding.id,
    )
    if not is_revoked(session, McpRevocationKind.BINDING.value, binding.id):
        _record_revocation(
            session,
            McpRevocationKind.BINDING,
            binding.id,
            epoch=binding.epoch,
            reason=reason,
            now=current,
        )
    record_audit(
        session,
        binding_id=binding.id,
        user_id=binding.user_id,
        profile_id=binding.profile_id,
        created_via=McpAuditVia.MANAGEMENT,
        tool="mcp.binding.revoke",
        outcome=McpAuditOutcome.OK,
        details={
            "client_kind": binding.client_kind,
            "client_id_sha256": sha256_hex(binding.client_id),
            "reason": reason[:100],
        },
        now=current,
    )
    session.flush()
    if stage_store is not None:
        clear_binding = getattr(stage_store, "clear_binding", None)
        if callable(clear_binding):
            import contextlib

            with contextlib.suppress(Exception):
                clear_binding(binding.id)
    return binding


def list_audit(
    session: Session,
    *,
    user_id: str,
    binding_id: str | None = None,
    limit: int = 100,
) -> list[McpAudit]:
    bounded = max(1, min(200, int(limit)))
    statement = select(McpAudit).where(McpAudit.user_id == user_id)
    if binding_id is not None:
        statement = statement.where(McpAudit.binding_id == binding_id)
    return list(session.scalars(statement.order_by(McpAudit.created_at.desc()).limit(bounded)))


def claim_replay(
    session: Session,
    binding_id: str,
    jti: str,
    *,
    expires_at: datetime,
    now: datetime | None = None,
) -> bool:
    """Atomically claim ``(binding_id, jti)``; False on replay/constraint."""
    current = _now(now)
    try:
        with session.begin_nested():
            epoch_row = _current_epoch(session)
            session.add(
                McpReplay(
                    binding_id=binding_id,
                    jti=jti[:128],
                    epoch=epoch_row.epoch,
                    claimed_at=current,
                    expires_at=expires_at,
                )
            )
            session.flush()
        return True
    except IntegrityError:
        return False


def is_replay_claimed(session: Session, binding_id: str, jti: str) -> bool:
    row = session.scalars(
        select(McpReplay.id)
        .where(McpReplay.binding_id == binding_id, McpReplay.jti == jti[:128])
        .limit(1)
    ).first()
    return row is not None


def purge_expired_replay(session: Session, *, now: datetime | None = None) -> int:
    current = _now(now)
    result = session.execute(delete(McpReplay).where(McpReplay.expires_at <= current))
    return int(getattr(result, "rowcount", 0) or 0)


def revoke(
    session: Session,
    kind: McpRevocationKind,
    identifier: str,
    *,
    epoch: int | None = None,
    reason: str = "revoked",
    now: datetime | None = None,
) -> None:
    if is_revoked(session, kind.value, identifier):
        return
    _record_revocation(
        session,
        kind,
        identifier,
        epoch=epoch,
        reason=reason,
        now=_now(now),
    )
    session.flush()


def is_revoked(session: Session, kind: str, identifier: str) -> bool:
    row = session.scalars(
        select(McpRevocation.id)
        .where(
            McpRevocation.kind == kind,
            McpRevocation.identifier == identifier[:200],
        )
        .limit(1)
    ).first()
    return row is not None


def revoke_epoch(
    session: Session,
    epoch: int,
    *,
    reason: str = "revoked",
    now: datetime | None = None,
    stage_store: Any | None = None,
) -> None:
    current = _now(now)
    _record_revocation(
        session,
        McpRevocationKind.EPOCH,
        str(epoch),
        epoch=epoch,
        reason=reason,
        now=current,
    )
    receipt_ids = list(
        session.scalars(
            select(ContextReceipt.id).where(
                ContextReceipt.binding_epoch == epoch,
                ContextReceipt.status.in_(["staged", "claimed"]),
            )
        )
    )
    session.execute(
        update(ContextReceipt)
        .where(
            ContextReceipt.binding_epoch == epoch,
            ContextReceipt.status.in_(["staged", "claimed"]),
        )
        .values(
            status="expired",
            expire_reason="binding_epoch_changed",
            decided_at=current,
            purge_after=current + timedelta(seconds=86_400),
            updated_at=current,
            claimed_at=None,
            claim_nonce_hash=None,
            claim_session_hash=None,
            claim_mac_version=None,
        )
    )
    _expire_pending_proposals(
        session,
        reason=StudyProposalStaleReason.BINDING_EPOCH_CHANGED,
        now=current,
        epoch=epoch,
    )
    session.flush()
    if stage_store is not None and receipt_ids:
        clear_many = getattr(stage_store, "clear_many", None)
        if callable(clear_many):
            import contextlib

            with contextlib.suppress(Exception):
                clear_many(receipt_ids)


def is_epoch_revoked(session: Session, epoch: int) -> bool:
    row = session.scalars(
        select(McpRevocation.id)
        .where(
            McpRevocation.kind == McpRevocationKind.EPOCH.value,
            McpRevocation.identifier == str(epoch),
        )
        .limit(1)
    ).first()
    return row is not None


def revoke_all(
    session: Session,
    *,
    reason: str = "restore",
    before_epoch: int | None = None,
    now: datetime | None = None,
) -> int:
    current = _now(now)
    epoch_row = _current_epoch(session)
    target_epoch = before_epoch if before_epoch is not None else epoch_row.epoch
    _revoke_all_artifacts(
        session,
        prior_epoch=max(1, target_epoch - 1),
        new_epoch=target_epoch,
        reason=reason,
        now=current,
    )
    session.flush()
    return 1


def make_machine_verifier(
    session_factory: SESSION,
    *,
    readiness: Callable[[], bool] | None = None,
) -> Callable[..., dict[str, Any] | None]:
    """Auth-kit machine-route verifier seam: fail-closed on any error."""

    def verifier(*args: Any) -> dict[str, Any] | None:
        scope = args[0] if args else None
        local_stage = isinstance(scope, dict) and scope.get("path") == LOCAL_STAGE_PATH
        if readiness is not None and not local_stage and not readiness():
            return None
        token: str | None = None
        for arg in reversed(args):
            if isinstance(arg, str) and arg:
                token = arg
                break
        if token is None:
            return None
        try:
            with session_factory() as session:
                binding = verify_binding_token(session, token, required_scope=None)
                return {
                    "binding_id": binding.binding_id,
                    "user_id": binding.user_id,
                    "profile_id": binding.profile_id,
                    "client_id": binding.client_id,
                    "scopes": binding.scopes,
                    "epoch": binding.epoch,
                }
        except Exception:
            return None

    return verifier
