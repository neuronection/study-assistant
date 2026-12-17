import logging
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from ...core.ids import hex_id, uuid_str
from ...services.retrieval.telemetry import degraded_reason_for_warning, record_query
from ...storage.vector_store import StudyVectorStore, content_space_for
from .fusion import RRF_K
from .matching import Match, or_terms_match, trigram_match
from .scoring import fuzzy_text_match
from .types import EmbedQuery

logger = logging.getLogger(__name__)

_CHUNK_SELECT = (
    "SELECT chunks.id AS chunk_id, chunks.text AS chunk_text, chunks.ordinal, "
    "materials.id AS material_id, materials.title AS title, {table}.markdown AS markdown "
    "FROM {table} "
    "JOIN materials ON materials.id = {table}.material_id "
    "JOIN extractions ON extractions.material_id = materials.id "
    "JOIN chunks ON chunks.extraction_id = extractions.id "
    "WHERE {table} MATCH :match {course_filter} "
    "AND extractions.id = (SELECT e2.id FROM extractions e2 "
    "WHERE e2.material_id = materials.id ORDER BY e2.version DESC LIMIT 1) {extra} "
    "ORDER BY rank LIMIT :limit"
)

# PostgreSQL twin of _CHUNK_SELECT (ADR-0022): same joins/filters/limits, the
# fts5 MATCH/rank pair becomes a tsquery predicate + ts_rank (or a pg_trgm
# predicate + similarity for the trigram table).
_CHUNK_SELECT_PG = (
    "SELECT chunks.id AS chunk_id, chunks.text AS chunk_text, chunks.ordinal, "
    "materials.id AS material_id, materials.title AS title, {table}.markdown AS markdown "
    "FROM {table} "
    "JOIN materials ON replace(materials.id::text, '-', '') = {table}.material_id "
    "JOIN extractions ON extractions.material_id = materials.id "
    "JOIN chunks ON chunks.extraction_id = extractions.id "
    "WHERE {where} {course_filter} "
    "AND extractions.id = (SELECT e2.id FROM extractions e2 "
    "WHERE replace(e2.material_id::text, '-', '') = replace(materials.id::text, '-', '') "
    "ORDER BY e2.version DESC LIMIT 1) {extra} "
    "ORDER BY {order} LIMIT :limit"
)

_PG_TRIGRAM_ORDER = "similarity(search_text, :match) DESC"


def _is_postgres(session: Session) -> bool:
    return session.get_bind().dialect.name == "postgresql"


def _chunk_rows(
    session: Session,
    chunk_ids: list[str],
    *,
    course_id: str | None = None,
    material_ids: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    if not chunk_ids:
        return {}
    placeholders = ",".join(f"'{hex_id(chunk_id)}'" for chunk_id in chunk_ids)
    filters = [
        f"chunks.id IN ({placeholders})",
        "chunks.extraction_id = (SELECT e2.id FROM extractions e2 "
        "WHERE e2.material_id = materials.id ORDER BY e2.version DESC LIMIT 1)",
    ]
    if course_id is not None:
        filters.append("materials.course_id = :course_id")
    if material_ids is not None:
        if not material_ids:
            return {}
        ids = ",".join(f"'{hex_id(mid)}'" for mid in material_ids)
        filters.append(f"materials.id IN ({ids})")
    rows = session.execute(
        text(
            "SELECT chunks.id AS chunk_id, chunks.text AS chunk_text, "
            "materials.id AS material_id, materials.title AS title "
            "FROM chunks JOIN extractions ON extractions.id = chunks.extraction_id "
            "JOIN materials ON materials.id = extractions.material_id "
            f"WHERE {' AND '.join(filters)}"
        ),
        {"course_id": hex_id(course_id) if course_id is not None else None},
    ).mappings()
    return {
        uuid_str(str(row["chunk_id"])): {
            "chunk_id": uuid_str(str(row["chunk_id"])),
            "material_id": uuid_str(str(row["material_id"])),
            "title": row["title"],
            "text": row["chunk_text"],
        }
        for row in rows
    }


def _vector_chunk_ranking(
    session: Session,
    embed_query: EmbedQuery,
    query: str,
    limit: int,
    *,
    course_id: str | None = None,
    material_ids: list[str] | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    try:
        embedded = embed_query(query)
        if embedded is None or not embedded[1]:
            return [], "no embeddings model is assigned (Settings → Tasks)"
        _model, vectors_batch = embedded
        hits = StudyVectorStore(session).search(
            vectors_batch[0],
            limit=limit * 3,
            course_id=course_id,
            material_ids=material_ids,
        )
    except Exception as error:
        return [], f"the embeddings request failed ({type(error).__name__})"
    rows = _chunk_rows(
        session,
        [chunk_id for chunk_id, _distance in hits],
        course_id=course_id,
        material_ids=material_ids,
    )
    return (
        [rows[chunk_id] for chunk_id, _distance in hits if chunk_id in rows],
        None,
    )


def _fts_chunk_rows(
    session: Session,
    match: Match,
    limit: int,
    *,
    course_id: str | None = None,
    material_ids: list[str] | None = None,
    table: str = "material_fts",
    verify_query: str | None = None,
    diagnostics: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if match.is_empty:
        return []
    course_filter = "AND materials.course_id = :course_id" if course_id is not None else ""
    params: dict[str, Any] = {
        "limit": limit,
        "course_id": hex_id(course_id) if course_id is not None else None,
    }
    extra = ""
    if material_ids is not None:
        if not material_ids:
            return []
        extra = " AND materials.id IN :material_ids"
        params["material_ids"] = [hex_id(material_id) for material_id in material_ids]
    if _is_postgres(session):
        params.update(match.pg.params)
        if match.pg.kind == "trigram":
            where = match.pg.sql
            order = _PG_TRIGRAM_ORDER
        else:
            where = f"{table}.tsv @@ ({match.pg.sql})"
            order = f"ts_rank({table}.tsv, ({match.pg.sql})) DESC"
        statement = text(
            _CHUNK_SELECT_PG.format(
                table=table, where=where, order=order, course_filter=course_filter, extra=extra
            )
        )
    else:
        params["match"] = match.fts5
        statement = text(
            _CHUNK_SELECT.format(table=table, course_filter=course_filter, extra=extra)
        )
    if material_ids is not None:
        statement = statement.bindparams(bindparam("material_ids", expanding=True))
    try:
        fts_rows = session.execute(statement, params).mappings()
    except Exception as error:
        if diagnostics is not None:
            diagnostics["fts_failed"] = True
            diagnostics["fts_error_class"] = type(error).__name__
        logger.warning("chunk FTS query failed; returning no rows (%s)", type(error).__name__)
        return []
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in fts_rows:
        chunk_id = uuid_str(str(row["chunk_id"]))
        if chunk_id in seen:
            continue
        seen.add(chunk_id)
        if verify_query is not None and not fuzzy_text_match(
            verify_query, f"{row['title']}\n{row['markdown']}"
        ):
            continue
        rows.append(
            {
                "chunk_id": chunk_id,
                "material_id": uuid_str(str(row["material_id"])),
                "title": row["title"],
                "text": row["chunk_text"],
            }
        )
    return rows


def retrieve_chunks_hybrid(
    session: Session,
    query: str,
    embed_query: EmbedQuery,
    *,
    course_id: str | None = None,
    material_ids: list[str] | None = None,
    limit: int = 8,
    use_embeddings: bool = True,
    embedding_warning: Callable[[str], None] | None = None,
    diagnostics: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    started = time.monotonic()
    space_id = _active_space_id(session)
    if diagnostics is not None:
        diagnostics["embeddings_requested"] = bool(use_embeddings)
    fts_rows = retrieve_chunks(
        session,
        query,
        embed_query,
        course_id=course_id,
        material_ids=material_ids,
        limit=limit * 2,
        diagnostics=diagnostics,
    )
    if not use_embeddings:
        record_query(
            latency_ms=max(1, int((time.monotonic() - started) * 1000)),
            candidates=len(fts_rows),
            zero_results=not fts_rows,
            kind="chunk",
            space_id=space_id,
            degraded_reason=None,
        )
        return fts_rows[:limit]
    vector_rows, warning = _vector_chunk_ranking(
        session,
        embed_query,
        query,
        limit,
        course_id=course_id,
        material_ids=material_ids,
    )
    if warning is not None:
        if diagnostics is not None:
            diagnostics["embedding_warning"] = warning
        if embedding_warning is not None:
            embedding_warning(warning)
    if not vector_rows:
        hits = fts_rows[:limit]
        record_query(
            latency_ms=max(1, int((time.monotonic() - started) * 1000)),
            candidates=len(fts_rows),
            zero_results=not hits,
            kind="chunk",
            space_id=space_id,
            degraded_reason=degraded_reason_for_warning(warning),
        )
        return hits
    scores: dict[str, float] = {}
    entries: dict[str, dict[str, Any]] = {}
    for ranking in (fts_rows, vector_rows):
        for rank, row in enumerate(ranking):
            chunk_id = row["chunk_id"]
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (RRF_K + rank + 1)
            entries.setdefault(chunk_id, row)
    ranked = sorted(scores, key=lambda chunk_id: scores[chunk_id], reverse=True)
    hits = [entries[chunk_id] for chunk_id in ranked[:limit]]
    record_query(
        latency_ms=max(1, int((time.monotonic() - started) * 1000)),
        candidates=len(fts_rows) + len(vector_rows),
        zero_results=not hits,
        kind="chunk",
        space_id=space_id,
        degraded_reason=degraded_reason_for_warning(warning),
    )
    return hits


def retrieve_chunks(
    session: Session,
    query: str,
    embed_query: EmbedQuery,
    *,
    course_id: str | None = None,
    material_ids: list[str] | None = None,
    limit: int = 8,
    diagnostics: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    rows = _fts_chunk_rows(
        session,
        or_terms_match(query),
        limit,
        course_id=course_id,
        material_ids=material_ids,
        diagnostics=diagnostics,
    )
    if len(rows) < limit:
        fuzzy_rows = _fts_chunk_rows(
            session,
            trigram_match(query),
            limit * 3,
            course_id=course_id,
            material_ids=material_ids,
            table="material_fts_trigram",
            verify_query=query,
            diagnostics=diagnostics,
        )
        seen = {row["chunk_id"] for row in rows}
        rows.extend(row for row in fuzzy_rows if row["chunk_id"] not in seen)
    return rows[:limit]


def _active_space_id(session: Session) -> str | None:
    try:
        space = content_space_for(session)
    except Exception:
        return None
    return space.space_id if space is not None else None
