import json
import logging
import os
import sqlite3
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field

from ..services.platform.backup import (
    DB_KIND_POSTGRES,
    DB_KIND_SQLITE,
    STAMP_PATTERN,
    BackupError,
    BackupSettingsOverride,
    EffectiveBackupSettings,
    build_backup,
    database_is_healthy,
    list_backups,
    load_effective_settings,
    postgres_url,
    read_archive,
    read_manifest,
    restore_database_pg,
    sqlite_schema_revision,
    store_settings_override,
)
from ..services.platform.profiles import get_or_create_default
from .deps import require_admin, require_local_blob_storage

router = APIRouter(
    prefix="/backup",
    tags=["backup"],
    dependencies=[Depends(require_admin), Depends(require_local_blob_storage)],
)

MAX_UPLOAD = 512 * 1024 * 1024


class BackupSettingsIn(BaseModel):
    auto: bool | None = None
    interval_hours: int | None = Field(default=None, ge=1, le=168)
    keep_daily: int | None = Field(default=None, ge=1, le=365)
    keep_weekly: int | None = Field(default=None, ge=0, le=104)
    sync_dir: str | None = Field(default=None, max_length=1024)


class BackupSettingsInfoOut(BaseModel):
    auto: bool
    interval_hours: int
    keep_daily: int
    keep_weekly: int
    sync_dir: str | None


class BackupEntryOut(BaseModel):
    name: str
    size: int
    created_at: str


class BackupRecoveryInfoOut(BaseModel):
    at: str
    from_backup: str | None
    quarantined: str | None = None


class BackupStatusOut(BaseModel):
    settings: BackupSettingsInfoOut
    backups: list[BackupEntryOut]
    last_recovery: BackupRecoveryInfoOut | None


class BackupSettingsOut(BaseModel):
    settings: BackupSettingsInfoOut


class RestoreOut(BaseModel):
    status: str
    materials: int
    blobs: int


def _settings_dir(request: Request) -> Path:
    settings = request.app.state.settings
    return Path(settings.data_dir)


def _clear_stage_selections(state: Any) -> None:
    store = getattr(state, "stage_selections", None)
    if store is None:
        return
    for name in ("clear_all", "clear", "reset"):
        method = getattr(store, name, None)
        if callable(method):
            method()
            return


def _safe_clear_stage_selections(state: Any) -> None:
    try:
        _clear_stage_selections(state)
    except Exception:
        state.mcp_stage_flag_snapshot = None
        logging.getLogger(__name__).warning("stage_store_clear_failed")


def _reset_stage_after_restore(
    request: Request,
    *,
    preserve_error: BaseException | None = None,
) -> None:
    from ..services.mcp.stage_flag import force_stage_flag_off

    state = request.app.state
    store = getattr(state, "stage_selections", None)

    def _set_snapshot(snapshot: Any) -> None:
        state.mcp_stage_flag_snapshot = snapshot

    try:
        with state.session_factory() as session:
            force_stage_flag_off(
                session,
                reason="restore",
                audit_mode="commit_then_audit",
                stage_store=store,
                snapshot_setter=_set_snapshot,
            )
    except Exception:
        state.mcp_stage_flag_snapshot = None
        logging.getLogger(__name__).warning("stage_flag_reset_failed")
        if preserve_error is None:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "stage_flag_reset_failed",
                    "message": "stage flag reset failed; restart required",
                },
                headers={"Cache-Control": "no-store"},
            ) from None
    finally:
        _safe_clear_stage_selections(state)


def _defaults_from_settings(request: Request) -> EffectiveBackupSettings:
    settings = request.app.state.settings
    return EffectiveBackupSettings(
        auto=settings.auto_backup,
        interval_hours=settings.backup_interval_hours,
        keep_daily=settings.backup_keep_daily,
        keep_weekly=settings.backup_keep_weekly,
        sync_dir=str(settings.backup_sync_dir) if settings.backup_sync_dir else None,
    )


def _status(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    effective = load_effective_settings(_defaults_from_settings(request), _settings_dir(request))
    recovery_path = settings.data_dir / "last-recovery.json"
    recovery: dict[str, Any] | None = None
    if recovery_path.is_file():
        try:
            recovery = json.loads(recovery_path.read_text())
        except ValueError:
            recovery = None
    return {
        "settings": {
            "auto": effective.auto,
            "interval_hours": effective.interval_hours,
            "keep_daily": effective.keep_daily,
            "keep_weekly": effective.keep_weekly,
            "sync_dir": effective.sync_dir,
        },
        "backups": list_backups(settings.backups_dir),
        "last_recovery": recovery,
    }


@router.get("/status", response_model=BackupStatusOut)
def backup_status(request: Request) -> dict[str, Any]:
    return _status(request)


@router.put("/settings", response_model=BackupSettingsOut)
def backup_settings(body: BackupSettingsIn, request: Request) -> dict[str, Any]:
    sync_value = body.sync_dir.strip() if body.sync_dir is not None else None
    if sync_value:
        candidate = Path(sync_value).expanduser()
        if not candidate.is_dir():
            raise HTTPException(status_code=422, detail="sync dir does not exist")
    effective = store_settings_override(
        BackupSettingsOverride(
            auto=body.auto,
            interval_hours=body.interval_hours,
            keep_daily=body.keep_daily,
            keep_weekly=body.keep_weekly,
            sync_dir=sync_value,
        ),
        _settings_dir(request),
    )
    request.app.state.backups.wake()
    return {
        "settings": {
            "auto": effective.auto,
            "interval_hours": effective.interval_hours,
            "keep_daily": effective.keep_daily,
            "keep_weekly": effective.keep_weekly,
            "sync_dir": effective.sync_dir,
        }
    }


@router.post("/create", response_model=BackupStatusOut)
def create_backup_now(request: Request) -> dict[str, Any]:
    try:
        path = request.app.state.backups.run_once(prefix="manual")
    except BackupError as error:
        raise HTTPException(status_code=500, detail=str(error)) from error
    if path is None:
        raise HTTPException(status_code=500, detail="backup creation failed")
    return _status(request)


@router.delete("/{name}", response_model=BackupStatusOut)
def delete_backup(name: str, request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    if STAMP_PATTERN.match(name) is None:
        raise HTTPException(status_code=422, detail="invalid backup name")
    path = settings.backups_dir / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="backup not found")
    path.unlink()
    return _status(request)


@router.get("/export")
def export_backup(request: Request) -> Response:
    settings = request.app.state.settings
    package = build_backup(settings.db_path, request.app.state.blobs, database_url=settings.db_url)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return Response(
        content=package,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="studyassistant-{stamp}.zip"'},
    )


def _is_local_provider(is_local: Any, base_url: Any) -> bool:
    if bool(is_local):
        return True
    try:
        host = (urlparse(str(base_url or "")).hostname or "").lower()
    except ValueError:
        return False
    return host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local")


def _validate_provider_records(
    records: list[tuple[Any, Any, Any, Any, Any, Any]], user_ids: set[str]
) -> None:
    from uuid import UUID

    from ..ai.scope import valid_keyring_refs
    from ..core import secrets

    def _canonical(value: str) -> str:
        try:
            return str(UUID(str(value)))
        except (ValueError, AttributeError):
            return str(value)

    canonical_users = {_canonical(uid) for uid in user_ids}

    for provider_id, scope, user_id, keyring_ref, is_local, base_url in records:
        pid = _canonical(str(provider_id))
        uid = _canonical(str(user_id)) if user_id is not None else None
        try:
            allowed_refs = valid_keyring_refs(str(scope), pid, uid)
        except Exception as error:
            raise BackupError("backup contains an invalid provider scope") from error
        if str(scope) == "system":
            if uid is not None:
                raise BackupError("backup contains an invalid provider credential reference")
        elif str(scope) == "user" and (not uid or uid not in canonical_users):
            raise BackupError("backup contains a foreign provider owner reference")
        if str(keyring_ref) not in allowed_refs:
            raise BackupError("backup contains a forged provider credential reference")
        if (
            not _is_local_provider(is_local, base_url)
            and secrets.get_secret(str(keyring_ref)) is None
        ):
            raise BackupError("backup provider credential is missing on this host")


def _validate_restored_provider_refs_sqlite(database: bytes) -> None:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as handle:
        handle.write(database)
        path = handle.name
    try:
        connection = sqlite3.connect(path)
        try:
            user_ids = {
                str(row[0]) for row in connection.execute("SELECT id FROM users").fetchall()
            }
            records = connection.execute(
                "SELECT id, scope, user_id, keyring_ref, is_local, base_url FROM providers"
            ).fetchall()
        finally:
            connection.close()
    finally:
        Path(path).unlink(missing_ok=True)
    _validate_provider_records(records, user_ids)


def _validate_restored_provider_refs_session(factory: Any) -> None:
    from sqlalchemy import select

    from ..domain.models import Provider, User

    with factory() as session:
        user_ids = {str(uid) for uid in session.scalars(select(User.id))}
        records = [
            (
                row.id,
                row.scope,
                row.user_id,
                row.keyring_ref,
                row.is_local,
                row.base_url,
            )
            for row in session.scalars(select(Provider))
        ]
    _validate_provider_records(records, user_ids)


def _unescape_pg_copy(value: str) -> str | None:
    if value == r"\N":
        return None
    escapes = {
        "b": "\b",
        "f": "\f",
        "n": "\n",
        "r": "\r",
        "t": "\t",
        "v": "\v",
        "\\": "\\",
    }
    out: list[str] = []
    index = 0
    length = len(value)
    while index < length:
        char = value[index]
        if char != "\\" or index + 1 >= length:
            out.append(char)
            index += 1
            continue
        code = value[index + 1]
        if code in escapes:
            out.append(escapes[code])
            index += 2
        elif code in "01234567":
            end = index + 1
            digits = ""
            while end < length and len(digits) < 3 and value[end] in "01234567":
                digits += value[end]
                end += 1
            out.append(chr(int(digits, 8)))
            index = end
        elif code == "x" and index + 2 < length:
            end = index + 2
            digits = ""
            while end < length and len(digits) < 2 and value[end] in "0123456789abcdefABCDEF":
                digits += value[end]
                end += 1
            if digits:
                out.append(chr(int(digits, 16)))
                index = end
            else:
                out.append("x")
                index += 2
        else:
            out.append(code)
            index += 2
    return "".join(out)


def _pg_copy_rows(dump: bytes, tables: tuple[str, ...]) -> dict[str, list[dict[str, str | None]]]:
    """Read selected table rows from a custom-format dump without a server.

    `pg_restore --data-only` renders the archive's COPY blocks locally, so
    validation needs only the client tools + the host keyring (never CREATEDB
    or a maintenance database connection from the DML-only app role).
    """
    with tempfile.NamedTemporaryFile(suffix=".dump", delete=False) as handle:
        handle.write(dump)
        path = handle.name
    try:
        result = subprocess.run(
            [
                "pg_restore",
                "--data-only",
                *[f"--table={table}" for table in tables],
                "--file=-",
                path,
            ],
            capture_output=True,
        )
    except OSError as error:
        raise BackupError("pg_restore is unavailable to validate the backup") from error
    finally:
        Path(path).unlink(missing_ok=True)
    if result.returncode != 0:
        raise BackupError("backup database could not be read for provider validation")
    try:
        text = result.stdout.decode("utf-8")
    except UnicodeDecodeError as error:
        raise BackupError("backup database metadata is not readable") from error
    rows: dict[str, list[dict[str, str | None]]] = {table: [] for table in tables}
    seen: set[str] = set()
    current: str | None = None
    columns: list[str] = []
    for line in text.splitlines():
        if line.startswith("COPY "):
            header = line.removeprefix("COPY ").split(" FROM stdin;", 1)[0].strip()
            table_part, _, columns_part = header.partition("(")
            table = table_part.strip().split(".")[-1].strip('"')
            current = table if table in rows else None
            if current is not None:
                seen.add(current)
                columns = [
                    part.strip().strip('"')
                    for part in columns_part.rstrip(")").split(",")
                    if part.strip()
                ]
            continue
        if current is None:
            continue
        if line == r"\.":
            current = None
            continue
        values = line.split("\t")
        if len(values) != len(columns):
            raise BackupError("backup provider metadata is malformed")
        rows.setdefault(current, []).append(
            dict(zip(columns, (_unescape_pg_copy(value) for value in values), strict=True))
        )
    missing = [table for table in tables if table not in seen]
    if missing:
        raise BackupError("backup database is missing metadata for " + ", ".join(sorted(missing)))
    return rows


def _validate_restored_provider_refs_pg(dump: bytes) -> None:
    """Validate provider/user refs from the dump before the live swap.

    Parses the archive's COPY rows locally with `pg_restore --data-only` and
    applies the same keyring-reference validation as SQLite; no database
    connection or CREATE DATABASE privilege is required, so the production
    DML-only app role can fail closed before touching the live database.
    """
    parsed = _pg_copy_rows(dump, ("users", "providers"))
    user_ids = {str(row["id"]) for row in parsed["users"] if row.get("id") is not None}

    def _bool(value: str | None) -> bool | None:
        if value is None:
            return None
        return value.strip().lower() in {"t", "true", "1", "yes", "on"}

    records = [
        (
            row.get("id"),
            row.get("scope"),
            row.get("user_id"),
            row.get("keyring_ref"),
            _bool(row.get("is_local")),
            row.get("base_url"),
        )
        for row in parsed["providers"]
    ]
    _validate_provider_records(records, user_ids)


def _require_restore_privileges_pg(target_url: str) -> None:
    """Fail closed unless the app connection can run the DDL restore.

    PostgreSQL restore pre-validation no longer needs CREATEDB (it reads the
    dump locally), but the live `pg_restore --clean` still drops and recreates
    schema objects. Under the split deployment the web role is DML-only, so
    check before touching the live database or blobs/markers.
    """
    from sqlalchemy import create_engine, text
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.pool import NullPool

    engine = create_engine(target_url, poolclass=NullPool)
    try:
        with engine.connect() as connection:
            allowed = connection.execute(
                text(
                    "SELECT r.rolsuper OR pg_has_role(r.oid, d.datdba, 'USAGE') "
                    "FROM pg_database d JOIN pg_roles r ON r.rolname = current_user "
                    "WHERE d.datname = current_database()"
                )
            ).scalar()
    except SQLAlchemyError as error:
        raise HTTPException(status_code=503, detail="restore database is unavailable") from error
    finally:
        engine.dispose()
    if not allowed:
        raise HTTPException(
            status_code=503,
            detail=(
                "in-app restore requires database owner privileges; "
                "use the restore runbook or scripts/restore.sh"
            ),
        )


def apply_restore(request: Request, data: bytes) -> dict[str, Any]:
    if len(data) > MAX_UPLOAD:
        raise HTTPException(status_code=422, detail="backup too large")
    try:
        database, blobs = read_archive(data)
        manifest = read_manifest(data)
    except BackupError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if not database_is_healthy(database):
        raise HTTPException(status_code=422, detail="backup database failed integrity check")

    from ..local import head_revision

    expected = head_revision()
    archive_schema = manifest.get("schema")
    if archive_schema != expected:
        if archive_schema is None:
            detail = (
                "backup was created by an earlier release and cannot be restored: "
                "this release uses a new datastore schema"
            )
        else:
            detail = f"backup schema {archive_schema!r} does not match this release ({expected!r})"
        raise HTTPException(status_code=422, detail=detail)
    if database.kind == DB_KIND_SQLITE and sqlite_schema_revision(database.data) != expected:
        raise HTTPException(
            status_code=422, detail="backup database schema does not match this release"
        )
    if database.kind == DB_KIND_SQLITE:
        try:
            _validate_restored_provider_refs_sqlite(database.data)
        except BackupError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    settings = request.app.state.settings
    target_pg = postgres_url(settings.db_url)
    expected_kind = DB_KIND_POSTGRES if target_pg is not None else DB_KIND_SQLITE
    if database.kind != expected_kind:
        raise HTTPException(
            status_code=422, detail="backup database kind does not match this deployment"
        )
    if target_pg is not None:
        try:
            _validate_restored_provider_refs_pg(database.data)
            _require_restore_privileges_pg(target_pg)
        except BackupError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    blobs_root = request.app.state.blobs.local_root().resolve()
    destinations: list[tuple[Path, bytes]] = []
    for rel_path, blob_data in blobs.items():
        target = (blobs_root / rel_path).resolve()
        if not target.is_relative_to(blobs_root) or target == blobs_root:
            raise HTTPException(status_code=422, detail="backup contains an unsafe blob path")
        destinations.append((target, blob_data))

    approvals = getattr(request.app.state, "evidence_approvals", None)
    if approvals is not None:
        approvals.clear()
    _clear_stage_selections(request.app.state)
    # Fail closed for MCP serving for the whole swap/recovery window; only a
    # completed recovery re-enables machine verification/pairing/exchange.
    # Durably invalidate the on-disk restore marker before touching the DB so
    # a failed recovery (or crash/restart before recovery) forces the next
    # ensure_epoch_ready() to bump/revoke even if the restored row matches.
    from ..services.mcp.bindings import invalidate_restore_marker

    def _post_swap_failure_reset(preserve_error: BaseException) -> None:
        request.app.state.mcp_store_ready = False
        try:
            invalidate_restore_marker(settings.data_dir)
        except Exception:
            logging.getLogger(__name__).warning("restore_marker_invalidate_failed")
        try:
            if approvals is not None:
                approvals.clear()
        except Exception:
            logging.getLogger(__name__).warning("restore_approval_clear_failed")
        _reset_stage_after_restore(request, preserve_error=preserve_error)

    try:
        request.app.state.mcp_store_ready = False
        invalidate_restore_marker(settings.data_dir)
        request.app.state.engine.dispose()
        if target_pg is not None:
            # server mode: the dump goes through `pg_restore --clean --if-exists`
            # into the configured database (no file to swap)
            restore_database_pg(target_pg, database.data)
        else:
            settings.db_path.parent.mkdir(parents=True, exist_ok=True)
            for sidecar in (
                settings.db_path.with_name(settings.db_path.name + "-wal"),
                settings.db_path.with_name(settings.db_path.name + "-shm"),
            ):
                sidecar.unlink(missing_ok=True)
            tmp_path = settings.db_path.with_name(settings.db_path.name + ".restore-tmp")
            try:
                tmp_path.write_bytes(database.data)
                os.replace(tmp_path, settings.db_path)
            finally:
                tmp_path.unlink(missing_ok=True)
    except Exception as error:
        _post_swap_failure_reset(error)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "mcp_restore_unavailable",
                "message": "restore swap failed; restart required",
            },
            headers={"Cache-Control": "no-store"},
        ) from error
    from ..ai.decide import clear_decision_resolution_cache

    try:
        clear_decision_resolution_cache()
        for target, blob_data in destinations:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(blob_data)
    except Exception as error:
        _post_swap_failure_reset(error)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "mcp_restore_unavailable",
                "message": "restore preparation failed; restart required",
            },
            headers={"Cache-Control": "no-store"},
        ) from error

    # Restore is the declared D6 exception (reference-architecture §4):
    # an ops action that migrates — the swapped-in DB comes to head before
    # the instance serves it again. The C3 gate allows exactly this site.
    from ..local import run_migrations  # gate-allow: run_migrations (F12 restore)

    try:
        run_migrations(request.app.state.engine)  # gate-allow: run_migrations (F12 restore)
    except Exception as error:
        _post_swap_failure_reset(error)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "mcp_restore_unavailable",
                "message": "restore migration failed; restart required",
            },
            headers={"Cache-Control": "no-store"},
        ) from error
    try:
        _reset_stage_after_restore(request)
    except HTTPException:
        _post_swap_failure_reset(RuntimeError("stage flag reset failed"))
        raise
    except Exception as error:
        _post_swap_failure_reset(error)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "stage_flag_reset_failed",
                "message": "stage flag reset failed; restart required",
            },
            headers={"Cache-Control": "no-store"},
        ) from error

    from sqlalchemy import select, text

    from ..ai.providers import seed_default_task_assignments
    from ..ai.tasks import TASK_DEFS
    from ..domain.models import TaskAssignment

    try:
        with request.app.state.session_factory() as db:
            # identity-auth §6: every restored user keeps a profile — the
            # requester's own identity may not exist in the restored database
            from ..domain.models import User

            for user_id in db.scalars(select(User.id)):
                get_or_create_default(db, user_id)
            for task_def in TASK_DEFS:
                if db.get(TaskAssignment, task_def.task) is None:
                    db.add(
                        TaskAssignment(task=task_def.task, model_id=None, fallback_model_id=None)
                    )
            seed_default_task_assignments(db)
            db.commit()
            count = db.execute(text("SELECT COUNT(*) FROM materials")).one()
        if target_pg is not None:
            try:
                _validate_restored_provider_refs_session(request.app.state.session_factory)
            except BackupError as error:
                _post_swap_failure_reset(error)
                raise HTTPException(status_code=422, detail=str(error)) from error
    except HTTPException:
        raise
    except Exception as error:
        _post_swap_failure_reset(error)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "mcp_restore_unavailable",
                "message": "restore validation failed; restart required",
            },
            headers={"Cache-Control": "no-store"},
        ) from error

    # Plan 258 T3.1 / plan 243 H1B: a restore forces an MCP epoch bump/
    # revocation (and auth session/refresh invalidation) before serving
    # continues — old bindings, replay/pairing/receipt/payload artifacts and
    # auth refresh/session families are rejected, and the shared stage flag
    # is reset off through the owner callback.
    from ..services.mcp.bindings import recover_after_restore
    from ..services.mcp.stage_flag import force_stage_flag_off

    def _stage_snapshot_setter(snapshot: Any) -> None:
        request.app.state.mcp_stage_flag_snapshot = snapshot

    def _stage_flag_callback(session: Any, reason: str) -> bool:
        return force_stage_flag_off(
            session,
            reason=reason,
            audit_mode="savepoint",
            stage_store=getattr(request.app.state, "stage_selections", None),
            snapshot_setter=None,
        )

    try:
        recover_after_restore(
            request.app.state.session_factory,
            data_dir=settings.data_dir,
            manage_stage_flag=True,
            stage_flag_callback=_stage_flag_callback,
            snapshot_setter=_stage_snapshot_setter,
        )
    except Exception as error:
        # Recovery failure after the DB swap must stay fail-closed: MCP
        # verifier/pairing/exchange remain disabled until a successful boot,
        # and the missing marker forces the next boot to bump/revoke.
        _post_swap_failure_reset(error)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "mcp_restore_unavailable",
                "message": "restore recovery failed; restart required",
            },
            headers={"Cache-Control": "no-store"},
        ) from error
    request.app.state.mcp_store_ready = True
    if approvals is not None:
        approvals.clear()
    return {"status": "restored", "materials": int(count[0]), "blobs": len(blobs)}


@router.post("/restore", status_code=200, response_model=RestoreOut)
async def restore_backup(request: Request, file: UploadFile) -> dict[str, Any]:
    return apply_restore(request, await file.read())


@router.post("/{name}/restore", status_code=200, response_model=RestoreOut)
def restore_backup_by_name(name: str, request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    if STAMP_PATTERN.match(name) is None:
        raise HTTPException(status_code=422, detail="invalid backup name")
    path = settings.backups_dir / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="backup not found")
    return apply_restore(request, path.read_bytes())
