import json
import os
import re
import sqlite3
import subprocess
import tempfile
import threading
import zipfile
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any

import structlog
from sqlalchemy.engine import make_url

from ... import __version__
from ...storage.blobs import BlobStore

logger = structlog.get_logger(__name__)


def _local_blob_root(blobs: BlobStore | Path) -> Path:
    """The local blob root, refusing an object-storage backend.

    Backups are a desktop/self-host local-filesystem feature: they tar the
    mounted blob tree. Under ``s3``/``azure_blob`` the provider owns
    durability and there is no local tree to archive (or restore into).
    """
    if isinstance(blobs, BlobStore):
        return blobs.local_root()
    return Path(blobs)


MANIFEST_NAME = "manifest.json"
DB_NAME = "database.sqlite"
DB_NAME_PG = "database.dump"
BLOBS_PREFIX = "blobs/"
BACKUP_FORMAT = "sa-backup/v1"
STAMP_PATTERN = re.compile(r"^(auto|manual)-(\d{8}-\d{6})\.zip$")

DB_KIND_SQLITE = "sqlite"
DB_KIND_POSTGRES = "postgres"


class BackupError(Exception):
    pass


@dataclass
class DatabaseDump:
    """The database member of a backup archive, tagged with its kind."""

    kind: str
    data: bytes


def postgres_url(database_url: str | None) -> str | None:
    """The URL when it targets PostgreSQL, else None (SQLite/file mode)."""
    if database_url is not None and make_url(database_url).get_backend_name() == "postgresql":
        return database_url
    return None


def pg_connection(database_url: str) -> tuple[list[str], dict[str, str]]:
    """Connection args and env for the PostgreSQL client tools (pg_dump & co).

    Host/port/user/database come from the SQLAlchemy URL; the password goes
    into `PGPASSWORD` so it never shows up on a command line.
    """
    url = make_url(database_url)
    args: list[str] = []
    if url.host:
        args += ["-h", url.host]
    if url.port:
        args += ["-p", str(url.port)]
    if url.username:
        args += ["-U", url.username]
    if url.database:
        args += ["-d", url.database]
    env = dict(os.environ)
    if url.password:
        env["PGPASSWORD"] = url.password
    return args, env


def postgres_schema_revision(database_url: str) -> str | None:
    """The datastore's `alembic_version` (best-effort; None when unknown)."""
    args, env = pg_connection(database_url)
    try:
        result = subprocess.run(
            ["psql", "-tAc", "SELECT version_num FROM alembic_version", *args],
            capture_output=True,
            env=env,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    value = result.stdout.decode(errors="replace").strip()
    return value or None


def sqlite_schema_revision(data: bytes) -> str | None:
    """The datastore's `alembic_version` inside a SQLite snapshot."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=True) as handle:
        handle.write(data)
        handle.flush()
        try:
            connection = sqlite3.connect(handle.name)
        except sqlite3.DatabaseError:
            return None
        try:
            row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        except sqlite3.DatabaseError:
            return None
        finally:
            connection.close()
    return str(row[0]) if row else None


def current_schema_revision(db_path: Path, database_url: str | None = None) -> str | None:
    """The live datastore's revision, for the backup manifest (best-effort)."""
    pg_url = postgres_url(database_url)
    if pg_url is not None:
        return postgres_schema_revision(pg_url)
    try:
        return sqlite_schema_revision(Path(db_path).read_bytes())
    except OSError:
        return None


def dump_database_pg(database_url: str) -> bytes:
    """A custom-format (`pg_dump -Fc`) dump of the target database."""
    args, env = pg_connection(database_url)
    result = subprocess.run(["pg_dump", "-Fc", *args], capture_output=True, env=env)
    if result.returncode != 0:
        detail = result.stderr.decode(errors="replace").strip()
        raise BackupError(f"pg_dump failed: {detail}")
    return result.stdout


def restore_database_pg(database_url: str, dump: bytes) -> None:
    """Restore a custom-format dump into the target database.

    `--clean --if-exists` drops the existing objects first, so the archive's
    schema and rows land in an empty-ish database.
    """
    args, env = pg_connection(database_url)
    with tempfile.NamedTemporaryFile(suffix=".dump", delete=False) as handle:
        handle.write(dump)
        path = handle.name
    try:
        result = subprocess.run(
            ["pg_restore", "--clean", "--if-exists", *args, path],
            capture_output=True,
            env=env,
        )
        if result.returncode != 0:
            detail = result.stderr.decode(errors="replace").strip()
            raise BackupError(f"pg_restore failed: {detail}")
    finally:
        Path(path).unlink(missing_ok=True)


@dataclass
class EffectiveBackupSettings:
    auto: bool
    interval_hours: int
    keep_daily: int
    keep_weekly: int
    sync_dir: str | None


@dataclass
class BackupSettingsOverride:
    auto: bool | None = None
    interval_hours: int | None = None
    keep_daily: int | None = None
    keep_weekly: int | None = None
    sync_dir: str | None = None


def _settings_path(settings_dir: Path) -> Path:
    return settings_dir / "backup-settings.json"


def load_effective_settings(
    defaults: EffectiveBackupSettings, settings_dir: Path
) -> EffectiveBackupSettings:
    path = _settings_path(settings_dir)
    if not path.is_file():
        return defaults
    try:
        raw = json.loads(path.read_text())
    except ValueError:
        return defaults
    fields = asdict(defaults)
    for key in fields:
        if key in raw and raw[key] is not None:
            fields[key] = raw[key]
    fields["sync_dir"] = fields["sync_dir"] or None
    return EffectiveBackupSettings(**fields)


def store_settings_override(
    override: BackupSettingsOverride, settings_dir: Path
) -> EffectiveBackupSettings:
    path = _settings_path(settings_dir)
    current: dict[str, Any] = {}
    if path.is_file():
        with suppress(ValueError):
            current = json.loads(path.read_text())
    for key, value in asdict(override).items():
        if value is not None:
            current[key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(current, indent=2))
    return load_effective_settings(
        EffectiveBackupSettings(
            auto=True, interval_hours=24, keep_daily=14, keep_weekly=8, sync_dir=None
        ),
        settings_dir,
    )


def _snapshot_database(db_path: Path) -> bytes:
    target = db_path.with_suffix(".snapshot.db")
    source = sqlite3.connect(str(db_path))
    try:
        backup = sqlite3.connect(str(target))
        try:
            source.backup(backup)
            backup.execute("PRAGMA journal_mode=DELETE")
            backup.commit()
        finally:
            backup.close()
    finally:
        source.close()
    data = target.read_bytes()
    target.unlink(missing_ok=True)
    return data


def build_backup(
    db_path: Path, blobs: BlobStore | Path, *, database_url: str | None = None
) -> bytes:
    """Build a `sa-backup/v1` archive.

    The database member depends on the dialect: SQLite deployments get the
    online-backup snapshot as `database.sqlite`, PostgreSQL deployments a
    `pg_dump -Fc` payload as `database.dump`. Manifest and blob handling are
    shared. Blob bytes are local-filesystem only; an object-storage backend
    raises ``UnsupportedOperation``.
    """
    blobs_dir = _local_blob_root(blobs)
    manifest = {
        "format": BACKUP_FORMAT,
        "app_version": __version__,
        "schema": current_schema_revision(db_path, database_url),
        "created_at": datetime.now(UTC).isoformat(),
    }
    pg_url = postgres_url(database_url)
    if pg_url is not None:
        db_member, db_bytes = DB_NAME_PG, dump_database_pg(pg_url)
    else:
        db_member, db_bytes = DB_NAME, _snapshot_database(db_path)
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST_NAME, json.dumps(manifest))
        archive.writestr(db_member, db_bytes)
        blobs = Path(blobs_dir)
        if blobs.is_dir():
            for path in sorted(blobs.rglob("*")):
                if path.is_file():
                    rel = path.relative_to(blobs).as_posix()
                    archive.writestr(f"{BLOBS_PREFIX}{rel}", path.read_bytes())
    return buffer.getvalue()


def _safe_blob_member(name: str) -> str | None:
    """The blob's relative path, or None when the archive smuggles a traversal."""
    rel = name[len(BLOBS_PREFIX) :]
    if not rel or "\\" in rel or "\x00" in rel:
        return None
    path = PurePosixPath(rel)
    if path.is_absolute() or any(part in ("..", ".") for part in path.parts):
        return None
    return path.as_posix()


def _manifest_of(archive: zipfile.ZipFile, names: list[str]) -> dict[str, Any]:
    if MANIFEST_NAME not in names:
        raise BackupError("backup archive is incomplete")
    try:
        manifest = json.loads(archive.read(MANIFEST_NAME))
    except ValueError as error:
        raise BackupError("unreadable manifest") from error
    if not isinstance(manifest, dict) or manifest.get("format") != BACKUP_FORMAT:
        raise BackupError("unsupported backup format")
    return manifest


def read_manifest(data: bytes) -> dict[str, Any]:
    """The archive's manifest (format-validated), for pre-flight checks."""
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile as error:
        raise BackupError("not a backup archive") from error
    return _manifest_of(archive, archive.namelist())


def read_archive(data: bytes) -> tuple[DatabaseDump, dict[str, bytes]]:
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile as error:
        raise BackupError("not a backup archive") from error
    names = archive.namelist()
    _manifest_of(archive, names)
    if DB_NAME_PG in names:
        database = DatabaseDump(DB_KIND_POSTGRES, archive.read(DB_NAME_PG))
    elif DB_NAME in names:
        database = DatabaseDump(DB_KIND_SQLITE, archive.read(DB_NAME))
    else:
        raise BackupError("backup archive is incomplete")
    blobs: dict[str, bytes] = {}
    for name in names:
        if name.startswith(BLOBS_PREFIX) and not name.endswith("/"):
            rel_path = _safe_blob_member(name)
            if rel_path is None:
                raise BackupError("backup archive contains an unsafe path")
            blobs[rel_path] = archive.read(name)
    return database, blobs


def _sqlite_is_healthy(database: bytes) -> bool:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=True) as handle:
        handle.write(database)
        handle.flush()
        try:
            connection = sqlite3.connect(handle.name)
        except sqlite3.DatabaseError:
            return False
        try:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()
            if not integrity or integrity[0] != "ok":
                return False
            version = connection.execute("SELECT version_num FROM alembic_version").fetchone()
            return version is not None
        except sqlite3.DatabaseError:
            return False
        finally:
            connection.close()


def _pg_is_healthy(database: bytes) -> bool:
    """A custom-format dump is healthy when `pg_restore` can read its table of
    contents (exit 0)."""
    with tempfile.NamedTemporaryFile(suffix=".dump", delete=False) as handle:
        handle.write(database)
        path = handle.name
    try:
        result = subprocess.run(["pg_restore", "--list", path], capture_output=True)
        return result.returncode == 0
    finally:
        Path(path).unlink(missing_ok=True)


def database_is_healthy(database: DatabaseDump) -> bool:
    if database.kind == DB_KIND_POSTGRES:
        return _pg_is_healthy(database.data)
    return _sqlite_is_healthy(database.data)


def validate_backup_file(path: Path) -> bool:
    try:
        database, _blobs = read_archive(path.read_bytes())
    except (BackupError, OSError):
        return False
    return database_is_healthy(database)


def create_backup(
    db_path: Path,
    blobs: BlobStore | Path,
    target_dir: Path,
    prefix: str = "auto",
    now: datetime | None = None,
    *,
    database_url: str | None = None,
) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
    path = target_dir / f"{prefix}-{stamp}.zip"
    data = build_backup(db_path, blobs, database_url=database_url)
    path.write_bytes(data)
    if not validate_backup_file(path):
        path.unlink(missing_ok=True)
        raise BackupError("backup failed validation after write")
    return path


def _parse_stamp(path: Path) -> datetime | None:
    match = STAMP_PATTERN.match(path.name)
    if match is None:
        return None
    try:
        return datetime.strptime(match.group(2), "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None


def apply_retention(target_dir: Path, keep_daily: int, keep_weekly: int) -> list[Path]:
    if not target_dir.is_dir():
        return []
    stamped = sorted(
        ((path, stamp) for path in target_dir.iterdir() if (stamp := _parse_stamp(path))),
        key=lambda entry: entry[1],
        reverse=True,
    )
    keep: set[Path] = {path for path, _ in stamped[: max(0, keep_daily)]}
    weekly: dict[tuple[int, int], Path] = {}
    for path, stamp in stamped[max(0, keep_daily) :]:
        week = (stamp.isocalendar()[0], stamp.isocalendar()[1])
        weekly.setdefault(week, path)
    for week in list(weekly)[: max(0, keep_weekly)]:
        keep.add(weekly[week])
    removed: list[Path] = []
    for path, _stamp in stamped:
        if path not in keep:
            with suppress(OSError):
                path.unlink()
            removed.append(path)
    return removed


def list_backups(target_dir: Path) -> list[dict[str, Any]]:
    if not target_dir.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    for path in target_dir.iterdir():
        stamp = _parse_stamp(path)
        if stamp is None:
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        entries.append({"name": path.name, "size": size, "created_at": stamp.isoformat()})
    entries.sort(key=lambda entry: entry["created_at"], reverse=True)
    return entries


def last_backup_time(target_dir: Path) -> datetime | None:
    stamps = (
        [stamp for path in target_dir.iterdir() if (stamp := _parse_stamp(path))]
        if target_dir.is_dir()
        else []
    )
    return max(stamps) if stamps else None


def sync_to_dir(path: Path, sync_dir: Path) -> Path:
    sync_dir.mkdir(parents=True, exist_ok=True)
    target = sync_dir / path.name
    temp = sync_dir / f".{path.name}.part"
    temp.write_bytes(path.read_bytes())
    temp.replace(target)
    return target


def _corrupt_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S")


def boot_integrity_check(
    db_path: Path,
    backups_dir: Path,
    blobs: BlobStore | Path,
    *,
    database_url: str | None = None,
) -> dict[str, Any] | None:
    """SQLite-only boot repair: quarantine a corrupt database file and put the
    newest healthy backup in its place.

    On PostgreSQL there is no database file to quarantine, so the check is
    skipped (server-mode databases are repaired through `pg_restore`, not by
    swapping files at boot).
    """
    if postgres_url(database_url) is not None:
        logger.info("boot_integrity_check_skipped", reason="postgres")
        return None

    def database_ok(path: Path) -> bool:
        try:
            connection = sqlite3.connect(str(path))
        except sqlite3.DatabaseError:
            return False
        try:
            row = connection.execute("PRAGMA integrity_check").fetchone()
            if bool(row) and row[0] == "ok":
                return True
            # FTS5 can report a malformed inverted index while every ordinary
            # table is intact. Rebuild the known FTS indexes before paying the
            # much larger cost of quarantining the whole datastore.
            if row and "malformed inverted index for FTS5" in str(row[0]):
                for table in ("material_fts", "material_fts_trigram"):
                    try:
                        connection.execute(
                            f"INSERT INTO {table}({table}) VALUES('rebuild')"
                        )
                    except sqlite3.DatabaseError:
                        continue
                connection.commit()
                try:
                    # Rebuild alone can leave the trigram shadow pages in a
                    # state that re-reports malformed on the next connection;
                    # compact once so the repair survives the boot.
                    connection.execute("VACUUM")
                except sqlite3.DatabaseError:
                    pass
                row = connection.execute("PRAGMA integrity_check").fetchone()
                return bool(row) and row[0] == "ok"
            return False
        except sqlite3.DatabaseError:
            return False
        finally:
            connection.close()

    existed = db_path.exists()
    if existed and database_ok(db_path):
        return None

    recovery: dict[str, Any] = {
        "at": datetime.now(UTC).isoformat(),
        "from_backup": None,
    }
    if db_path.exists():
        quarantine = db_path.with_name(f"corrupt-{_corrupt_stamp()}.db")
        with suppress(OSError):
            db_path.replace(quarantine)
        for sidecar in ("-wal", "-shm"):
            with suppress(OSError):
                db_path.with_name(db_path.name + sidecar).unlink()
        recovery["quarantined"] = quarantine.name

    candidates = []
    if backups_dir.is_dir():
        for path in backups_dir.iterdir():
            if _parse_stamp(path) is not None:
                candidates.append(path)
    candidates.sort(key=lambda path: path.name, reverse=True)
    from ...local import head_revision

    expected_schema = head_revision()
    for candidate in candidates:
        try:
            payload = candidate.read_bytes()
            database, archive_blobs = read_archive(payload)
            manifest = read_manifest(payload)
        except (BackupError, OSError):
            continue
        if manifest.get("schema") != expected_schema:
            continue
        if database.kind != DB_KIND_SQLITE:
            continue
        if not database_is_healthy(database):
            continue
        db_path.parent.mkdir(parents=True, exist_ok=True)
        db_path.write_bytes(database.data)
        blobs_dir = _local_blob_root(blobs)
        blobs_root = blobs_dir.resolve()
        for rel, data in archive_blobs.items():
            target = (blobs_dir / rel).resolve()
            if not target.is_relative_to(blobs_root) or target == blobs_root:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        recovery["from_backup"] = candidate.name
        break

    if not existed and recovery["from_backup"] is None:
        # No sqlite database file and nothing sqlite-shaped to restore: a
        # fresh install (or a PostgreSQL deployment reached without a URL).
        logger.info("boot_integrity_check_skipped", reason="no_sqlite_database")
        return None

    recovery_path = backups_dir.parent / "last-recovery.json"
    recovery_path.parent.mkdir(parents=True, exist_ok=True)
    recovery_path.write_text(json.dumps(recovery, indent=2))
    if recovery.get("quarantined") and recovery.get("from_backup") is None:
        # Do not let create_app continue onto an empty file and fail later in
        # startup seeds with a misleading "no such table" traceback.
        raise BackupError(
            "The local datastore was quarantined because it is corrupt, but no "
            "healthy backup at the current schema was found. Restore a backup "
            "or recreate the database with `cd backend && uv run alembic "
            "upgrade head` before starting the app."
        )
    return recovery


class BackupScheduler:
    def __init__(
        self,
        settings_provider: Callable[[], EffectiveBackupSettings],
        db_path: Path,
        blobs: BlobStore | Path,
        backups_dir: Path,
        publish: Callable[[str, dict[str, Any]], None] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        startup_delay_sec: float = 60.0,
        *,
        database_url: str | None = None,
    ) -> None:
        self._settings_provider = settings_provider
        self._db_path = Path(db_path)
        self._blobs = blobs
        self._backups_dir = Path(backups_dir)
        self._publish = publish
        self._clock = clock
        self._startup_delay = startup_delay_sec
        self._database_url = database_url
        self._stop = threading.Event()
        self._cycle = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="backup-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._cycle.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def wake(self) -> None:
        self._cycle.set()

    def _run(self) -> None:
        self._stop.wait(self._startup_delay)
        while not self._stop.is_set():
            effective = self._settings_provider()
            if effective.auto:
                with suppress(Exception):
                    self.run_once(prefix="auto")
                self._stop.wait(self._check_interval_sec(effective))
            else:
                self._cycle.wait(30)
                self._cycle.clear()

    @staticmethod
    def _check_interval_sec(effective: EffectiveBackupSettings) -> float:
        return max(300.0, effective.interval_hours * 3600 / 2)

    def run_once(self, prefix: str = "auto") -> Path | None:
        effective = self._settings_provider()
        if prefix == "auto" and not effective.auto:
            return None
        if prefix == "auto":
            latest = last_backup_time(self._backups_dir)
            if latest is not None:
                due_after = latest + timedelta(hours=effective.interval_hours)
                if self._clock() < due_after:
                    return None
        with self._lock:
            path = create_backup(
                self._db_path,
                self._blobs,
                self._backups_dir,
                prefix=prefix,
                now=self._clock(),
                database_url=self._database_url,
            )
            apply_retention(self._backups_dir, effective.keep_daily, effective.keep_weekly)
            if effective.sync_dir:
                sync_dir = Path(effective.sync_dir).expanduser()
                sync_to_dir(path, sync_dir)
                apply_retention(sync_dir, effective.keep_daily, effective.keep_weekly)
        if self._publish is not None:
            self._publish(
                "backups",
                {"event": "created", "name": path.name, "prefix": prefix},
            )
        return path
