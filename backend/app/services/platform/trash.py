import base64
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import DateTime, delete, or_, select
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.orm import Session

from ...domain.models import (
    Activity,
    Answer,
    Attempt,
    CardEvidence,
    ChatMessage,
    ChatMessageEvidence,
    ChatProposal,
    ChatProposalAnchor,
    ChatSession,
    Chunk,
    DeletedItem,
    DocumentAnchor,
    Exercise,
    ExerciseSession,
    ExerciseStep,
    Extraction,
    FsrsState,
    ItemStat,
    Material,
    MaterialDrawing,
    MaterialImage,
    MaterialIndexCard,
    MaterialLink,
    MaterialStudyState,
    Mistake,
    Note,
    NoteDrawing,
    NoteEvidence,
    NoteVersion,
    Question,
    QuizHelpEvent,
    ReviewLog,
    SourceRevision,
    SourceUnit,
    StepAttempt,
    StudyEvidence,
    TreeNode,
    utcnow,
)
from ...services.retrieval.chunk_profile import chunk_texts_for_space
from ...storage.fts import sync_material_fts
from .evidence import (
    EVIDENCE_LINK_TABLES,
    TRASH_EVIDENCE_WRITER_LOCK_TIMEOUT_MS,
    TrashBusyError,
    TrashLockTimeout,
    TrashSnapshotUnreadable,
    acquire_trash_evidence_lock,
    evidence_link_table_for,
    is_trash_lock_conflict_error,
)

TRASH_TTL_DAYS = 7

__all__ = [
    "TRASH_TTL_DAYS",
    "TrashBusyError",
    "TrashError",
    "TrashLockTimeout",
    "TrashSnapshotUnreadable",
    "acquire_trash_writer_lock",
    "list_items",
    "persist",
    "purge_expired",
    "purge_one",
    "restore",
    "restore_material",
    "snapshot",
    "trash_writer_busy_guard",
]


class TrashError(Exception):
    pass


@contextmanager
def trash_writer_busy_guard() -> Iterator[None]:
    """Translate lock/busy driver errors anywhere in a trash-writer body."""
    try:
        yield
    except TrashBusyError:
        raise
    except (OperationalError, DBAPIError) as error:
        if is_trash_lock_conflict_error(error):
            raise TrashBusyError("trash temporarily busy") from error
        raise


def acquire_trash_writer_lock(session: Session) -> None:
    """Acquire the shared trash-evidence writer lock with the 5 s timeout."""
    with trash_writer_busy_guard():
        acquire_trash_evidence_lock(session, timeout_ms=TRASH_EVIDENCE_WRITER_LOCK_TIMEOUT_MS)


def _spec(entity_type: str) -> dict[str, Any] | None:
    specs = {
        "note": {
            "tables": [
                (Note.__table__, "id", None),
                (NoteDrawing.__table__, "note_id", None),
                (NoteVersion.__table__, "note_id", None),
                (NoteEvidence.__table__, "note_id", None),
            ],
            "root": Note.__table__,
        },
        "quiz": {
            "tables": [
                (Activity.__table__, "id", None),
                (Question.__table__, "activity_id", None),
                (Attempt.__table__, "activity_id", None),
                (Answer.__table__, "attempt_id", "attempts"),
                (QuizHelpEvent.__table__, "attempt_id", "attempts"),
                (Mistake.__table__, "question_id", "questions"),
                (ItemStat.__table__, "question_id", "questions"),
            ],
            "root": Activity.__table__,
        },
        "exercise": {
            "tables": [
                (Exercise.__table__, "id", None),
                (ExerciseStep.__table__, "exercise_id", None),
                (ExerciseSession.__table__, "exercise_id", None),
                (StepAttempt.__table__, "session_id", "exercise_sessions"),
                (FsrsState.__table__, "card_id", None),
                (ReviewLog.__table__, "card_id", None),
                (CardEvidence.__table__, "card_id", None),
            ],
            "root": Exercise.__table__,
        },
        "chat": {
            "tables": [
                (ChatSession.__table__, "id", None),
                (ChatMessage.__table__, "session_id", None),
                (ChatMessageEvidence.__table__, "message_id", "chat_messages"),
                (ChatProposal.__table__, "message_id", "chat_messages"),
                (ChatProposalAnchor.__table__, "proposal_id", "chat_proposals"),
            ],
            "root": ChatSession.__table__,
        },
        # S2-BE-b hard requirement before enabling source flags: this material
        # snapshot/restore must also carry source_revisions, source_units,
        # document_anchors (with MAC columns) and material-linked study_evidence
        # pins, plus accepted-loss coverage for snapshots missing source rows.
        "material": {
            "tables": [
                (Material.__table__, "id", None),
                (Extraction.__table__, "material_id", None),
                (MaterialLink.__table__, "material_id", None),
                (MaterialStudyState.__table__, "material_id", None),
                (MaterialImage.__table__, "material_id", None),
                (MaterialDrawing.__table__, "material_id", None),
                (MaterialIndexCard.__table__, "material_id", None),
                (SourceRevision.__table__, "material_id", None),
                (SourceUnit.__table__, "revision_id", "source_revisions"),
                (DocumentAnchor.__table__, "material_id", None),
            ],
            "root": Material.__table__,
        },
    }
    return specs.get(entity_type)


ENTITY_TYPES = ("note", "quiz", "exercise", "chat", "material", "node")


def _jsonify(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _serialize(session: Session, entity_type: str, root_id: str, profile_id: str) -> dict[str, Any]:
    spec = _spec(entity_type)
    if spec is None:
        raise TrashError(f"unknown entity type {entity_type}")
    root_table = spec["root"]
    if "profile_id" in root_table.c:
        root_profile = session.scalar(
            select(root_table.c.profile_id).where(root_table.c.id == root_id)
        )
        if root_profile is not None and root_profile != profile_id:
            raise TrashError("snapshot entity does not belong to profile")
    payload: dict[str, Any] = {"tables": {}, "blobs": {}}
    for table, column, parent in spec["tables"]:
        if parent is None:
            conditions = [table.c[column] == root_id]
        else:
            parent_ids = [row["id"] for row in payload["tables"].get(parent, [])]
            conditions = [table.c[column].in_(parent_ids)]
        if "profile_id" in table.c:
            profile_column = table.c.profile_id
            conditions.append(or_(profile_column == profile_id, profile_column.is_(None)))
        rows = list(session.execute(select(table).where(*conditions)).mappings())
        payload["tables"][table.name] = [
            {key: _jsonify(value) for key, value in row.items()} for row in rows
        ]
    _collect_evidence_rows(session, payload, profile_id)
    return payload


def _collect_evidence_rows(session: Session, payload: dict[str, Any], profile_id: str) -> None:
    evidence_ids: set[str] = set()
    for table_name, rows in payload["tables"].items():
        entry = evidence_link_table_for(table_name)
        if entry is None:
            continue
        for row in rows:
            evidence_id = row.get(entry.evidence_column)
            if evidence_id:
                evidence_ids.add(evidence_id)
    material_ids = [
        row.get("id") for row in payload["tables"].get("materials", []) if row.get("id") is not None
    ]
    if material_ids:
        anchor_ids = [
            row.get("id")
            for row in payload["tables"].get("document_anchors", [])
            if row.get("id") is not None
        ]
        conditions = [StudyEvidence.material_id.in_(material_ids)]
        if anchor_ids:
            conditions.append(StudyEvidence.anchor_id.in_(anchor_ids))
        linked = session.execute(
            select(StudyEvidence.__table__.c.id).where(
                or_(*conditions),
                StudyEvidence.profile_id == profile_id,
            )
        ).all()
        for (evidence_id,) in linked:
            if evidence_id:
                evidence_ids.add(evidence_id)
    if not evidence_ids:
        payload["evidence_rows"] = []
        return
    rows = list(
        session.execute(
            select(StudyEvidence.__table__)
            .where(
                StudyEvidence.id.in_(evidence_ids),
                StudyEvidence.profile_id == profile_id,
            )
            .order_by(StudyEvidence.id)
        ).mappings()
    )
    if len(rows) != len(evidence_ids):
        raise TrashError("snapshot references missing or cross-profile evidence")
    payload["evidence_rows"] = [
        {key: _jsonify(value) for key, value in row.items()} for row in rows
    ]


def _collect_note_blobs(session: Session, payload: dict[str, Any], blobs_store: Any) -> None:
    for row in payload["tables"].get("note_drawings", []):
        sha = row.get("png_sha")
        if sha is None or sha in payload["blobs"]:
            continue
        data = blobs_store.get(sha)
        if data is not None:
            payload["blobs"][sha] = base64.b64encode(data).decode()


def persist(
    session: Session,
    entity_type: str,
    title: str,
    profile_id: str,
    payload: dict[str, Any],
) -> str:
    """Persist one trash snapshot; writers take the trash-evidence lock first."""
    with trash_writer_busy_guard():
        acquire_trash_writer_lock(session)
        return _persist(session, entity_type, title, profile_id, payload)


def _persist(
    session: Session,
    entity_type: str,
    title: str,
    profile_id: str,
    payload: dict[str, Any],
) -> str:
    item = DeletedItem(
        profile_id=profile_id,
        entity_type=entity_type,
        title=title[:300],
        payload=payload,
        deleted_at=utcnow(),
        purge_after=utcnow() + timedelta(days=TRASH_TTL_DAYS),
    )
    session.add(item)
    session.flush()
    return item.id


def snapshot(
    session: Session,
    entity_type: str,
    root_id: str,
    title: str,
    profile_id: str,
    blobs_store: Any = None,
) -> str:
    """Serialize and persist a trash snapshot while holding the writer lock."""
    with trash_writer_busy_guard():
        acquire_trash_writer_lock(session)
        payload = _serialize(session, entity_type, root_id, profile_id)
        if blobs_store is not None and entity_type == "note":
            _collect_note_blobs(session, payload, blobs_store)
        return _persist(session, entity_type, title, profile_id, payload)


def _parse_value(table: Any, column_name: str, value: Any) -> Any:
    column = table.c[column_name]
    if isinstance(column.type, DateTime) and isinstance(value, str):
        return datetime.fromisoformat(value)
    return value


def _restore_rows(
    session: Session,
    payload: dict[str, Any],
    *,
    evidence_profile_id: str | None = None,
) -> dict[str, dict[str, int]]:
    remapped: dict[str, dict[str, int]] = {}
    link_table_names = {entry.name for entry in EVIDENCE_LINK_TABLES}
    evidence_pending = evidence_profile_id is not None
    for table_name, rows in payload["tables"].items():
        if evidence_pending and table_name in link_table_names:
            _restore_evidence_rows(session, payload, evidence_profile_id or "")
            evidence_pending = False
        model = _model_for(table_name)
        table = model.__table__
        for row in rows:
            values = dict(row)
            pk = values.get("id")
            for fk in table.foreign_keys:
                parent_remap = remapped.get(fk.column.table.name)
                if parent_remap is not None and values.get(fk.parent.name) is not None:
                    values[fk.parent.name] = parent_remap.get(
                        values[fk.parent.name], values[fk.parent.name]
                    )
            if pk is not None and session.get(model, pk) is not None:
                del values["id"]
            for key, value in list(values.items()):
                values[key] = _parse_value(table, key, value)
            result = session.execute(table.insert().values(**values))
            inserted = getattr(result, "inserted_primary_key", None)
            new_pk = inserted[0] if inserted else None
            if pk is not None and new_pk is not None and new_pk != pk:
                remapped.setdefault(table_name, {})[pk] = int(new_pk)
    if evidence_pending:
        _restore_evidence_rows(session, payload, evidence_profile_id or "")
    return remapped


def _restore_evidence_rows(session: Session, payload: dict[str, Any], profile_id: str) -> None:
    table: Any = StudyEvidence.__table__
    for row in payload.get("evidence_rows", []) or []:
        values = dict(row)
        evidence_id = values.get("id")
        if not evidence_id:
            raise TrashError("evidence snapshot row is missing an id")
        if values.get("profile_id") != profile_id:
            raise TrashError("snapshot contains rows from another profile")
        existing = session.get(StudyEvidence, evidence_id)
        if existing is not None:
            if existing.profile_id != profile_id:
                raise TrashError("snapshot evidence belongs to another profile")
            continue
        for key, value in list(values.items()):
            values[key] = _parse_value(table, key, value)
        try:
            with session.begin_nested():
                session.execute(table.insert().values(**values))
        except IntegrityError as error:
            existing = session.scalar(select(StudyEvidence).where(StudyEvidence.id == evidence_id))
            if existing is None or existing.profile_id != profile_id:
                raise TrashError("snapshot evidence could not be restored") from error


def _validate_snapshot_evidence_links(
    session: Session, payload: dict[str, Any], profile_id: str
) -> None:
    embedded_ids: set[str] = set()
    for row in payload.get("evidence_rows", []) or []:
        evidence_id = row.get("id")
        if not evidence_id:
            raise TrashError("evidence snapshot row is missing an id")
        if row.get("profile_id") != profile_id:
            raise TrashError("snapshot contains rows from another profile")
        existing = session.get(StudyEvidence, evidence_id)
        if existing is not None and existing.profile_id != profile_id:
            raise TrashError("snapshot evidence belongs to another profile")
        embedded_ids.add(evidence_id)
    for table_name, rows in payload.get("tables", {}).items():
        entry = evidence_link_table_for(table_name)
        if entry is None:
            continue
        for row in rows:
            evidence_id = row.get(entry.evidence_column)
            if not evidence_id:
                raise TrashError("evidence link row is missing an evidence id")
            if evidence_id in embedded_ids:
                continue
            existing = session.get(StudyEvidence, evidence_id)
            if existing is None or existing.profile_id != profile_id:
                raise TrashError("snapshot link references missing or cross-profile evidence")


_TABLE_REGISTRY: dict[str, Any] = {
    "notes": Note,
    "note_drawings": NoteDrawing,
    "note_versions": NoteVersion,
    "note_evidence": NoteEvidence,
    "activities": Activity,
    "questions": Question,
    "attempts": Attempt,
    "answers": Answer,
    "quiz_help_events": QuizHelpEvent,
    "mistakes": Mistake,
    "item_stats": ItemStat,
    "exercises": Exercise,
    "exercise_steps": ExerciseStep,
    "exercise_sessions": ExerciseSession,
    "step_attempts": StepAttempt,
    "fsrs_states": FsrsState,
    "review_log": ReviewLog,
    "card_evidence": CardEvidence,
    "chat_sessions": ChatSession,
    "chat_messages": ChatMessage,
    "chat_message_evidence": ChatMessageEvidence,
    "chat_proposals": ChatProposal,
    "chat_proposal_anchors": ChatProposalAnchor,
    "materials": Material,
    "extractions": Extraction,
    "material_links": MaterialLink,
    "material_study_state": MaterialStudyState,
    "material_images": MaterialImage,
    "material_drawings": MaterialDrawing,
    "material_index_cards": MaterialIndexCard,
    "source_revisions": SourceRevision,
    "source_units": SourceUnit,
    "document_anchors": DocumentAnchor,
}


def _model_for(table_name: str) -> Any:
    model = _TABLE_REGISTRY.get(table_name)
    if model is None:
        raise TrashError(f"cannot restore table {table_name}")
    return model


def _ensure_payload_profile(payload: dict[str, Any], profile_id: str) -> None:
    rows_to_check = [row for rows in payload.get("tables", {}).values() for row in rows] + list(
        payload.get("evidence_rows", []) or []
    )
    for row in rows_to_check:
        value = row.get("profile_id")
        if value is not None and value != profile_id:
            raise TrashError("snapshot contains rows from another profile")


def restore_material(session: Session, item: DeletedItem) -> tuple[str, str | None]:
    """Restore one material snapshot under the shared trash-evidence writer lock."""
    with trash_writer_busy_guard():
        acquire_trash_writer_lock(session)
        return _restore_material(session, item)


def _restore_material_evidence(
    session: Session,
    payload: dict[str, Any],
    profile_id: str,
    remapped: dict[str, dict[str, int]],
    *,
    snapshot_material_id: str,
    new_material_id: str,
) -> None:
    table: Any = StudyEvidence.__table__
    material_ids = {
        row.get("id") for row in payload["tables"].get("materials", []) if row.get("id") is not None
    }
    revision_ids = {
        row.get("id")
        for row in payload["tables"].get("source_revisions", [])
        if row.get("id") is not None
    }
    anchor_ids = {
        row.get("id")
        for row in payload["tables"].get("document_anchors", [])
        if row.get("id") is not None
    }
    material_remap = remapped.get("materials", {})
    revision_remap = remapped.get("source_revisions", {})
    anchor_remap = remapped.get("document_anchors", {})

    def mapped_pin(
        value: Any,
        snapshot_ids: set[str],
        remap: dict[str, int],
        *,
        direct: dict[str, str] | None = None,
    ) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str) or value not in snapshot_ids:
            return None
        if direct is not None and value in direct:
            return direct[value]
        if value in remap:
            return str(remap[value])
        return value

    material_direct = {snapshot_material_id: new_material_id}
    for row in payload.get("evidence_rows", []) or []:
        evidence_id = row.get("id")
        if not evidence_id:
            raise TrashError("evidence snapshot row is missing an id")
        if row.get("profile_id") != profile_id:
            raise TrashError("snapshot contains rows from another profile")
        target_material = mapped_pin(
            row.get("material_id"), material_ids, material_remap, direct=material_direct
        )
        target_revision = mapped_pin(row.get("revision_id"), revision_ids, revision_remap)
        target_anchor = mapped_pin(row.get("anchor_id"), anchor_ids, anchor_remap)
        existing = session.get(StudyEvidence, evidence_id)
        if existing is not None:
            if existing.profile_id != profile_id:
                raise TrashError("snapshot evidence belongs to another profile")
            # Material deletion nulled those FK targets; reattach them without
            # touching quote/locator/MAC or other retained evidence fields.
            existing.material_id = target_material
            existing.revision_id = target_revision
            existing.anchor_id = target_anchor
            continue
        values = dict(row)
        values["material_id"] = target_material
        values["revision_id"] = target_revision
        values["anchor_id"] = target_anchor
        for key, value in list(values.items()):
            values[key] = _parse_value(table, key, value)
        try:
            with session.begin_nested():
                session.execute(table.insert().values(**values))
        except IntegrityError as error:
            existing = session.scalar(select(StudyEvidence).where(StudyEvidence.id == evidence_id))
            if existing is None or existing.profile_id != profile_id:
                raise TrashError("snapshot evidence could not be restored") from error


def _restore_material(session: Session, item: DeletedItem) -> tuple[str, str | None]:
    payload = item.payload
    _ensure_payload_profile(payload, item.profile_id)
    _validate_snapshot_evidence_links(session, payload, item.profile_id)
    material_rows = payload["tables"].get("materials", [])
    if not material_rows:
        raise TrashError("material snapshot is empty")
    row = material_rows[0]
    course_id = row["course_id"]
    content_hash = row.get("content_hash")
    source_bearing = any(
        payload["tables"].get(name)
        for name in ("source_revisions", "source_units", "document_anchors")
    )
    existing = None
    if not source_bearing and content_hash:
        existing = session.scalars(
            select(Material).where(
                Material.profile_id == item.profile_id,
                Material.course_id == course_id,
                Material.content_hash == content_hash,
                Material.status != "failed",
            )
        ).first()
    if existing is not None:
        attached = 0
        for link in payload["tables"].get("material_links", []):
            node = session.get(TreeNode, link["node_id"])
            if node is None:
                continue
            duplicate = session.scalars(
                select(MaterialLink).where(
                    MaterialLink.node_id == link["node_id"],
                    MaterialLink.material_id == existing.id,
                )
            ).first()
            if duplicate is not None:
                continue
            session.add(
                MaterialLink(
                    node_id=link["node_id"],
                    material_id=existing.id,
                    rationale=link.get("rationale"),
                    auto_assigned=link.get("auto_assigned", False),
                    confidence=link.get("confidence"),
                )
            )
            attached += 1
        session.delete(item)
        session.flush()
        return ("merged", existing.id) if attached else ("deduped", existing.id)

    node_ids = set(session.scalars(select(TreeNode.id)).all())
    payload["tables"]["material_links"] = [
        link
        for link in payload["tables"].get("material_links", [])
        if link.get("node_id") in node_ids
    ]
    remapped = _restore_rows(session, payload)
    new_id = remapped.get("materials", {}).get(row["id"], row["id"])
    _restore_material_evidence(
        session,
        payload,
        item.profile_id,
        remapped,
        snapshot_material_id=row["id"],
        new_material_id=new_id,
    )
    restored = session.get(Material, new_id)
    if restored is not None and restored.folder_id is not None:
        from ...domain.models import MaterialFolder

        if session.get(MaterialFolder, restored.folder_id) is None:
            restored.folder_id = None

    if restored is not None:
        latest = session.scalars(
            select(Extraction)
            .where(Extraction.material_id == new_id)
            .order_by(Extraction.version.desc())
        ).first()
        if latest is not None:
            ocr_parts = [
                drawing.ocr_markdown for drawing in restored.drawings if drawing.ocr_markdown
            ] + [image.ocr_markdown for image in restored.images if image.ocr_markdown]
            ocr = "\n".join(part for part in ocr_parts if part)
            chunk_source = f"{latest.markdown}\n\n{ocr}" if ocr else latest.markdown
            for ordinal, (chunk_text, chunk_tokens) in enumerate(
                chunk_texts_for_space(session, chunk_source)
            ):
                session.add(
                    Chunk(
                        extraction_id=latest.id,
                        ordinal=ordinal,
                        text=chunk_text,
                        token_count=chunk_tokens,
                    )
                )
            sync_material_fts(session, restored, latest.markdown, ocr)

    session.delete(item)
    session.flush()
    return ("restored", new_id)


def restore(session: Session, item: DeletedItem, blobs_store: Any = None) -> str:
    """Restore one non-material snapshot under the shared trash-evidence writer lock."""
    with trash_writer_busy_guard():
        acquire_trash_writer_lock(session)
        return _restore(session, item, blobs_store)


def _restore(session: Session, item: DeletedItem, blobs_store: Any = None) -> str:
    if item.entity_type in ("material", "node"):
        raise TrashError("use the dedicated restore path")
    if item.entity_type not in ENTITY_TYPES:
        raise TrashError("unknown entity type")
    payload = item.payload
    _ensure_payload_profile(payload, item.profile_id)
    _validate_snapshot_evidence_links(session, payload, item.profile_id)
    if blobs_store is not None:
        for encoded in payload.get("blobs", {}).values():
            blobs_store.put(base64.b64decode(encoded), mime="image/png", session=session)
    _restore_rows(session, payload, evidence_profile_id=item.profile_id)
    session.delete(item)
    session.flush()
    return item.entity_type


def list_items(session: Session, profile_id: str) -> list[dict[str, Any]]:
    """List a profile's trash entries.

    Intentionally lock-free: reading/purging expired snapshots only reduces
    protection and never writes evidence, so it takes no trash-evidence lock.
    """
    purge_expired(session)
    rows = list(
        session.scalars(
            select(DeletedItem)
            .where(DeletedItem.profile_id == profile_id)
            .order_by(DeletedItem.deleted_at.desc(), DeletedItem.id.desc())
            .limit(200)
        )
    )
    return [
        {
            "id": item.id,
            "entity_type": item.entity_type,
            "title": item.title,
            "deleted_at": item.deleted_at.isoformat(),
            "purge_after": item.purge_after.isoformat(),
        }
        for item in rows
    ]


def purge_expired(session: Session) -> int:
    """Delete expired trash snapshots; intentionally lock-free (reduces protection only)."""
    result = session.execute(delete(DeletedItem).where(DeletedItem.purge_after < utcnow()))
    session.commit()
    return int(result.rowcount if hasattr(result, "rowcount") else 0)


def purge_one(session: Session, item: DeletedItem) -> None:
    """Purge one trash snapshot; intentionally lock-free (reduces protection only)."""
    session.delete(item)
    session.commit()
