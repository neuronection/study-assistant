"""Bounded source revision reads, lazy projection and slice serving."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import inspect
import json
import re
import threading
import time
from collections import OrderedDict
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...core.config import Settings, get_settings
from ...core.vocab import (
    SourceFormat,
    SourceProjectionStatus,
    SourceUnitKind,
)
from ...domain.models import Blob, Material, SourceRevision, SourceUnit
from ...storage.blobs import BlobStore
from .detect import source_format_enabled, source_format_for_material
from .errors import (
    InvalidCursor,
    InvalidLimit,
    InvalidSourceRange,
    MaterialNotFound,
    ProjectionBusy,
    SourceFeatureDisabled,
    SourceNotFound,
    SourceProjectionCancelled,
    SourceRefusal,
    SourceRefused,
)
from .limits import (
    SOURCE_MAX_CODE_FILE_BYTES,
    SOURCE_MAX_LINE_INDEX_ENTRIES,
    SOURCE_MAX_NOTEBOOK_CELLS,
    SOURCE_MAX_NOTEBOOK_FILE_BYTES,
    SOURCE_MAX_PROJECTED_BYTES,
    SOURCE_PROJECTION_MAX_CONCURRENCY,
    SOURCE_PROJECTION_PER_PROFILE_CONCURRENCY,
    SOURCE_UNIT_PAGE_DEFAULT,
    SOURCE_UNIT_PAGE_MAX,
    SOURCE_UNIT_SLICE_DEFAULT_BYTES,
    SOURCE_UNIT_SLICE_MAX_BYTES,
)
from .locate import compute_line_starts, slice_bytes, source_locator
from .registry import projector_for
from .revisions import ensure_current_revision


class _ProjectionGate:
    def __init__(self, max_global: int, max_per_profile: int) -> None:
        self._max_global = max_global
        self._max_per_profile = max_per_profile
        self._condition = threading.Condition()
        self._active = 0
        self._profiles: set[str] = set()

    def _available(self, profile_id: str) -> bool:
        return self._active < self._max_global and profile_id not in self._profiles

    def _take(self, profile_id: str) -> None:
        self._active += 1
        self._profiles.add(profile_id)

    def try_acquire(self, profile_id: str) -> bool:
        with self._condition:
            if not self._available(profile_id):
                return False
            self._take(profile_id)
            return True

    def acquire(self, profile_id: str, *, timeout: float | None = None) -> bool:
        deadline = None if timeout is None else time.monotonic() + max(0.0, timeout)
        with self._condition:
            while True:
                if self._available(profile_id):
                    self._take(profile_id)
                    return True
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return False
                    self._condition.wait(timeout=min(0.1, remaining))
                else:
                    self._condition.wait(timeout=0.1)

    def release(self, profile_id: str) -> None:
        with self._condition:
            self._active = max(0, self._active - 1)
            self._profiles.discard(profile_id)
            self._condition.notify_all()


_PROJECTION_GATE = _ProjectionGate(
    max_global=SOURCE_PROJECTION_MAX_CONCURRENCY,
    max_per_profile=SOURCE_PROJECTION_PER_PROFILE_CONCURRENCY,
)

_EXPECTED_UNIT_COUNTS: OrderedDict[tuple[str, str, str], int] = OrderedDict()
_EXPECTED_UNIT_COUNTS_LOCK = threading.Lock()
_EXPECTED_UNIT_COUNTS_MAX = 4096


def acquire_projection(profile_id: str, *, timeout: float | None = None) -> bool:
    return _PROJECTION_GATE.acquire(profile_id, timeout=timeout)


def release_projection(profile_id: str) -> None:
    _PROJECTION_GATE.release(profile_id)


def _expected_key(
    revision_id: str, revision_key: str, projector_version: str
) -> tuple[str, str, str]:
    return (revision_id, revision_key, projector_version)


def record_expected_unit_count(
    *,
    revision_id: str,
    revision_key: str,
    projector_version: str,
    count: int,
) -> None:
    if count < 0:
        return
    key = _expected_key(revision_id, revision_key, projector_version)
    with _EXPECTED_UNIT_COUNTS_LOCK:
        _EXPECTED_UNIT_COUNTS[key] = count
        _EXPECTED_UNIT_COUNTS.move_to_end(key)
        while len(_EXPECTED_UNIT_COUNTS) > _EXPECTED_UNIT_COUNTS_MAX:
            _EXPECTED_UNIT_COUNTS.popitem(last=False)


def expected_unit_count(revision: SourceRevision) -> int | None:
    key = _expected_key(
        str(revision.id), str(revision.revision_key), str(revision.projector_version)
    )
    with _EXPECTED_UNIT_COUNTS_LOCK:
        value = _EXPECTED_UNIT_COUNTS.get(key)
        if value is not None:
            _EXPECTED_UNIT_COUNTS.move_to_end(key)
        return value


def discard_expected_unit_count(
    *,
    revision_id: str,
    revision_key: str,
    projector_version: str,
) -> None:
    key = _expected_key(revision_id, revision_key, projector_version)
    with _EXPECTED_UNIT_COUNTS_LOCK:
        _EXPECTED_UNIT_COUNTS.pop(key, None)


def reset_expected_unit_counts() -> None:
    with _EXPECTED_UNIT_COUNTS_LOCK:
        _EXPECTED_UNIT_COUNTS.clear()


def reset_projection_gate() -> None:
    global _PROJECTION_GATE
    _PROJECTION_GATE = _ProjectionGate(
        max_global=SOURCE_PROJECTION_MAX_CONCURRENCY,
        max_per_profile=SOURCE_PROJECTION_PER_PROFILE_CONCURRENCY,
    )
    reset_expected_unit_counts()


@dataclass(frozen=True)
class SourceCapabilities:
    read_only: bool
    selection: bool
    outputs_hidden: bool
    symbols: bool


@dataclass(frozen=True)
class SourceUnitView:
    unit_key: str
    ordinal: int
    kind: str
    bytes: int
    line_count: int
    unit_kind: str


@dataclass(frozen=True)
class SourceSummary:
    material_id: str
    revision_id: str
    revision_key: str
    format_id: str
    projector_version: str
    projection_status: str
    refusal_code: str | None
    truncated: bool
    capabilities: SourceCapabilities
    units: list[SourceUnitView]
    next_cursor: str | None


@dataclass(frozen=True)
class SourceSlice:
    revision_id: str
    revision_key: str
    unit_key: str
    start_byte: int
    end_byte: int
    unit_byte_length: int
    eof: bool
    text: str
    locator: dict[str, Any] | None


def _validated_uuid_str(raw: str) -> str | None:
    try:
        return str(UUID(raw))
    except (AttributeError, TypeError, ValueError):
        return None


def resolve_owned_source_material(
    session: Session,
    *,
    profile_id: str,
    material_id: str,
) -> Material:
    normalized = _validated_uuid_str(material_id)
    if normalized is None:
        raise MaterialNotFound()
    material = session.get(Material, normalized)
    if material is None or material.profile_id != profile_id:
        raise MaterialNotFound()
    if source_format_for_material(material) is None or material.blob_sha is None:
        raise SourceNotFound()
    return material


def unit_integrity_valid(unit: SourceUnit) -> bool:
    if not unit.unit_key or unit.ordinal < 0:
        return False
    if unit.kind not in SourceUnitKind.values():
        return False
    try:
        data = unit.text.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        return False
    if len(data) != unit.byte_length:
        return False
    if hashlib.sha256(data).hexdigest() != unit.source_digest:
        return False
    try:
        starts = compute_line_starts(unit.text)
    except ValueError:
        return False
    if len(starts) > SOURCE_MAX_LINE_INDEX_ENTRIES:
        return False
    if list(unit.line_starts or []) != starts:
        return False
    return unit.line_count == len(starts)


def _notebook_declared_count(units: list[SourceUnit]) -> tuple[bool, int | None]:
    declared: list[int | None] = []
    for unit in units:
        enrichment = unit.enrichment
        value: int | None = None
        if isinstance(enrichment, dict):
            raw = enrichment.get("cell_count")
            if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
                value = raw
            elif "cell_count" in enrichment:
                return False, None
        declared.append(value)
    present = [value for value in declared if value is not None]
    if not present:
        return True, None
    if len(present) != len(declared) or len(set(present)) != 1:
        return False, None
    return True, present[0]


_NOTEBOOK_UNIT_KEY = re.compile(r"^cell-(\d{4})$")


def notebook_unit_ordinal(unit_key: str) -> int | None:
    match = _NOTEBOOK_UNIT_KEY.match(unit_key)
    if match is None:
        return None
    ordinal = int(match.group(1))
    if ordinal >= SOURCE_MAX_NOTEBOOK_CELLS:
        return None
    return ordinal


def notebook_known_cell_count(
    revision: SourceRevision,
    units: list[SourceUnit],
) -> int | None:
    declared_ok, declared = _notebook_declared_count(units)
    if declared_ok and declared is not None:
        return declared
    return expected_unit_count(revision)


def _units_are_valid(
    revision: SourceRevision,
    units: list[SourceUnit],
    expected_count: int | None = None,
) -> bool:
    if revision.format_id == SourceFormat.CODE.value:
        if len(units) != 1:
            return False
        unit = units[0]
        if unit.unit_key != "code" or unit.ordinal != 0 or unit.kind != SourceUnitKind.CODE.value:
            return False
        return unit_integrity_valid(unit)
    if revision.format_id == SourceFormat.NOTEBOOK.value:
        if not units:
            return expected_count == 0
        allowed_kinds = {
            SourceUnitKind.NOTEBOOK_CODE.value,
            SourceUnitKind.NOTEBOOK_MARKDOWN.value,
            SourceUnitKind.NOTEBOOK_RAW.value,
        }
        for expected, unit in enumerate(units):
            if (
                unit.ordinal != expected
                or unit.unit_key != f"cell-{expected:04d}"
                or unit.kind not in allowed_kinds
            ):
                return False
        declared_ok, declared_count = _notebook_declared_count(units)
        if not declared_ok:
            return False
        if declared_count is not None and len(units) != declared_count:
            return False
        if expected_count is not None:
            if expected_count < 0 or len(units) != expected_count:
                return False
            if declared_count is not None and declared_count != expected_count:
                return False
        return all(unit_integrity_valid(unit) for unit in units)
    return bool(units) and all(unit_integrity_valid(unit) for unit in units)


def _projector_call(
    projector: Any,
    data: bytes,
    filename: str,
    cancel_event: threading.Event | None,
) -> list[Any]:
    if cancel_event is not None:
        try:
            parameters = inspect.signature(projector).parameters
        except (TypeError, ValueError):
            parameters = None
        if parameters is not None:
            accepts_cancel = "cancel_event" in parameters or any(
                parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
            )
            if accepts_cancel:
                return cast(
                    list[Any],
                    projector(data, filename=filename, cancel_event=cancel_event),
                )
    return cast(list[Any], projector(data, filename=filename))


def _encode_cursor(revision_id: str, after_ordinal: int) -> str:
    payload = json.dumps(
        {"r": revision_id, "a": after_ordinal},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str) -> tuple[str, int]:
    if not isinstance(cursor, str) or not cursor or len(cursor) > 512:
        raise InvalidCursor()
    padding = "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(cursor + padding)
        decoded = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        raise InvalidCursor() from None
    if not isinstance(decoded, dict) or set(decoded) != {"r", "a"}:
        raise InvalidCursor()
    revision_id = decoded.get("r")
    after = decoded.get("a")
    if not isinstance(revision_id, str) or not revision_id:
        raise InvalidCursor()
    if isinstance(after, bool) or not isinstance(after, int) or after < 0:
        raise InvalidCursor()
    return revision_id, after


def _file_cap(format_id: str) -> int:
    if format_id == SourceFormat.NOTEBOOK.value:
        return SOURCE_MAX_NOTEBOOK_FILE_BYTES
    return SOURCE_MAX_CODE_FILE_BYTES


class SourceService:
    def __init__(
        self,
        session: Session,
        blobs: BlobStore | None,
        *,
        settings: Settings | None = None,
    ) -> None:
        self._session = session
        self._blobs = blobs
        self._settings = settings

    @property
    def settings(self) -> Settings:
        return self._settings or get_settings()

    def _units(self, revision: SourceRevision) -> list[SourceUnit]:
        return list(
            self._session.scalars(
                select(SourceUnit)
                .where(SourceUnit.revision_id == revision.id)
                .order_by(SourceUnit.ordinal, SourceUnit.unit_key)
            )
        )

    # -- projection ---------------------------------------------------------

    async def _persist_projection(
        self,
        material: Material,
        revision: SourceRevision,
        *,
        force: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> None:
        revision_id = str(revision.id)
        revision_key = str(revision.revision_key)
        material_id = str(revision.material_id)
        profile_id = str(revision.profile_id)
        format_id = revision.format_id
        projector_version = revision.projector_version
        blob_sha = revision.original_blob_sha or material.blob_sha
        material_blob_sha = material.blob_sha
        material_file_size = material.file_size
        material_filename = material.filename
        known_sizes: list[int] = []
        if blob_sha is not None:
            blob = self._session.get(Blob, blob_sha)
            if blob is not None and blob.size is not None:
                known_sizes.append(int(blob.size))
            if material_blob_sha == blob_sha and material_file_size is not None:
                known_sizes.append(int(material_file_size))
        cap = _file_cap(format_id)
        projector = projector_for(format_id, projector_version)

        # End the metadata/pending-revision transaction before any untrusted
        # blob read or projector CPU work; the persistence phase opens a fresh
        # transaction after the untrusted work finishes. The session factory
        # disables expire_on_commit, so explicitly expire the identity map and
        # re-read live state with populate_existing below.
        self._session.commit()
        self._session.expire_all()

        refusal: str | None = None
        projected: list[Any] = []
        if projector is None or format_id not in SourceFormat.values():
            refusal = "unsupported_format"
        elif any(size > cap for size in known_sizes):
            refusal = "file_too_large"
        elif blob_sha is None:
            refusal = "projection_failed"
        else:
            data = await asyncio.to_thread(self._blobs.get, blob_sha) if self._blobs else None
            if cancel_event is not None and cancel_event.is_set():
                raise SourceProjectionCancelled()
            if data is None:
                refusal = "projection_failed"
            elif len(data) > cap:
                refusal = "file_too_large"
            else:
                try:
                    projected = await asyncio.to_thread(
                        _projector_call,
                        projector,
                        data,
                        material_filename,
                        cancel_event,
                    )
                except SourceProjectionCancelled:
                    raise
                except SourceRefusal as error:
                    refusal = error.refusal_code
                except Exception:
                    refusal = "projection_failed"

        if refusal is None:
            total = sum(int(unit.byte_length) for unit in projected)
            if total > SOURCE_MAX_PROJECTED_BYTES:
                refusal = "projected_too_large"

        fresh_material = self._session.scalar(
            select(Material)
            .where(Material.id == material_id)
            .execution_options(populate_existing=True)
        )
        if fresh_material is None or fresh_material.profile_id != profile_id:
            self._session.rollback()
            raise SourceNotFound()
        fresh_revision = self._session.scalar(
            select(SourceRevision)
            .where(SourceRevision.id == revision_id)
            .execution_options(populate_existing=True)
        )
        if (
            fresh_revision is None
            or fresh_revision.profile_id != profile_id
            or fresh_revision.material_id != material_id
        ):
            self._session.rollback()
            raise SourceNotFound()
        if fresh_revision.projection_status == SourceProjectionStatus.REFUSED.value:
            discard_expected_unit_count(
                revision_id=revision_id,
                revision_key=revision_key,
                projector_version=projector_version,
            )
            self._session.commit()
            return
        if fresh_revision.projection_status == SourceProjectionStatus.READY.value and not force:
            current_units = self._units(fresh_revision)
            if _units_are_valid(
                fresh_revision,
                current_units,
                expected_unit_count(fresh_revision),
            ):
                self._session.commit()
                return
            for unit in current_units:
                self._session.expunge(unit)
        for obj in list(self._session.identity_map.values()):
            if isinstance(obj, SourceUnit):
                self._session.expunge(obj)
        try:
            with self._session.begin_nested():
                self._session.execute(
                    delete(SourceUnit)
                    .where(SourceUnit.revision_id == revision_id)
                    .execution_options(synchronize_session=False)
                )
                if refusal is not None:
                    fresh_revision.projection_status = SourceProjectionStatus.REFUSED.value
                    fresh_revision.refusal_code = refusal
                    fresh_revision.truncated = False
                else:
                    fresh_revision.projection_status = SourceProjectionStatus.READY.value
                    fresh_revision.refusal_code = None
                    fresh_revision.truncated = False
                    for unit in projected:
                        self._session.add(
                            SourceUnit(
                                revision_id=revision_id,
                                profile_id=profile_id,
                                unit_key=unit.unit_key,
                                ordinal=unit.ordinal,
                                kind=unit.kind,
                                text=unit.text,
                                byte_length=unit.byte_length,
                                source_digest=unit.source_digest,
                                line_starts=list(unit.line_starts),
                                line_count=unit.line_count,
                                enrichment=unit.enrichment,
                            )
                        )
                self._session.flush()
        except IntegrityError:
            self._session.rollback()
            current = self._session.get(SourceRevision, revision_id)
            if (
                current is not None
                and current.projection_status == SourceProjectionStatus.REFUSED.value
            ):
                discard_expected_unit_count(
                    revision_id=revision_id,
                    revision_key=revision_key,
                    projector_version=projector_version,
                )
                self._session.commit()
                return
            if (
                current is not None
                and current.projection_status == SourceProjectionStatus.READY.value
            ):
                current_units = self._units(current)
                if _units_are_valid(
                    current,
                    current_units,
                    expected_unit_count(current),
                ):
                    self._session.commit()
                    return
            raise ProjectionBusy() from None
        self._session.commit()
        if format_id == SourceFormat.NOTEBOOK.value:
            if refusal is not None:
                discard_expected_unit_count(
                    revision_id=revision_id,
                    revision_key=revision_key,
                    projector_version=projector_version,
                )
            else:
                record_expected_unit_count(
                    revision_id=revision_id,
                    revision_key=revision_key,
                    projector_version=projector_version,
                    count=len(projected),
                )

    async def _ensure_projected(
        self,
        material: Material,
        revision: SourceRevision,
        *,
        force: bool = False,
    ) -> None:
        if not force and revision.projection_status == SourceProjectionStatus.REFUSED.value:
            return
        if not force and revision.projection_status == SourceProjectionStatus.READY.value:
            units = self._units(revision)
            if _units_are_valid(revision, units, expected_unit_count(revision)):
                return
            for unit in units:
                self._session.expunge(unit)
        profile_id = str(revision.profile_id)
        if not _PROJECTION_GATE.try_acquire(profile_id):
            raise ProjectionBusy()
        cancel_event = threading.Event()
        task = asyncio.create_task(
            self._persist_projection(
                material,
                revision,
                force=force,
                cancel_event=cancel_event,
            )
        )
        try:
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancel_event.set()
                with suppress(BaseException):
                    await asyncio.shield(task)
                raise
        finally:
            _PROJECTION_GATE.release(profile_id)

    def ensure_projected_blocking(
        self,
        material: Material,
        revision: SourceRevision,
        *,
        force: bool = False,
    ) -> None:
        """Synchronous entry for sync route threads (no running event loop).

        Route handlers for preview, manual evidence, chat send and source
        anchors are sync functions executed in the threadpool, so they can
        drive the same bounded projection path with a private event loop.
        """
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(self._ensure_projected(material, revision, force=force))
            return
        raise RuntimeError("sync source projection cannot run inside an event loop")

    # -- reads --------------------------------------------------------------

    def _capabilities(self, material: Material, revision: SourceRevision) -> SourceCapabilities:
        is_notebook = revision.format_id == SourceFormat.NOTEBOOK.value
        is_python = (
            revision.format_id == SourceFormat.CODE.value
            and material.filename.lower().endswith(".py")
        )
        return SourceCapabilities(
            read_only=True,
            selection=True,
            outputs_hidden=is_notebook,
            symbols=is_python,
        )

    async def _current_revision(self, material: Material) -> SourceRevision:
        if material.profile_id is None:
            raise MaterialNotFound()
        format_id = source_format_for_material(material)
        if format_id is None:
            raise SourceNotFound()
        if not source_format_enabled(format_id, self.settings):
            raise SourceFeatureDisabled()
        revision = ensure_current_revision(self._session, material)
        if revision is None:
            raise SourceNotFound()
        await self._ensure_projected(material, revision)
        return revision

    async def get_source_summary(
        self,
        *,
        profile_id: str,
        material: Material,
        cursor: str | None = None,
        limit: int = SOURCE_UNIT_PAGE_DEFAULT,
    ) -> SourceSummary:
        if material.profile_id != profile_id:
            raise MaterialNotFound()
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not (1 <= limit <= SOURCE_UNIT_PAGE_MAX)
        ):
            raise InvalidLimit()
        after = -1
        cursor_revision_id: str | None = None
        if cursor is not None:
            cursor_revision_id, after = _decode_cursor(cursor)
        revision = await self._current_revision(material)
        if cursor is not None and cursor_revision_id != revision.id:
            raise InvalidCursor()
        units: list[SourceUnitView] = []
        next_cursor: str | None = None
        if revision.projection_status == SourceProjectionStatus.READY.value:
            rows = self._units(revision)
            page = [row for row in rows if row.ordinal > after][: limit + 1]
            has_more = len(page) > limit
            for row in page[:limit]:
                units.append(
                    SourceUnitView(
                        unit_key=row.unit_key,
                        ordinal=row.ordinal,
                        kind=row.kind,
                        bytes=row.byte_length,
                        line_count=row.line_count,
                        unit_kind=row.kind,
                    )
                )
            if has_more and units:
                next_cursor = _encode_cursor(revision.id, units[-1].ordinal)
        return SourceSummary(
            material_id=material.id,
            revision_id=revision.id,
            revision_key=revision.revision_key,
            format_id=revision.format_id,
            projector_version=revision.projector_version,
            projection_status=revision.projection_status,
            refusal_code=revision.refusal_code,
            truncated=bool(revision.truncated),
            capabilities=self._capabilities(material, revision),
            units=units,
            next_cursor=next_cursor,
        )

    async def get_unit_slice(
        self,
        *,
        profile_id: str,
        material: Material,
        unit_key: str,
        start: int = 0,
        count: int = SOURCE_UNIT_SLICE_DEFAULT_BYTES,
    ) -> SourceSlice:
        if material.profile_id != profile_id:
            raise MaterialNotFound()
        if (
            isinstance(count, bool)
            or not isinstance(count, int)
            or count < 1
            or count > SOURCE_UNIT_SLICE_MAX_BYTES
        ):
            raise InvalidSourceRange()
        if isinstance(start, bool) or not isinstance(start, int) or start < 0:
            raise InvalidSourceRange()
        if not isinstance(unit_key, str) or not unit_key or len(unit_key) > 64:
            raise SourceNotFound()
        revision = await self._current_revision(material)
        if revision.projection_status == SourceProjectionStatus.REFUSED.value:
            raise SourceRefused(revision.refusal_code)
        unit = self._session.scalar(
            select(SourceUnit).where(
                SourceUnit.revision_id == revision.id,
                SourceUnit.unit_key == unit_key,
            )
        )
        if unit is None and revision.format_id == SourceFormat.NOTEBOOK.value:
            ordinal = notebook_unit_ordinal(unit_key)
            if ordinal is None:
                raise SourceNotFound()
            known_count = notebook_known_cell_count(revision, self._units(revision))
            if known_count is not None and ordinal >= known_count:
                raise SourceNotFound()
            revision_id = str(revision.id)
            await self._ensure_projected(material, revision, force=True)
            refreshed = self._session.scalar(
                select(SourceRevision)
                .where(SourceRevision.id == revision_id)
                .execution_options(populate_existing=True)
            )
            if refreshed is None:
                raise SourceNotFound()
            if refreshed.projection_status == SourceProjectionStatus.REFUSED.value:
                raise SourceRefused(refreshed.refusal_code)
            if refreshed.projection_status != SourceProjectionStatus.READY.value:
                raise SourceRefused(refreshed.refusal_code or "projection_failed")
            revision = refreshed
            unit = self._session.scalar(
                select(SourceUnit).where(
                    SourceUnit.revision_id == revision.id,
                    SourceUnit.unit_key == unit_key,
                )
            )
        if unit is None:
            raise SourceNotFound()
        if start > unit.byte_length:
            raise InvalidSourceRange()
        if start == unit.byte_length:
            return SourceSlice(
                revision_id=revision.id,
                revision_key=revision.revision_key,
                unit_key=unit.unit_key,
                start_byte=start,
                end_byte=start,
                unit_byte_length=unit.byte_length,
                eof=True,
                text="",
                locator=None,
            )
        try:
            text, start_byte, end_byte = slice_bytes(unit.text, start, count)
        except ValueError:
            raise InvalidSourceRange() from None
        try:
            locator = source_locator(
                format_id=revision.format_id,
                revision_id=revision.id,
                revision_key=revision.revision_key,
                unit_key=unit.unit_key,
                unit_kind=unit.kind,
                source_digest=unit.source_digest,
                text=unit.text,
                start_byte=start_byte,
                end_byte=end_byte,
            )
        except ValueError:
            raise InvalidSourceRange() from None
        return SourceSlice(
            revision_id=revision.id,
            revision_key=revision.revision_key,
            unit_key=unit.unit_key,
            start_byte=start_byte,
            end_byte=end_byte,
            unit_byte_length=unit.byte_length,
            eof=end_byte == unit.byte_length,
            text=text,
            locator=locator,
        )
