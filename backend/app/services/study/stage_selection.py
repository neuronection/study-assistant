"""Staged selection validation, receipts, claim/consume and lifecycle (plan 243 H1B).

The external-harness tool stages a bounded selection into durable receipt
metadata (``context_receipts``) plus the app-process volatile payload store;
the native session API lets the profile owner claim/preview, discard, or
consume it as one canonical ``study_evidence`` row with an external v3 locator.
No model, note, card, exercise, quiz, FSRS or course-content read occurs here.
"""

from __future__ import annotations

import base64
import binascii
import copy
import hmac
import json
import logging
import re
import time
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from nx_auth.tokens import AuthMode
from sqlalchemy import and_, delete, false, or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from ...core.vocab import (
    ContextReceiptReason,
    ContextReceiptRetention,
    ContextReceiptStatus,
    EvidenceCreatedVia,
    EvidenceKind,
    EvidenceRetention,
    McpAuditOutcome,
    McpAuditVia,
    McpScope,
    StageIntent,
    StageSelectionKind,
    VerificationState,
)
from ...domain.models import (
    ContextReceipt,
    Course,
    McpBinding,
    McpEpoch,
    McpGrant,
    Profile,
    StudyEvidence,
    TreeNode,
)
from ...domain.payloads import McpAuditDetails
from ..mcp.bindings import (
    ResolvedBinding,
    is_epoch_revoked,
    is_revoked,
    record_audit,
    redact_tool_args,
)
from ..mcp.stage_flag import (
    effective_stage_flag,
    read_live_stage_flag_snapshot,
)
from ..platform.evidence import (
    STAGE_CLAIM_NONCE_DOMAIN,
    STAGE_SESSION_FAMILY_DOMAIN,
    STAGE_SESSION_LOCAL_BOOT_DOMAIN,
    EvidenceError,
    EvidenceUnavailable,
    quote_mac_for_text,
    request_mac_for_payload,
    stage_domain_mac,
    stage_domain_mac_for_version,
    validate_evidence_text,
    verify_request_mac,
)
from ..source.locate import (
    EXTERNAL_COORDINATE_SPACE,
    LOCATOR_SCHEMA_VERSION_EXTERNAL,
)
from .stage_selection_store import (
    STAGE_APPROVAL_MAX_SECONDS,
    STAGE_MAX_ARGUMENT_BYTES,
    STAGE_TOMBSTONE_SECONDS,
    STAGE_TTL_SECONDS,
    StagePayload,
    StageSelectionStore,
    StageStoreError,
)

logger = logging.getLogger(__name__)

STAGE_TOOL_NAME = "study_stage_selection"
CURSOR_MAX_CHARS = 512
DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 100
STAGE_SWEEP_BATCH_SIZE = 500
STAGE_SWEEP_MAX_BATCHES = 20
STAGE_SWEEP_DEADLINE_SECONDS = 15.0
MAX_QUESTION_CHARS = 4000
MAX_LABEL_CHARS = 100
MAX_LANGUAGE_CHARS = 32
MAX_LOCATOR_UNIT_ID_CHARS = 64
MAX_HINT_CHARS = 64
APPROVAL_PAST_SKEW_SECONDS = 30
DEFAULT_STAGED_LABEL = "Staged selection"

_UUIDV4_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
_APPROVED_UNTIL_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$")
_CLAIM_NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
_LANGUAGE_RE = re.compile(r"^[a-zA-Z0-9_+#.-]+$")
_UNIT_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_FORBIDDEN_IDENTITY_ARGS = frozenset(
    {"profile_id", "user_id", "tenant_id", "subject_id", "profile", "user"}
)
_ALLOWED_STAGE_ARGS = frozenset(
    {
        "client_operation_id",
        "approved_until",
        "intent",
        "selection",
        "question",
        "course_id",
        "node_id",
    }
)
_ALLOWED_SELECTION_KEYS = frozenset({"kind", "text", "redacted", "label", "language", "locator"})
_ALLOWED_LOCATOR_KEYS = frozenset({"start", "end", "revision", "unit_id"})
_BIDI_CONTROLS = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
    "\u2066\u2067\u2068\u2069\u206a\u206b\u206c\u206d\u206e\u206f"
)


class StageActionError(Exception):
    """Typed stage/claim action failure with closed code/status."""

    def __init__(
        self,
        code: str,
        status: int,
        message: str,
        *,
        persist: bool = False,
    ) -> None:
        self.code = code
        self.status = status
        self.message = message
        self.persist = persist
        super().__init__(message)


@dataclass(frozen=True)
class StageSelectionInput:
    operation_id: str
    approved_until_raw: str
    approved_until: datetime
    intent: str
    question: str | None
    selection: dict[str, Any]
    locator: dict[str, Any] | None
    suggested_course_id: str | None
    suggested_node_id: str | None
    byte_size: int
    canonical_arguments_bytes: bytes
    canonical_request_bytes: bytes


@dataclass(frozen=True)
class SessionIdentity:
    kind: str
    domain: str
    value: str

    def hash_current(self) -> tuple[str, str]:
        return stage_domain_mac(self.domain, self.value)

    def hash_for_version(self, version: str) -> str:
        return stage_domain_mac_for_version(self.domain, self.value, version)


def _now(now: datetime | None = None) -> datetime:
    return now if now is not None else datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _iso_z(value: datetime) -> str:
    return _as_utc(value).isoformat().replace("+00:00", "Z")


def _next_midnight(now: datetime) -> datetime:
    return now + timedelta(seconds=STAGE_TOMBSTONE_SECONDS)


def _invalid(message: str = "invalid_request") -> StageActionError:
    return StageActionError("invalid_request", 422, message)


def _canonical_uuid(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw or len(raw) > 64:
        return None
    try:
        return str(UUID(raw))
    except (AttributeError, TypeError, ValueError):
        return None


def _canonical_receipt_id(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw:
        return None
    canonical = _canonical_uuid(raw)
    if canonical is None or canonical != raw:
        return None
    return canonical


def _has_unsafe_text(value: str, *, allow_line_breaks: bool = False) -> bool:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return True
    for char in value:
        if allow_line_breaks and char in "\t\n\r":
            continue
        if char in _BIDI_CONTROLS:
            return True
        if unicodedata.category(char) in {"Cc", "Cs"}:
            return True
    return False


def _validate_question(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_QUESTION_CHARS:
        raise _invalid("question invalid")
    if _has_unsafe_text(value, allow_line_breaks=True):
        raise _invalid("question invalid")
    return value


def _validate_label(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_LABEL_CHARS:
        raise _invalid("label invalid")
    if "/" in value or "\\" in value or _has_unsafe_text(value, allow_line_breaks=False):
        raise _invalid("label invalid")
    return value


def _validate_language(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_LANGUAGE_CHARS
        or _LANGUAGE_RE.fullmatch(value) is None
    ):
        raise _invalid("language invalid")
    return value


def _validate_coordinate(value: Any, name: str) -> list[int]:
    if not isinstance(value, list) or len(value) != 2:
        raise _invalid(f"locator {name} invalid")
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int) or item < 0 or item > 2147483647:
            raise _invalid(f"locator {name} invalid")
    return [int(value[0]), int(value[1])]


def _validate_locator(value: Any, *, kind: str, redacted: bool) -> dict[str, Any] | None:
    if value is None:
        if redacted:
            return None
        if kind == StageSelectionKind.CELL.value:
            raise _invalid("cell selection requires locator unit_id")
        return None
    if not isinstance(value, dict):
        raise _invalid("locator invalid")
    if set(value) - _ALLOWED_LOCATOR_KEYS:
        raise _invalid("locator invalid")
    if redacted:
        raise _invalid("redacted selection must not include a locator")
    for key in ("start", "end", "revision"):
        if key not in value:
            raise _invalid("locator invalid")
    if "unit_id" in value and value["unit_id"] is None:
        raise _invalid("locator invalid")
    start = _validate_coordinate(value["start"], "start")
    end = _validate_coordinate(value["end"], "end")
    if tuple(end) <= tuple(start):
        raise _invalid("locator end must follow start")
    revision = value["revision"]
    if revision not in {"snapshot", "unsaved"}:
        raise _invalid("locator revision invalid")
    unit_id: str | None = None
    if "unit_id" in value:
        raw_unit = value["unit_id"]
        if (
            not isinstance(raw_unit, str)
            or not raw_unit
            or len(raw_unit) > MAX_LOCATOR_UNIT_ID_CHARS
            or _UNIT_ID_RE.fullmatch(raw_unit) is None
        ):
            raise _invalid("locator unit_id invalid")
        unit_id = raw_unit
    if kind == StageSelectionKind.CELL.value:
        if unit_id is None:
            raise _invalid("cell selection requires locator unit_id")
    elif unit_id is not None:
        raise _invalid("unit_id is only valid for cell selections")
    locator: dict[str, Any] = {
        "start": start,
        "end": end,
        "revision": revision,
    }
    if unit_id is not None:
        locator["unit_id"] = unit_id
    return locator


def _parse_approved_until(raw: Any) -> tuple[str, datetime]:
    if (
        not isinstance(raw, str)
        or not raw
        or len(raw) > 64
        or _APPROVED_UNTIL_RE.fullmatch(raw) is None
    ):
        raise _invalid("approved_until invalid")
    try:
        parsed = datetime.fromisoformat(raw[:-1] + "+00:00")
    except ValueError as error:
        raise _invalid("approved_until invalid") from error
    if parsed.tzinfo is None:
        raise _invalid("approved_until invalid")
    return raw, parsed.astimezone(UTC)


def validate_stage_selection_input(
    arguments: Mapping[str, Any],
    *,
    binding_id: str,
) -> StageSelectionInput:
    """Validate and canonicalize the closed stage tool arguments."""
    if not isinstance(arguments, Mapping):
        raise _invalid()
    if _FORBIDDEN_IDENTITY_ARGS.intersection(arguments):
        raise _invalid("request-selected identity is not allowed")
    if set(arguments) - _ALLOWED_STAGE_ARGS:
        raise _invalid("unknown argument")
    for required in ("client_operation_id", "approved_until", "intent", "selection"):
        if required not in arguments:
            raise _invalid(f"{required} required")
    operation_id = arguments.get("client_operation_id")
    if not isinstance(operation_id, str) or _UUIDV4_RE.fullmatch(operation_id) is None:
        raise _invalid("client_operation_id invalid")
    approved_raw, approved_at = _parse_approved_until(arguments.get("approved_until"))
    intent = arguments.get("intent")
    if not isinstance(intent, str) or intent not in {item.value for item in StageIntent}:
        raise _invalid("intent invalid")
    question: str | None = None
    if "question" in arguments:
        if arguments["question"] is None:
            raise _invalid("question must not be null")
        question = _validate_question(arguments["question"])
    suggested_course_id: str | None = None
    suggested_node_id: str | None = None
    for name, target in (
        ("course_id", "course"),
        ("node_id", "node"),
    ):
        if name not in arguments:
            continue
        if arguments[name] is None:
            raise _invalid(f"{name} must not be null")
        canonical = _canonical_uuid(arguments[name])
        if canonical is None:
            raise _invalid(f"{name} invalid")
        if target == "course":
            suggested_course_id = canonical
        else:
            suggested_node_id = canonical
    selection_raw = arguments.get("selection")
    if not isinstance(selection_raw, Mapping):
        raise _invalid("selection invalid")
    if set(selection_raw) - _ALLOWED_SELECTION_KEYS:
        raise _invalid("selection invalid")
    for required in ("kind", "text", "redacted"):
        if required not in selection_raw:
            raise _invalid(f"selection {required} required")
    kind = selection_raw.get("kind")
    if not isinstance(kind, str) or kind not in {item.value for item in StageSelectionKind}:
        raise _invalid("selection kind invalid")
    redacted = selection_raw.get("redacted")
    if not isinstance(redacted, bool):
        raise _invalid("selection redacted invalid")
    text = selection_raw.get("text")
    if not isinstance(text, str) or len(text) > 65536:
        raise _invalid("selection text invalid")
    try:
        validate_evidence_text(text)
    except EvidenceError as error:
        raise _invalid("selection text invalid") from error
    try:
        text_bytes = text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise _invalid("selection text invalid") from error
    byte_size = len(text_bytes)
    label: str | None = None
    if "label" in selection_raw:
        if selection_raw["label"] is None:
            raise _invalid("selection label must not be null")
        label = _validate_label(selection_raw["label"])
    language: str | None = None
    if "language" in selection_raw:
        if selection_raw["language"] is None:
            raise _invalid("selection language must not be null")
        language = _validate_language(selection_raw["language"])
    locator_raw = selection_raw.get("locator")
    if "locator" in selection_raw and locator_raw is None:
        raise _invalid("selection locator must not be null")
    locator = _validate_locator(locator_raw, kind=kind, redacted=redacted)
    selection: dict[str, Any] = {
        "kind": kind,
        "text": text,
        "redacted": redacted,
        "label": label,
        "language": language,
        "locator": copy.deepcopy(locator),
    }
    canonical_selection: dict[str, Any] = {
        "kind": kind,
        "label": label,
        "language": language,
        "text": text,
        "locator": _canonical_locator(locator),
        "redacted": redacted,
    }
    canonical_payload = {
        "domain": "study.stage.selection",
        "v": 1,
        "binding_id": binding_id,
        "client_operation_id": operation_id,
        "approved_until": approved_raw,
        "intent": intent,
        "question": question,
        "selection": canonical_selection,
        "suggested_course_id": suggested_course_id,
        "suggested_node_id": suggested_node_id,
    }
    try:
        canonical_arguments = json.dumps(
            dict(arguments),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        canonical_request = json.dumps(
            canonical_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError) as error:
        raise _invalid("arguments cannot be encoded") from error
    if len(canonical_arguments) > STAGE_MAX_ARGUMENT_BYTES:
        raise _invalid("arguments exceed byte cap")
    if len(canonical_request) > STAGE_MAX_ARGUMENT_BYTES:
        raise _invalid("request exceeds byte cap")
    return StageSelectionInput(
        operation_id=operation_id,
        approved_until_raw=approved_raw,
        approved_until=approved_at,
        intent=intent,
        question=question,
        selection=selection,
        locator=locator,
        suggested_course_id=suggested_course_id,
        suggested_node_id=suggested_node_id,
        byte_size=byte_size,
        canonical_arguments_bytes=canonical_arguments,
        canonical_request_bytes=canonical_request,
    )


def _canonical_locator(locator: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if locator is None:
        return None
    value: dict[str, Any] = {
        "start": list(locator["start"]),
        "end": list(locator["end"]),
        "revision": locator["revision"],
        "unit_id": locator.get("unit_id"),
    }
    return value


def canonical_stage_request_bytes(validated: StageSelectionInput, *, binding_id: str) -> bytes:
    del binding_id
    return validated.canonical_request_bytes


def claim_path(receipt_id: str) -> str:
    return f"/selections?receipt={receipt_id}"


def _mcp_result(row: ContextReceipt) -> dict[str, Any]:
    return {
        "receipt_id": row.id,
        "status": row.status,
        "expires_at": _iso_z(row.expires_at),
        "claim_path": claim_path(row.id),
    }


def serialize_receipt_metadata(row: ContextReceipt) -> dict[str, Any]:
    return {
        "id": row.id,
        "status": row.status,
        "expire_reason": row.expire_reason,
        "created_via": row.created_via,
        "client_id": row.client_id,
        "client_kind": row.client_kind,
        "intent": row.intent,
        "selection_kind": row.selection_kind,
        "has_question": bool(row.has_question),
        "byte_size": int(row.byte_size),
        "suggested_course_id": row.suggested_course_id,
        "suggested_node_id": row.suggested_node_id,
        "claim_path": claim_path(row.id),
        "result_evidence_id": row.result_evidence_id,
        "created_at": _as_utc(row.created_at),
        "expires_at": _as_utc(row.expires_at),
        "claimed_at": _as_utc(row.claimed_at) if row.claimed_at else None,
        "decided_at": _as_utc(row.decided_at) if row.decided_at else None,
    }


def _payload_selection_for_preview(payload: StagePayload) -> dict[str, Any]:
    selection = payload.selection
    result: dict[str, Any] = {
        "kind": selection.get("kind"),
        "text": selection.get("text"),
        "redacted": selection.get("redacted"),
    }
    for key in ("label", "language", "locator"):
        if selection.get(key) is not None:
            result[key] = copy.deepcopy(selection[key])
    return result


def _preview(row: ContextReceipt, payload: StagePayload) -> dict[str, Any]:
    result: dict[str, Any] = {
        "receipt_id": row.id,
        "status": "claimed",
        "expires_at": _iso_z(row.expires_at),
        "intent": row.intent,
        "selection": _payload_selection_for_preview(payload),
        "client": {"client_id": row.client_id, "client_kind": row.client_kind},
        "created_via": row.created_via,
        "provenance": {
            "created_via": row.created_via,
            "client_binding_id": row.binding_id,
        },
    }
    if payload.question is not None:
        result["question"] = payload.question
    if row.suggested_course_id is not None:
        result["suggested_course_id"] = row.suggested_course_id
    if row.suggested_node_id is not None:
        result["suggested_node_id"] = row.suggested_node_id
    return result


def _audit_stage(
    session: Session,
    binding: ResolvedBinding,
    arguments: Any,
    *,
    outcome: McpAuditOutcome,
    now: datetime,
) -> None:
    safe_args = arguments if isinstance(arguments, dict) else {}
    details: McpAuditDetails = redact_tool_args(STAGE_TOOL_NAME, safe_args)
    record_audit(
        session,
        binding_id=binding.binding_id,
        user_id=binding.user_id,
        profile_id=binding.profile_id,
        created_via=McpAuditVia.LOCAL_IPC,
        tool=STAGE_TOOL_NAME,
        outcome=outcome,
        details=details,
        now=now,
    )


def _resolve_target_hints(
    session: Session,
    binding: ResolvedBinding,
    *,
    suggested_course_id: str | None,
    suggested_node_id: str | None,
) -> tuple[str | None, str | None]:
    course: Course | None = None
    node: TreeNode | None = None
    if suggested_course_id is not None:
        course = session.get(Course, suggested_course_id)
        if (
            course is None
            or course.profile_id != binding.profile_id
            or course.archived_at is not None
        ):
            raise StageActionError("not_found", 404, "not_found")
        if binding.allowed_course_ids is not None and course.id not in binding.allowed_course_ids:
            raise StageActionError("not_found", 404, "not_found")
    if suggested_node_id is not None:
        node = session.get(TreeNode, suggested_node_id)
        if node is None:
            raise StageActionError("not_found", 404, "not_found")
        node_course = session.get(Course, node.course_id)
        if (
            node_course is None
            or node_course.profile_id != binding.profile_id
            or node_course.archived_at is not None
        ):
            raise StageActionError("not_found", 404, "not_found")
        if course is not None and node.course_id != course.id:
            raise StageActionError("not_found", 404, "not_found")
        if (
            binding.allowed_course_ids is not None
            and node.course_id not in binding.allowed_course_ids
        ):
            raise StageActionError("not_found", 404, "not_found")
        if binding.allowed_node_ids is not None:
            allowed = set(binding.allowed_node_ids)
            current: TreeNode | None = node
            seen: set[str] = set()
            found = False
            while current is not None and current.id not in seen:
                seen.add(current.id)
                if current.id in allowed:
                    found = True
                    break
                if not current.parent_id:
                    break
                current = session.get(TreeNode, current.parent_id)
            if not found:
                raise StageActionError("not_found", 404, "not_found")
    elif course is not None and binding.allowed_node_ids is not None:
        raise StageActionError("not_found", 404, "not_found")
    return (
        suggested_course_id if course is not None else None,
        suggested_node_id if node is not None else None,
    )


def _verify_request_for_existing(
    session: Session,
    row: ContextReceipt,
    canonical_bytes: bytes,
) -> None:
    del session
    try:
        matched = verify_request_mac(canonical_bytes, row.request_mac, row.request_mac_version)
    except EvidenceUnavailable as error:
        raise StageActionError("stage_unavailable", 503, "stage_unavailable") from error
    if not matched:
        raise StageActionError("operation_conflict", 409, "operation_conflict")


def _require_effective_flag(session: Session, snapshot: Any) -> None:
    if snapshot is None:
        raise StageActionError("feature_disabled", 503, "feature_disabled")
    if not effective_stage_flag(session, snapshot):
        live = read_live_stage_flag_snapshot(session)
        if live is None:
            raise StageActionError("stage_unavailable", 503, "stage_unavailable")
        if live[0] != "1" or live != snapshot:
            raise StageActionError("feature_disabled", 503, "feature_disabled")
        raise StageActionError("stage_unavailable", 503, "stage_unavailable")


def _expire_or_revoke_row(
    session: Session,
    row: ContextReceipt,
    *,
    status: str,
    reason: ContextReceiptReason,
    now: datetime,
) -> None:
    row.status = status
    row.expire_reason = reason.value
    row.decided_at = now
    row.purge_after = _next_midnight(now)
    row.updated_at = now
    row.claimed_at = None
    row.claim_nonce_hash = None
    row.claim_session_hash = None
    row.claim_mac_version = None
    session.flush()


def _require_payload_for_row(
    row: ContextReceipt,
    payload: StagePayload | None,
) -> StagePayload:
    if (
        payload is None
        or payload.receipt_id != row.id
        or payload.profile_id != row.profile_id
        or payload.binding_id != row.binding_id
        or payload.binding_epoch != row.binding_epoch
    ):
        raise StageActionError("receipt_unavailable", 410, "receipt_unavailable")
    return payload


def _clear_store_payload(store: Any, receipt_id: str) -> None:
    if store is None:
        return
    clear = getattr(store, "clear", None)
    if callable(clear):
        try:
            clear(receipt_id)
        except Exception:
            logger.warning("stage_payload_clear_failed")


def _binding_problem(
    session: Session,
    row: ContextReceipt,
    *,
    now: datetime,
) -> tuple[str, ContextReceiptReason] | None:
    binding = session.get(McpBinding, row.binding_id)
    if binding is None or binding.profile_id != row.profile_id:
        return "revoked", ContextReceiptReason.BINDING_REVOKED
    if binding.revoked_at is not None or is_revoked(session, "binding", binding.id):
        return "revoked", ContextReceiptReason.BINDING_REVOKED
    if _as_utc(binding.expires_at) <= now:
        return "expired", ContextReceiptReason.BINDING_EXPIRED
    if is_revoked(session, "token", binding.token_hash):
        return "revoked", ContextReceiptReason.BINDING_REVOKED
    epoch_row = session.get(McpEpoch, "current")
    if (
        epoch_row is None
        or binding.epoch != epoch_row.epoch
        or binding.epoch != row.binding_epoch
        or is_epoch_revoked(session, binding.epoch)
    ):
        return "expired", ContextReceiptReason.BINDING_EPOCH_CHANGED
    if McpScope.STAGE.value not in (binding.scopes or []):
        return "revoked", ContextReceiptReason.BINDING_REVOKED
    grant = session.scalar(
        select(McpGrant)
        .where(
            McpGrant.binding_id == binding.id,
            McpGrant.scope == McpScope.STAGE.value,
        )
        .limit(1)
    )
    if grant is None or grant.revoked_at is not None or grant.profile_id != row.profile_id:
        return "revoked", ContextReceiptReason.BINDING_REVOKED
    if grant.expires_at is not None and _as_utc(grant.expires_at) <= now:
        return "expired", ContextReceiptReason.BINDING_EXPIRED
    return None


def _check_and_apply_binding_state(
    session: Session,
    row: ContextReceipt,
    *,
    now: datetime,
    store: Any,
) -> None:
    problem = _binding_problem(session, row, now=now)
    if problem is None:
        return
    status, reason = problem
    _expire_or_revoke_row(session, row, status=status, reason=reason, now=now)
    session.commit()
    _clear_store_payload(store, row.id)
    if status == "revoked":
        raise StageActionError("receipt_revoked", 410, "receipt_revoked")
    raise StageActionError("receipt_expired", 410, "receipt_expired")


def execute_stage_selection(
    session: Session,
    *,
    binding: ResolvedBinding,
    arguments: dict[str, Any],
    now: datetime | None = None,
    stage_store: Any | None = None,
    snapshot: Any | None = None,
) -> dict[str, Any]:
    """Validate, idempotently stage a selection and write exactly one local_ipc audit row."""
    current = _now(now)
    info = getattr(session, "info", None)
    if stage_store is None and isinstance(info, dict):
        stage_store = info.get("stage_store")
    if snapshot is None and isinstance(info, dict):
        snapshot = info.get("stage_snapshot")
    outcome = McpAuditOutcome.DENIED
    try:
        validated = validate_stage_selection_input(arguments, binding_id=binding.binding_id)
        _acquire_receipt_write_lock(session)
        existing = session.scalar(
            select(ContextReceipt).where(
                ContextReceipt.binding_id == binding.binding_id,
                ContextReceipt.operation_id == validated.operation_id,
            )
        )
        if existing is not None:
            _verify_request_for_existing(session, existing, validated.canonical_request_bytes)
            if existing.status in {
                ContextReceiptStatus.STAGED.value,
                ContextReceiptStatus.CLAIMED.value,
            }:
                if _as_utc(existing.expires_at) <= current:
                    _expire_or_revoke_row(
                        session,
                        existing,
                        status=ContextReceiptStatus.EXPIRED.value,
                        reason=ContextReceiptReason.TTL_EXPIRED,
                        now=current,
                    )
                    _audit_stage(
                        session, binding, arguments, outcome=McpAuditOutcome.OK, now=current
                    )
                    session.commit()
                    _clear_store_payload(stage_store, existing.id)
                    return _mcp_result(existing)
                payload = (
                    stage_store.get(existing.id, now=current) if stage_store is not None else None
                )
                if (
                    payload is None
                    or payload.receipt_id != existing.id
                    or payload.profile_id != existing.profile_id
                    or payload.binding_id != existing.binding_id
                ):
                    _expire_or_revoke_row(
                        session,
                        existing,
                        status=ContextReceiptStatus.EXPIRED.value,
                        reason=ContextReceiptReason.PAYLOAD_UNAVAILABLE,
                        now=current,
                    )
                    _audit_stage(
                        session, binding, arguments, outcome=McpAuditOutcome.OK, now=current
                    )
                    session.commit()
                    _clear_store_payload(stage_store, existing.id)
                    return _mcp_result(existing)
            _audit_stage(session, binding, arguments, outcome=McpAuditOutcome.OK, now=current)
            session.commit()
            outcome = McpAuditOutcome.OK
            return _mcp_result(existing)

        _require_effective_flag(session, snapshot)
        effective_deadline = min(
            validated.approved_until,
            current + timedelta(seconds=STAGE_APPROVAL_MAX_SECONDS),
        )
        if current > effective_deadline + timedelta(seconds=APPROVAL_PAST_SKEW_SECONDS):
            raise StageActionError("expired", 410, "expired")
        course_hint, node_hint = _resolve_target_hints(
            session,
            binding,
            suggested_course_id=validated.suggested_course_id,
            suggested_node_id=validated.suggested_node_id,
        )
        if not isinstance(stage_store, StageSelectionStore) and stage_store is None:
            raise StageActionError("stage_unavailable", 503, "stage_unavailable")
        try:
            request_mac, mac_version = request_mac_for_payload(validated.canonical_request_bytes)
        except EvidenceUnavailable as error:
            raise StageActionError("stage_unavailable", 503, "stage_unavailable") from error
        receipt_id = str(uuid4())
        created_at = current
        expires_at = current + timedelta(seconds=STAGE_TTL_SECONDS)
        purge_after = _next_midnight(expires_at)
        payload = StagePayload(
            receipt_id=receipt_id,
            profile_id=binding.profile_id,
            user_id=binding.user_id,
            binding_id=binding.binding_id,
            binding_epoch=binding.epoch,
            client_id=binding.client_id,
            client_kind=binding.client_kind,
            created_via=EvidenceCreatedVia.EXTERNAL_HARNESS.value,
            intent=validated.intent,
            question=validated.question,
            selection=copy.deepcopy(validated.selection),
            suggested_course_id=course_hint,
            suggested_node_id=node_hint,
            byte_size=validated.byte_size,
            claim_mac_version=None,
            created_at=created_at,
            expires_at=expires_at,
        )
        try:
            stage_store.reserve(payload, now=current)
            stage_store.commit(receipt_id)
        except StageStoreError as error:
            raise StageActionError("rate_limited", 429, "rate_limited") from error
        row = ContextReceipt(
            id=receipt_id,
            profile_id=binding.profile_id,
            binding_id=binding.binding_id,
            binding_epoch=binding.epoch,
            client_id=binding.client_id,
            client_kind=binding.client_kind,
            created_via=EvidenceCreatedVia.EXTERNAL_HARNESS.value,
            operation_id=validated.operation_id,
            request_mac=request_mac,
            request_mac_version=mac_version,
            status=ContextReceiptStatus.STAGED.value,
            expire_reason=None,
            intent=validated.intent,
            selection_kind=validated.selection["kind"],
            has_question=validated.question is not None,
            byte_size=validated.byte_size,
            suggested_course_id=course_hint,
            suggested_node_id=node_hint,
            created_at=created_at,
            updated_at=created_at,
            expires_at=expires_at,
            purge_after=purge_after,
        )
        try:
            with session.begin_nested():
                session.add(row)
                session.flush()
                _audit_stage(session, binding, arguments, outcome=McpAuditOutcome.OK, now=current)
            session.commit()
            outcome = McpAuditOutcome.OK
            return _mcp_result(row)
        except IntegrityError:
            _clear_store_payload(stage_store, receipt_id)
            existing = session.scalar(
                select(ContextReceipt).where(
                    ContextReceipt.binding_id == binding.binding_id,
                    ContextReceipt.operation_id == validated.operation_id,
                )
            )
            if existing is None:
                raise StageActionError("stage_unavailable", 503, "stage_unavailable") from None
            _verify_request_for_existing(session, existing, validated.canonical_request_bytes)
            _audit_stage(session, binding, arguments, outcome=McpAuditOutcome.OK, now=current)
            session.commit()
            outcome = McpAuditOutcome.OK
            return _mcp_result(existing)
        except Exception:
            _clear_store_payload(stage_store, receipt_id)
            session.rollback()
            raise
    except StageActionError as error:
        if outcome != McpAuditOutcome.OK:
            try:
                _audit_stage(
                    session,
                    binding,
                    arguments,
                    outcome=McpAuditOutcome.DENIED,
                    now=current,
                )
                session.commit()
            except Exception:
                session.rollback()
        return {"error": error.code}


# ---------------------------------------------------------------------------
# Native claim/list/consume/discard services
# ---------------------------------------------------------------------------


def resolve_claim_session_identity(principal: Any, *, app_state: Any) -> SessionIdentity:
    family_id = getattr(principal, "family_id", None)
    if isinstance(family_id, str) and family_id:
        return SessionIdentity("family", STAGE_SESSION_FAMILY_DOMAIN, family_id)
    auth_mode = getattr(principal, "auth_mode", None)
    auth_value = str(getattr(auth_mode, "value", auth_mode))
    if auth_value != AuthMode.LOCAL_BOOT.value:
        raise StageActionError("session_unavailable", 403, "session_unavailable")
    kit = getattr(app_state, "auth", None)
    if kit is None:
        raise StageActionError("session_unavailable", 403, "session_unavailable")
    try:
        from nx_auth.instance import can_accept_local_boot

        if not can_accept_local_boot(kit.state):
            raise StageActionError("session_unavailable", 403, "session_unavailable")
    except StageActionError:
        raise
    except Exception as error:
        raise StageActionError("session_unavailable", 403, "session_unavailable") from error
    boot_id = getattr(app_state, "app_boot_id", None)
    user_id = getattr(principal, "user_id", None)
    if not isinstance(boot_id, str) or not boot_id or not isinstance(user_id, str) or not user_id:
        raise StageActionError("session_unavailable", 403, "session_unavailable")
    return SessionIdentity(
        "local_boot",
        STAGE_SESSION_LOCAL_BOOT_DOMAIN,
        f"local_boot:{user_id}:{boot_id}",
    )


def _validate_claim_nonce(nonce: Any) -> str:
    if not isinstance(nonce, str) or _CLAIM_NONCE_RE.fullmatch(nonce) is None:
        raise StageActionError("validation_error", 422, "invalid claim nonce")
    return nonce


def _hash_for_current(nonce: Any) -> tuple[str, str]:
    value = _validate_claim_nonce(nonce)
    try:
        return stage_domain_mac(STAGE_CLAIM_NONCE_DOMAIN, value)
    except (EvidenceError, ValueError) as error:
        raise StageActionError("stage_unavailable", 503, "stage_unavailable") from error


def _verify_stored_hash(
    identity: SessionIdentity,
    stored_hash: str | None,
    stored_version: str | None,
) -> bool:
    if not stored_hash or not stored_version:
        return False
    try:
        expected = identity.hash_for_version(stored_version)
    except EvidenceUnavailable as error:
        raise StageActionError("stage_unavailable", 503, "stage_unavailable") from error
    return hmac.compare_digest(expected, stored_hash)


def _verify_stored_nonce(nonce: str, stored_hash: str | None, stored_version: str | None) -> bool:
    if not stored_hash or not stored_version:
        return False
    value = _validate_claim_nonce(nonce)
    try:
        expected = stage_domain_mac_for_version(STAGE_CLAIM_NONCE_DOMAIN, value, stored_version)
    except EvidenceUnavailable as error:
        raise StageActionError("stage_unavailable", 503, "stage_unavailable") from error
    return hmac.compare_digest(expected, stored_hash)


def _acquire_receipt_write_lock(session: Session) -> None:
    if session.get_bind().dialect.name == "sqlite":
        session.execute(update(ContextReceipt).where(false()).values(id=ContextReceipt.id))


def _fetch_owned_receipt(
    session: Session,
    *,
    profile_id: str,
    receipt_id: str,
    for_update: bool = False,
) -> ContextReceipt:
    rid = _canonical_receipt_id(receipt_id)
    if rid is None:
        raise StageActionError("receipt_not_found", 404, "receipt not found")
    statement = select(ContextReceipt).where(
        ContextReceipt.id == rid,
        ContextReceipt.profile_id == profile_id,
    )
    if for_update and session.get_bind().dialect.name == "postgresql":
        statement = statement.with_for_update()
    row = session.scalar(statement.execution_options(populate_existing=True))
    if row is None:
        raise StageActionError("receipt_not_found", 404, "receipt not found")
    return row


def _expire_due_for_profile(
    session: Session,
    *,
    profile_id: str,
    now: datetime,
    stage_store: Any,
) -> list[str]:
    rows = list(
        session.scalars(
            select(ContextReceipt).where(
                ContextReceipt.profile_id == profile_id,
                ContextReceipt.status.in_(
                    [ContextReceiptStatus.STAGED.value, ContextReceiptStatus.CLAIMED.value]
                ),
            )
        )
    )
    cleared: list[str] = []
    for row in rows:
        reason: ContextReceiptReason | None = None
        if _as_utc(row.expires_at) <= now:
            reason = ContextReceiptReason.TTL_EXPIRED
        elif stage_store is not None:
            has_payload = getattr(stage_store, "has_payload", None)
            if callable(has_payload) and not has_payload(row.id, now=now):
                reason = ContextReceiptReason.PAYLOAD_UNAVAILABLE
            elif not callable(has_payload):
                getter = getattr(stage_store, "get", None)
                if callable(getter) and getter(row.id, now=now) is None:
                    reason = ContextReceiptReason.PAYLOAD_UNAVAILABLE
        if reason is None:
            continue
        _expire_or_revoke_row(
            session,
            row,
            status=ContextReceiptStatus.EXPIRED.value,
            reason=reason,
            now=now,
        )
        cleared.append(row.id)
    return cleared


def expire_due_receipts_for_profile(
    session: Session,
    *,
    profile_id: str,
    now: datetime | None = None,
    stage_store: Any = None,
) -> int:
    current = _now(now)
    cleared = _expire_due_for_profile(
        session, profile_id=profile_id, now=current, stage_store=stage_store
    )
    if cleared:
        session.commit()
        if stage_store is not None:
            clear_many = getattr(stage_store, "clear_many", None)
            if callable(clear_many):
                try:
                    clear_many(cleared)
                except Exception:
                    logger.warning("stage_payload_clear_failed")
    return len(cleared)


def expire_due_receipts_on_boot(
    session: Session,
    *,
    flag_enabled: bool,
    now: datetime | None = None,
) -> int:
    current = _now(now)
    reason = (
        ContextReceiptReason.PAYLOAD_UNAVAILABLE
        if flag_enabled
        else ContextReceiptReason.STAGE_DISABLED
    )
    rows = list(
        session.scalars(
            select(ContextReceipt).where(
                ContextReceipt.status.in_(
                    [ContextReceiptStatus.STAGED.value, ContextReceiptStatus.CLAIMED.value]
                )
            )
        )
    )
    for row in rows:
        _expire_or_revoke_row(
            session,
            row,
            status=ContextReceiptStatus.EXPIRED.value,
            reason=reason,
            now=current,
        )
    if rows:
        session.commit()
    return len(rows)


def expire_receipts_for_user(
    session: Session,
    *,
    user_id: str,
    reason: ContextReceiptReason = ContextReceiptReason.SESSION_ENDED,
    now: datetime | None = None,
) -> list[str]:
    current = _now(now)
    profile_ids = select(Profile.id).where(Profile.user_id == user_id)
    rows = list(
        session.scalars(
            select(ContextReceipt).where(
                ContextReceipt.profile_id.in_(profile_ids),
                ContextReceipt.status.in_(
                    [ContextReceiptStatus.STAGED.value, ContextReceiptStatus.CLAIMED.value]
                ),
            )
        )
    )
    for row in rows:
        _expire_or_revoke_row(
            session,
            row,
            status=ContextReceiptStatus.EXPIRED.value,
            reason=reason,
            now=current,
        )
    return [row.id for row in rows]


def expire_receipts_for_session_family(
    session: Session,
    *,
    family_id: str,
    now: datetime | None = None,
) -> list[str]:
    current = _now(now)
    rows = list(
        session.scalars(
            select(ContextReceipt).where(
                ContextReceipt.status == ContextReceiptStatus.CLAIMED.value,
                ContextReceipt.claim_mac_version.is_not(None),
            )
        )
    )
    if not rows:
        return []
    versions = {str(row.claim_mac_version) for row in rows if row.claim_mac_version}
    hashes_by_version: dict[str, str] = {}
    unreadable: set[str] = set()
    for version in sorted(versions):
        try:
            hashes_by_version[version] = stage_domain_mac_for_version(
                STAGE_SESSION_FAMILY_DOMAIN, family_id, version
            )
        except EvidenceUnavailable:
            unreadable.add(version)
    matching: list[ContextReceipt] = []
    for row in rows:
        version = str(row.claim_mac_version or "")
        if version in unreadable or (
            version in hashes_by_version and row.claim_session_hash == hashes_by_version[version]
        ):
            matching.append(row)
    for row in matching:
        _expire_or_revoke_row(
            session,
            row,
            status=ContextReceiptStatus.EXPIRED.value,
            reason=ContextReceiptReason.SESSION_ENDED,
            now=current,
        )
    return [row.id for row in matching]


def expire_receipts_for_revoked_others(
    session: Session,
    *,
    user_id: str,
    caller_identity: SessionIdentity | None,
    now: datetime | None = None,
) -> list[str]:
    current = _now(now)
    profile_ids = select(Profile.id).where(Profile.user_id == user_id)
    rows = list(
        session.scalars(
            select(ContextReceipt).where(
                ContextReceipt.profile_id.in_(profile_ids),
                ContextReceipt.status.in_(
                    [ContextReceiptStatus.STAGED.value, ContextReceiptStatus.CLAIMED.value]
                ),
            )
        )
    )
    claimed_versions = {
        str(row.claim_mac_version)
        for row in rows
        if row.status == ContextReceiptStatus.CLAIMED.value and row.claim_mac_version
    }
    keep_keys: set[tuple[str, str]] = set()
    unreadable_versions: set[str] = set()
    if caller_identity is not None and claimed_versions:
        for version in sorted(claimed_versions):
            try:
                digest = stage_domain_mac_for_version(
                    caller_identity.domain, caller_identity.value, version
                )
            except EvidenceUnavailable:
                unreadable_versions.add(version)
                continue
            keep_keys.add((version, digest))
    expired: list[str] = []
    for row in rows:
        version = str(row.claim_mac_version or "")
        if (
            row.status == ContextReceiptStatus.CLAIMED.value
            and version not in unreadable_versions
            and row.claim_session_hash is not None
            and (version, row.claim_session_hash) in keep_keys
        ):
            continue
        _expire_or_revoke_row(
            session,
            row,
            status=ContextReceiptStatus.EXPIRED.value,
            reason=ContextReceiptReason.SESSION_ENDED,
            now=current,
        )
        expired.append(row.id)
    return expired


def _encode_cursor(row: ContextReceipt) -> str:
    raw = json.dumps(
        {"created_at": _as_utc(row.created_at).isoformat(), "id": row.id},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    if not isinstance(cursor, str) or not cursor or len(cursor) > CURSOR_MAX_CHARS:
        raise StageActionError("validation_error", 422, "invalid cursor")
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError
        raw_created = data.get("created_at")
        raw_id = data.get("id")
        if not isinstance(raw_created, str) or not isinstance(raw_id, str):
            raise ValueError
        moment = datetime.fromisoformat(raw_created)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        pid = _canonical_uuid(raw_id)
        if pid is None:
            raise ValueError
        return moment.astimezone(UTC), pid
    except (ValueError, TypeError, binascii.Error, UnicodeDecodeError):
        raise StageActionError("validation_error", 422, "invalid cursor") from None


def list_receipts(
    session: Session,
    *,
    profile_id: str,
    status: str | None = None,
    limit: int = DEFAULT_LIST_LIMIT,
    cursor: str | None = None,
    now: datetime | None = None,
    stage_store: Any = None,
) -> tuple[list[ContextReceipt], str | None]:
    current = _now(now)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > MAX_LIST_LIMIT:
        raise StageActionError("validation_error", 422, "invalid limit")
    status_filter = status or "pending"
    status_clause: Any = None
    if status_filter == "pending":
        status_clause = ContextReceipt.status.in_(
            [ContextReceiptStatus.STAGED.value, ContextReceiptStatus.CLAIMED.value]
        )
    elif status_filter == "all":
        status_clause = None
    else:
        try:
            parsed_status = ContextReceiptStatus(status_filter)
        except ValueError as error:
            raise StageActionError("validation_error", 422, "invalid status") from error
        status_clause = ContextReceipt.status == parsed_status.value
    expire_due_receipts_for_profile(
        session,
        profile_id=profile_id,
        now=current,
        stage_store=stage_store,
    )
    statement = select(ContextReceipt).where(ContextReceipt.profile_id == profile_id)
    if status_clause is not None:
        statement = statement.where(status_clause)
    if cursor:
        moment, last_id = _decode_cursor(cursor)
        statement = statement.where(
            or_(
                ContextReceipt.created_at < moment,
                and_(ContextReceipt.created_at == moment, ContextReceipt.id < last_id),
            )
        )
    statement = statement.order_by(
        ContextReceipt.created_at.desc(), ContextReceipt.id.desc()
    ).limit(limit + 1)
    rows = list(session.scalars(statement))
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = _encode_cursor(rows[-1]) if has_more and rows else None
    return rows, next_cursor


def get_receipt(
    session: Session,
    *,
    profile_id: str,
    receipt_id: str,
    now: datetime | None = None,
    stage_store: Any = None,
) -> ContextReceipt:
    current = _now(now)
    expire_due_receipts_for_profile(
        session,
        profile_id=profile_id,
        now=current,
        stage_store=stage_store,
    )
    return _fetch_owned_receipt(session, profile_id=profile_id, receipt_id=receipt_id)


def _get_payload_for_row(
    session: Session, row: ContextReceipt, *, store: Any, now: datetime
) -> StagePayload | None:
    del session
    if store is None:
        return None
    getter = getattr(store, "get", None)
    if not callable(getter):
        return None
    try:
        payload = getter(row.id, now=now)
    except Exception:
        return None
    if not isinstance(payload, StagePayload):
        return None
    if (
        payload.receipt_id != row.id
        or payload.profile_id != row.profile_id
        or payload.binding_id != row.binding_id
        or payload.binding_epoch != row.binding_epoch
    ):
        return None
    return payload


def claim_receipt(
    session: Session,
    *,
    profile_id: str,
    receipt_id: str,
    claim_nonce: str,
    identity: SessionIdentity,
    snapshot: Any,
    stage_store: Any,
    now: datetime | None = None,
) -> dict[str, Any]:
    current = _now(now)
    _validate_claim_nonce(claim_nonce)
    _acquire_receipt_write_lock(session)
    _require_effective_flag(session, snapshot)
    row = _fetch_owned_receipt(
        session, profile_id=profile_id, receipt_id=receipt_id, for_update=True
    )
    if row.status in {
        ContextReceiptStatus.EXPIRED.value,
        ContextReceiptStatus.REVOKED.value,
    }:
        code = (
            "receipt_revoked"
            if row.status == ContextReceiptStatus.REVOKED.value
            else "receipt_expired"
        )
        raise StageActionError(code, 410, "receipt unavailable")
    if row.status in {
        ContextReceiptStatus.CONSUMED.value,
        ContextReceiptStatus.DISCARDED.value,
    }:
        raise StageActionError("receipt_conflict", 409, "receipt already decided")
    _check_and_apply_binding_state(session, row, now=current, store=stage_store)
    if _as_utc(row.expires_at) <= current:
        _expire_or_revoke_row(
            session,
            row,
            status=ContextReceiptStatus.EXPIRED.value,
            reason=ContextReceiptReason.TTL_EXPIRED,
            now=current,
        )
        session.commit()
        _clear_store_payload(stage_store, row.id)
        raise StageActionError("receipt_expired", 410, "receipt expired")
    payload = _get_payload_for_row(session, row, store=stage_store, now=current)
    if payload is None:
        _expire_or_revoke_row(
            session,
            row,
            status=ContextReceiptStatus.EXPIRED.value,
            reason=ContextReceiptReason.PAYLOAD_UNAVAILABLE,
            now=current,
        )
        session.commit()
        _clear_store_payload(stage_store, row.id)
        raise StageActionError("receipt_unavailable", 410, "receipt unavailable")
    if row.status == ContextReceiptStatus.CLAIMED.value:
        session_ok = _verify_stored_hash(identity, row.claim_session_hash, row.claim_mac_version)
        nonce_ok = _verify_stored_nonce(claim_nonce, row.claim_nonce_hash, row.claim_mac_version)
        if not (session_ok and nonce_ok):
            raise StageActionError("receipt_already_claimed", 409, "receipt already claimed")
        return _preview(row, payload)
    if row.status != ContextReceiptStatus.STAGED.value:
        raise StageActionError("receipt_conflict", 409, "receipt conflict")
    try:
        session_hash, session_version = identity.hash_current()
        nonce_hash, nonce_version = _hash_for_current(claim_nonce)
    except EvidenceUnavailable as error:
        raise StageActionError("stage_unavailable", 503, "stage_unavailable") from error
    if session_version != nonce_version:
        raise StageActionError("stage_unavailable", 503, "stage_unavailable")
    claim_version = session_version
    result = session.execute(
        update(ContextReceipt)
        .where(
            ContextReceipt.id == row.id,
            ContextReceipt.profile_id == row.profile_id,
            ContextReceipt.status == ContextReceiptStatus.STAGED.value,
        )
        .values(
            status=ContextReceiptStatus.CLAIMED.value,
            claimed_at=current,
            claim_nonce_hash=nonce_hash,
            claim_session_hash=session_hash,
            claim_mac_version=claim_version,
            updated_at=current,
        )
    )
    if int(getattr(result, "rowcount", 0) or 0) != 1:
        session.rollback()
        raise StageActionError("receipt_already_claimed", 409, "receipt already claimed")
    claimer = getattr(stage_store, "claim", None)
    if callable(claimer):
        try:
            indexed = bool(
                claimer(
                    row.id,
                    claim_mac_version=claim_version,
                    session_hash=session_hash,
                )
            )
        except Exception:
            indexed = False
        if not indexed:
            session.rollback()
            release = getattr(stage_store, "release_claim", None)
            if callable(release):
                release(
                    row.id,
                    claim_mac_version=claim_version,
                    session_hash=session_hash,
                )
            raise StageActionError("receipt_unavailable", 410, "receipt unavailable")
    try:
        session.commit()
    except SQLAlchemyError as error:
        release = getattr(stage_store, "release_claim", None)
        if callable(release):
            release(
                row.id,
                claim_mac_version=claim_version,
                session_hash=session_hash,
            )
        session.rollback()
        raise StageActionError("stage_unavailable", 503, "stage_unavailable") from error
    session.refresh(row)
    return _preview(row, payload)


def _external_locator(payload: StagePayload) -> dict[str, Any] | None:
    locator = payload.selection.get("locator")
    if not isinstance(locator, dict):
        return None
    external: dict[str, Any] = {
        "coordinate_space": EXTERNAL_COORDINATE_SPACE,
        "line_start": int(locator["start"][0]),
        "column_start": int(locator["start"][1]),
        "line_end": int(locator["end"][0]),
        "column_end": int(locator["end"][1]),
        "revision": str(locator["revision"]),
    }
    if payload.selection.get("kind") == StageSelectionKind.CELL.value and locator.get("unit_id"):
        external["unit_key"] = str(locator["unit_id"])
    return external


def _validate_retention(retention: Any) -> str:
    try:
        return ContextReceiptRetention(str(retention)).value
    except ValueError as error:
        raise StageActionError("validation_error", 422, "invalid retention") from error


def consume_receipt(
    session: Session,
    *,
    profile_id: str,
    receipt_id: str,
    claim_nonce: str,
    retention: str,
    identity: SessionIdentity,
    snapshot: Any,
    stage_store: Any,
    now: datetime | None = None,
) -> dict[str, Any]:
    current = _now(now)
    _validate_claim_nonce(claim_nonce)
    parsed_retention = _validate_retention(retention)
    _acquire_receipt_write_lock(session)
    _require_effective_flag(session, snapshot)
    row = _fetch_owned_receipt(
        session, profile_id=profile_id, receipt_id=receipt_id, for_update=True
    )
    if row.status == ContextReceiptStatus.CONSUMED.value:
        if not (
            _verify_stored_hash(identity, row.claim_session_hash, row.claim_mac_version)
            and _verify_stored_nonce(claim_nonce, row.claim_nonce_hash, row.claim_mac_version)
        ):
            raise StageActionError("receipt_conflict", 409, "receipt conflict")
        if row.retention != parsed_retention:
            raise StageActionError("receipt_conflict", 409, "receipt conflict")
        return {
            "receipt_id": row.id,
            "status": ContextReceiptStatus.CONSUMED.value,
            "result_evidence_id": row.result_evidence_id,
            "retention": row.retention,
        }
    if row.status == ContextReceiptStatus.DISCARDED.value:
        raise StageActionError("receipt_conflict", 409, "receipt conflict")
    if row.status == ContextReceiptStatus.EXPIRED.value:
        raise StageActionError("receipt_expired", 410, "receipt expired")
    if row.status == ContextReceiptStatus.REVOKED.value:
        raise StageActionError("receipt_revoked", 410, "receipt revoked")
    if row.status != ContextReceiptStatus.CLAIMED.value:
        raise StageActionError("receipt_conflict", 409, "receipt is not claimed")
    _check_and_apply_binding_state(session, row, now=current, store=stage_store)
    if _as_utc(row.expires_at) <= current:
        _expire_or_revoke_row(
            session,
            row,
            status=ContextReceiptStatus.EXPIRED.value,
            reason=ContextReceiptReason.TTL_EXPIRED,
            now=current,
        )
        session.commit()
        _clear_store_payload(stage_store, row.id)
        raise StageActionError("receipt_expired", 410, "receipt expired")
    if not (
        _verify_stored_hash(identity, row.claim_session_hash, row.claim_mac_version)
        and _verify_stored_nonce(claim_nonce, row.claim_nonce_hash, row.claim_mac_version)
    ):
        raise StageActionError("receipt_conflict", 409, "receipt conflict")
    payload = _get_payload_for_row(session, row, store=stage_store, now=current)
    if payload is None:
        _expire_or_revoke_row(
            session,
            row,
            status=ContextReceiptStatus.EXPIRED.value,
            reason=ContextReceiptReason.PAYLOAD_UNAVAILABLE,
            now=current,
        )
        session.commit()
        _clear_store_payload(stage_store, row.id)
        raise StageActionError("receipt_unavailable", 410, "receipt unavailable")
    selection_text = payload.selection.get("text")
    if not isinstance(selection_text, str):
        raise StageActionError("receipt_unavailable", 410, "receipt unavailable")
    try:
        validate_evidence_text(selection_text)
    except EvidenceError as error:
        raise StageActionError("receipt_unavailable", 410, "receipt unavailable") from error
    label = payload.selection.get("label")
    safe_label = label if isinstance(label, str) and label.strip() else DEFAULT_STAGED_LABEL
    quote: str | None = None
    quote_mac: str | None = None
    mac_key_version: str | None = None
    locator: dict[str, Any] | None = None
    if parsed_retention == ContextReceiptRetention.EXCERPT.value:
        quote = selection_text
        try:
            quote_mac, mac_key_version = quote_mac_for_text(selection_text)
        except EvidenceUnavailable as error:
            raise StageActionError("stage_unavailable", 503, "stage_unavailable") from error
        except EvidenceError as error:
            raise StageActionError("receipt_unavailable", 410, "receipt unavailable") from error
        locator = _external_locator(payload)
    elif parsed_retention == ContextReceiptRetention.REFERENCE_ONLY.value:
        locator = _external_locator(payload)
    else:
        locator = None
    evidence = StudyEvidence(
        profile_id=row.profile_id,
        evidence_kind=EvidenceKind.RECEIPT.value,
        format_id=None,
        safe_label=safe_label,
        retention=EvidenceRetention(parsed_retention).value,
        quote=quote,
        quote_mac=quote_mac,
        mac_key_version=mac_key_version,
        locator_schema_version=LOCATOR_SCHEMA_VERSION_EXTERNAL,
        locator=locator,
        verification_state=VerificationState.UNVERIFIED.value,
        created_via=EvidenceCreatedVia.EXTERNAL_HARNESS.value,
        client_binding_id=row.binding_id,
        created_at=current,
    )
    try:
        session.add(evidence)
        session.flush()
        result = session.execute(
            update(ContextReceipt)
            .where(
                ContextReceipt.id == row.id,
                ContextReceipt.profile_id == row.profile_id,
                ContextReceipt.status == ContextReceiptStatus.CLAIMED.value,
            )
            .values(
                status=ContextReceiptStatus.CONSUMED.value,
                retention=parsed_retention,
                result_evidence_id=evidence.id,
                decided_at=current,
                purge_after=_next_midnight(current),
                updated_at=current,
            )
        )
        if int(getattr(result, "rowcount", 0) or 0) != 1:
            session.rollback()
            raise StageActionError("receipt_conflict", 409, "receipt conflict")
        session.commit()
    except StageActionError:
        raise
    except SQLAlchemyError as error:
        session.rollback()
        raise StageActionError("stage_unavailable", 503, "stage_unavailable") from error
    _clear_store_payload(stage_store, row.id)
    session.refresh(row)
    return {
        "receipt_id": row.id,
        "status": ContextReceiptStatus.CONSUMED.value,
        "result_evidence_id": row.result_evidence_id,
        "retention": row.retention,
    }


def discard_receipt(
    session: Session,
    *,
    profile_id: str,
    receipt_id: str,
    identity: SessionIdentity,
    snapshot: Any,
    stage_store: Any,
    now: datetime | None = None,
) -> dict[str, Any]:
    current = _now(now)
    _acquire_receipt_write_lock(session)
    _require_effective_flag(session, snapshot)
    row = _fetch_owned_receipt(
        session, profile_id=profile_id, receipt_id=receipt_id, for_update=True
    )
    if row.status == ContextReceiptStatus.DISCARDED.value:
        _clear_store_payload(stage_store, row.id)
        return {"receipt_id": row.id, "status": ContextReceiptStatus.DISCARDED.value}
    if row.status == ContextReceiptStatus.CONSUMED.value:
        raise StageActionError("receipt_conflict", 409, "receipt already consumed")
    if row.status == ContextReceiptStatus.EXPIRED.value:
        raise StageActionError("receipt_expired", 410, "receipt expired")
    if row.status == ContextReceiptStatus.REVOKED.value:
        raise StageActionError("receipt_revoked", 410, "receipt revoked")
    if row.status == ContextReceiptStatus.CLAIMED.value and not _verify_stored_hash(
        identity, row.claim_session_hash, row.claim_mac_version
    ):
        raise StageActionError("receipt_conflict", 409, "receipt claimed by another session")
    result = session.execute(
        update(ContextReceipt)
        .where(
            ContextReceipt.id == row.id,
            ContextReceipt.profile_id == row.profile_id,
            ContextReceipt.status.in_(
                [ContextReceiptStatus.STAGED.value, ContextReceiptStatus.CLAIMED.value]
            ),
        )
        .values(
            status=ContextReceiptStatus.DISCARDED.value,
            decided_at=current,
            purge_after=_next_midnight(current),
            updated_at=current,
        )
    )
    if int(getattr(result, "rowcount", 0) or 0) != 1:
        session.rollback()
        raise StageActionError("receipt_conflict", 409, "receipt conflict")
    try:
        session.commit()
    except SQLAlchemyError as error:
        session.rollback()
        raise StageActionError("stage_unavailable", 503, "stage_unavailable") from error
    _clear_store_payload(stage_store, row.id)
    return {"receipt_id": row.id, "status": ContextReceiptStatus.DISCARDED.value}


def run_stage_receipt_sweep(
    session_factory: sessionmaker[Session],
    *,
    stage_store: Any = None,
    now: datetime | None = None,
    batch_size: int = STAGE_SWEEP_BATCH_SIZE,
    max_batches: int = STAGE_SWEEP_MAX_BATCHES,
    deadline_seconds: float = STAGE_SWEEP_DEADLINE_SECONDS,
) -> int:
    """Bounded maintenance sweep: expire due staged/claimed rows and purge tombstones."""
    current = _now(now)
    deadline = time.monotonic() + max(0.1, float(deadline_seconds))
    processed = 0
    batches = 0
    while batches < max_batches and time.monotonic() < deadline:
        cleared_ids: list[str] = []
        with session_factory() as session:
            rows = list(
                session.scalars(
                    select(ContextReceipt)
                    .where(
                        ContextReceipt.status.in_(
                            [
                                ContextReceiptStatus.STAGED.value,
                                ContextReceiptStatus.CLAIMED.value,
                            ]
                        )
                    )
                    .order_by(ContextReceipt.purge_after, ContextReceipt.id)
                    .limit(batch_size)
                )
            )
            changed = 0
            for row in rows:
                reason: ContextReceiptReason | None = None
                if _as_utc(row.expires_at) <= current:
                    reason = ContextReceiptReason.TTL_EXPIRED
                elif stage_store is not None:
                    has_payload = getattr(stage_store, "has_payload", None)
                    if callable(has_payload) and not has_payload(row.id, now=current):
                        reason = ContextReceiptReason.PAYLOAD_UNAVAILABLE
                if reason is not None:
                    _expire_or_revoke_row(
                        session,
                        row,
                        status=ContextReceiptStatus.EXPIRED.value,
                        reason=reason,
                        now=current,
                    )
                    cleared_ids.append(row.id)
                    changed += 1
            if changed:
                session.commit()
            else:
                session.rollback()
            processed += changed
        if stage_store is not None and cleared_ids:
            clear_many = getattr(stage_store, "clear_many", None)
            if callable(clear_many):
                try:
                    clear_many(cleared_ids)
                except Exception:
                    logger.warning("stage_payload_clear_failed")
        batches += 1
        if batches >= max_batches or time.monotonic() >= deadline:
            break
        with session_factory() as session:
            due = list(
                session.scalars(
                    select(ContextReceipt.id)
                    .where(ContextReceipt.purge_after <= current)
                    .order_by(ContextReceipt.purge_after, ContextReceipt.id)
                    .limit(batch_size)
                )
            )
            if due:
                session.execute(delete(ContextReceipt).where(ContextReceipt.id.in_(due)))
                session.commit()
                processed += len(due)
            else:
                session.rollback()
                break
    return processed


__all__ = [
    "CURSOR_MAX_CHARS",
    "DEFAULT_LIST_LIMIT",
    "DEFAULT_STAGED_LABEL",
    "MAX_LIST_LIMIT",
    "STAGE_TOOL_NAME",
    "SessionIdentity",
    "StageActionError",
    "StageSelectionInput",
    "canonical_stage_request_bytes",
    "claim_path",
    "claim_receipt",
    "consume_receipt",
    "discard_receipt",
    "execute_stage_selection",
    "expire_due_receipts_for_profile",
    "expire_due_receipts_on_boot",
    "expire_receipts_for_revoked_others",
    "expire_receipts_for_session_family",
    "expire_receipts_for_user",
    "get_receipt",
    "list_receipts",
    "resolve_claim_session_identity",
    "run_stage_receipt_sweep",
    "serialize_receipt_metadata",
    "validate_stage_selection_input",
]
