"""Local MCP stage discovery file, capability handshake and platform checks.

Plan 243 H1B. The discovery file lives outside ``SA_DATA_DIR`` in a
canonical per-user runtime directory (ignoring ``XDG_RUNTIME_DIR``), carries
a per-boot capability (never a binding token) at mode 0600, and is validated
with loopback-only hosts, atomic replacement and Linux ``/proc`` process
identity (macOS capability/HMAC fallback; Windows unsupported in v1).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nx_auth.shell import is_loopback_host

ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1"})
SUPPORTED_PLATFORMS = frozenset({"linux", "darwin"})
DISCOVERY_FILE_PREFIX = "stage-"
DISCOVERY_FILE_SUFFIX = ".json"
DISCOVERY_MAX_BYTES = 1024
DISCOVERY_FILE_MODE = 0o600
RUNTIME_DIR_MODE = 0o700
HANDSHAKE_NONCE_TTL_SECONDS = 30.0
HANDSHAKE_CACHE_MAX = 256
HANDSHAKE_PROOF_TTL_SECONDS = 30.0

_HANDSHAKE_RE = re.compile(r"^[A-Za-z0-9_-]{32,64}$")
_CAPABILITY_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
_BOOT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
_DATA_FIELDS = frozenset(
    {
        "v",
        "transport",
        "host",
        "port",
        "pid",
        "boot_id",
        "started_at",
        "executable",
        "data_dir_hash",
        "capability",
    }
)


class StageDiscoveryError(RuntimeError):
    """Fail-closed discovery/handshake error with a fixed content-free code."""

    code = "stage_unavailable"


class UnsupportedPlatformError(StageDiscoveryError):
    """Windows is unsupported for local stage discovery in H1B v1."""


def current_platform(platform: str | None = None) -> str:
    return (platform if platform is not None else sys.platform).lower()


def is_supported_platform(platform: str | None = None) -> bool:
    return current_platform(platform) in SUPPORTED_PLATFORMS


def _require_supported(platform: str | None = None) -> str:
    value = current_platform(platform)
    if not is_supported_platform(platform):
        raise UnsupportedPlatformError("stage discovery unsupported on this platform")
    return value


def _uid() -> int:
    getter = getattr(os, "getuid", None)
    if getter is None:
        raise UnsupportedPlatformError("stage discovery needs a POSIX uid")
    return int(getter())


def canonical_json_bytes(payload: Any) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def hmac_hex(secret: str, payload: Any) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        canonical_json_bytes(payload),
        hashlib.sha256,
    ).hexdigest()


def compute_server_proof(
    capability: str,
    *,
    nonce: str,
    boot_id: str,
    pid: int,
    started_at: str,
    executable: str,
) -> str:
    return hmac_hex(
        capability,
        {
            "domain": "stage-server-proof",
            "v": 1,
            "nonce": nonce,
            "boot_id": boot_id,
            "pid": pid,
            "started_at": started_at,
            "executable": executable,
        },
    )


def compute_client_proof(
    capability: str,
    *,
    server_nonce: str,
    client_nonce: str,
) -> str:
    return hmac_hex(
        capability,
        {
            "domain": "stage-client-proof",
            "v": 1,
            "server_nonce": server_nonce,
            "client_nonce": client_nonce,
        },
    )


def valid_handshake_token(value: Any) -> bool:
    return isinstance(value, str) and _HANDSHAKE_RE.fullmatch(value) is not None


def loopback_peer_allowed(client: Any) -> bool:
    if not isinstance(client, (tuple, list)) or not client:
        return False
    host = client[0]
    return isinstance(host, str) and host in ALLOWED_LOOPBACK_HOSTS


def loopback_host_header_allowed(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    host = value.strip().lower()
    if not host or not is_loopback_host(host):
        return False
    if host.startswith("["):
        end = host.find("]")
        if end == -1:
            return False
        hostname = host[1:end]
    elif host.count(":") == 1:
        hostname = host.rsplit(":", 1)[0]
    else:
        hostname = host
    return hostname in ALLOWED_LOOPBACK_HOSTS


def resolved_data_dir(data_dir: Path | str) -> Path:
    return Path(data_dir).expanduser().resolve()


def data_dir_hash(data_dir: Path | str) -> str:
    resolved = resolved_data_dir(data_dir)
    return hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()


def discovery_filename(data_dir: Path | str, *, uid: int | None = None) -> str:
    owner = _uid() if uid is None else uid
    return f"{DISCOVERY_FILE_PREFIX}{data_dir_hash(data_dir)[:16]}-{owner}{DISCOVERY_FILE_SUFFIX}"


def _run_user_runtime_candidate(uid: int) -> Path | None:
    if not sys.platform.startswith("linux"):
        return None
    candidate = Path(f"/run/user/{uid}/study-assistant")
    try:
        info = candidate.lstat()
    except OSError:
        return None
    if (
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == uid
        and stat.S_IMODE(info.st_mode) == RUNTIME_DIR_MODE
    ):
        return candidate
    return None


def _runtime_base_dir(data_dir: Path | str, *, platform: str | None = None) -> Path:
    value = _require_supported(platform)
    uid = _uid()
    if value == "darwin":
        runtime = Path.home() / "Library" / "Application Support" / "StudyAssistant-runtime"
    elif value == "linux":
        candidate = _run_user_runtime_candidate(uid)
        if candidate is not None:
            runtime = candidate
        else:
            runtime = Path.home() / ".local" / "state" / "study-assistant" / "runtime"
    else:
        raise UnsupportedPlatformError("stage discovery unsupported on this platform")
    resolved_runtime = runtime.resolve()
    resolved_data = resolved_data_dir(data_dir)
    if resolved_runtime == resolved_data or resolved_runtime.is_relative_to(resolved_data):
        raise StageDiscoveryError("runtime directory must be outside the data directory")
    return runtime


def _verify_runtime_dir(path: Path, *, uid: int) -> Path:
    try:
        info = path.lstat()
    except OSError as error:
        raise StageDiscoveryError("runtime directory unavailable") from error
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:
        raise StageDiscoveryError("runtime directory ownership/mode invalid")
    if stat.S_IMODE(info.st_mode) != RUNTIME_DIR_MODE:
        raise StageDiscoveryError("runtime directory mode invalid")
    return path


def runtime_dir(
    data_dir: Path | str,
    *,
    create: bool = False,
    platform: str | None = None,
) -> Path:
    uid = _uid()
    runtime = _runtime_base_dir(data_dir, platform=platform)
    if create:
        try:
            runtime.mkdir(parents=True, mode=RUNTIME_DIR_MODE, exist_ok=True)
        except OSError as error:
            raise StageDiscoveryError("runtime directory unavailable") from error
    return _verify_runtime_dir(runtime, uid=uid)


def discovery_path(
    data_dir: Path | str,
    *,
    create_runtime: bool = False,
    platform: str | None = None,
    uid: int | None = None,
) -> Path:
    owner = _uid() if uid is None else uid
    directory = runtime_dir(data_dir, create=create_runtime, platform=platform)
    return directory / discovery_filename(data_dir, uid=owner)


@dataclass(frozen=True)
class ProcessIdentity:
    pid: int
    started_at: str
    executable: str


def _linux_identity(pid: int) -> ProcessIdentity:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError as error:
        raise StageDiscoveryError("process identity unavailable") from error
    end = raw.rfind(")")
    if end == -1:
        raise StageDiscoveryError("process identity malformed")
    fields = raw[end + 1 :].split()
    if len(fields) <= 19 or not fields[19].isdigit():
        raise StageDiscoveryError("process start time unavailable")
    try:
        executable = os.readlink(f"/proc/{pid}/exe")
    except OSError as error:
        raise StageDiscoveryError("process executable unavailable") from error
    if not os.path.isabs(executable):
        raise StageDiscoveryError("process executable invalid")
    canonical = os.path.realpath(executable)
    return ProcessIdentity(pid=pid, started_at=fields[19], executable=canonical)


def process_identity(
    pid: int | None = None,
    *,
    platform: str | None = None,
) -> ProcessIdentity:
    value = _require_supported(platform)
    target_pid = os.getpid() if pid is None else int(pid)
    if target_pid <= 0:
        raise StageDiscoveryError("process id invalid")
    if value == "linux":
        return _linux_identity(target_pid)
    if value == "darwin":
        return ProcessIdentity(
            pid=target_pid,
            started_at="",
            executable=os.path.realpath(sys.executable),
        )
    raise UnsupportedPlatformError("stage discovery unsupported on this platform")


def process_alive(pid: int, *, platform: str | None = None) -> bool:
    value = current_platform(platform)
    if value == "linux":
        try:
            _linux_identity(pid)
        except StageDiscoveryError:
            return False
        return True
    if value == "darwin":
        try:
            os.kill(int(pid), 0)
        except OSError:
            return False
        return True
    return False


def validate_process_identity(
    *,
    pid: int,
    started_at: str,
    executable: str,
    platform: str | None = None,
) -> bool:
    value = current_platform(platform)
    if not is_supported_platform(platform):
        return False
    if value == "linux":
        try:
            actual = _linux_identity(pid)
        except StageDiscoveryError:
            return False
        return actual.started_at == started_at and actual.executable == os.path.realpath(executable)
    if value == "darwin":
        return process_alive(pid, platform=platform)
    return False


@dataclass(frozen=True)
class StageDiscovery:
    path: Path
    host: str
    port: int
    pid: int
    boot_id: str
    started_at: str
    executable: str
    data_dir_hash: str
    capability: str


def _validate_payload(
    payload: Any, *, data_dir: Path | str, platform: str | None = None
) -> dict[str, Any]:
    kernel_platform = current_platform(platform)
    if kernel_platform not in SUPPORTED_PLATFORMS:
        raise StageDiscoveryError("discovery platform invalid")
    if not isinstance(payload, dict) or set(payload) != _DATA_FIELDS:
        raise StageDiscoveryError("discovery payload shape invalid")
    if payload.get("v") != 1 or isinstance(payload.get("v"), bool):
        raise StageDiscoveryError("discovery version invalid")
    if payload.get("transport") != "loopback":
        raise StageDiscoveryError("discovery transport invalid")
    host = payload.get("host")
    if not isinstance(host, str) or host not in ALLOWED_LOOPBACK_HOSTS:
        raise StageDiscoveryError("discovery host invalid")
    port = payload.get("port")
    if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
        raise StageDiscoveryError("discovery port invalid")
    pid = payload.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        raise StageDiscoveryError("discovery pid invalid")
    boot_id = payload.get("boot_id")
    if not isinstance(boot_id, str) or _BOOT_ID_RE.fullmatch(boot_id) is None:
        raise StageDiscoveryError("discovery boot id invalid")
    started_at = payload.get("started_at")
    if not isinstance(started_at, str) or len(started_at) > 64:
        raise StageDiscoveryError("discovery start time invalid")
    if kernel_platform == "linux" and not started_at.isdigit():
        raise StageDiscoveryError("discovery start time invalid")
    if kernel_platform == "darwin" and started_at != "":
        raise StageDiscoveryError("discovery start time invalid")
    executable = payload.get("executable")
    if not isinstance(executable, str) or not os.path.isabs(executable):
        raise StageDiscoveryError("discovery executable invalid")
    if os.path.realpath(executable) != executable:
        raise StageDiscoveryError("discovery executable not canonical")
    expected_hash = data_dir_hash(data_dir)
    if payload.get("data_dir_hash") != expected_hash:
        raise StageDiscoveryError("discovery data dir hash mismatch")
    capability = payload.get("capability")
    if not isinstance(capability, str) or _CAPABILITY_RE.fullmatch(capability) is None:
        raise StageDiscoveryError("discovery capability invalid")
    return payload


def _open_readonly_discovery(path: Path, uid: int) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as error:
        raise StageDiscoveryError("discovery file unavailable") from error
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != uid:
            raise StageDiscoveryError("discovery file ownership invalid")
        if stat.S_IMODE(info.st_mode) != DISCOVERY_FILE_MODE:
            raise StageDiscoveryError("discovery file mode invalid")
        if info.st_size > DISCOVERY_MAX_BYTES:
            raise StageDiscoveryError("discovery file too large")
        chunks = bytearray()
        while len(chunks) <= DISCOVERY_MAX_BYTES:
            piece = os.read(fd, DISCOVERY_MAX_BYTES + 1 - len(chunks))
            if not piece:
                break
            chunks.extend(piece)
        if len(chunks) > DISCOVERY_MAX_BYTES:
            raise StageDiscoveryError("discovery file too large")
        return bytes(chunks)
    finally:
        os.close(fd)


def _parse_discovery_bytes(raw: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise StageDiscoveryError("discovery file malformed") from error
    if not isinstance(payload, dict):
        raise StageDiscoveryError("discovery file malformed")
    return payload


def read_discovery(
    data_dir: Path | str,
    *,
    platform: str | None = None,
    validate_process: bool = True,
) -> StageDiscovery:
    value = _require_supported(platform)
    uid = _uid()
    path = discovery_path(data_dir, create_runtime=False, platform=platform, uid=uid)
    raw = _open_readonly_discovery(path, uid)
    payload = _validate_payload(_parse_discovery_bytes(raw), data_dir=data_dir, platform=platform)
    if validate_process and value == "linux":
        if not validate_process_identity(
            pid=int(payload["pid"]),
            started_at=str(payload["started_at"]),
            executable=str(payload["executable"]),
            platform=platform,
        ):
            raise StageDiscoveryError("discovery process identity mismatch")
    elif (
        validate_process
        and value == "darwin"
        and not process_alive(int(payload["pid"]), platform=platform)
    ):
        raise StageDiscoveryError("discovery process not running")
    return StageDiscovery(
        path=path,
        host=str(payload["host"]),
        port=int(payload["port"]),
        pid=int(payload["pid"]),
        boot_id=str(payload["boot_id"]),
        started_at=str(payload["started_at"]),
        executable=str(payload["executable"]),
        data_dir_hash=str(payload["data_dir_hash"]),
        capability=str(payload["capability"]),
    )


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    raw = canonical_json_bytes(payload)
    if len(raw) > DISCOVERY_MAX_BYTES:
        raise StageDiscoveryError("discovery payload too large")
    temp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(8)}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(temp, flags, DISCOVERY_FILE_MODE)
    try:
        written = 0
        while written < len(raw):
            written += os.write(fd, raw[written:])
        os.fsync(fd)
    except OSError as error:
        os.close(fd)
        temp.unlink(missing_ok=True)
        raise StageDiscoveryError("discovery write failed") from error
    os.close(fd)
    try:
        os.replace(temp, path)
    except OSError as error:
        temp.unlink(missing_ok=True)
        raise StageDiscoveryError("discovery replace failed") from error
    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        dir_fd = os.open(path.parent, dir_flags)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def _safe_target_absent_or_owned(path: Path, uid: int) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    except OSError as error:
        raise StageDiscoveryError("discovery file unavailable") from error
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != uid
        or stat.S_IMODE(info.st_mode) != DISCOVERY_FILE_MODE
    ):
        raise StageDiscoveryError("discovery file ownership/mode invalid")


def cleanup_stale_discovery(
    data_dir: Path | str,
    *,
    current_boot_id: str | None = None,
    platform: str | None = None,
) -> list[Path]:
    _require_supported(platform)
    uid = _uid()
    try:
        directory = runtime_dir(data_dir, create=False, platform=platform)
    except StageDiscoveryError:
        return []
    removed: list[Path] = []
    own_name = discovery_filename(data_dir, uid=uid)
    prefix = DISCOVERY_FILE_PREFIX
    for candidate in sorted(directory.iterdir()):
        if not (
            candidate.name.startswith(prefix) and candidate.name.endswith(DISCOVERY_FILE_SUFFIX)
        ):
            continue
        try:
            info = candidate.lstat()
        except OSError:
            continue
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != uid
            or stat.S_IMODE(info.st_mode) != DISCOVERY_FILE_MODE
        ):
            continue
        is_own = candidate.name == own_name
        try:
            payload = _parse_discovery_bytes(_open_readonly_discovery(candidate, uid))
            pid = int(payload.get("pid", 0))
            boot_id = str(payload.get("boot_id", ""))
            started_at = str(payload.get("started_at", ""))
            executable = str(payload.get("executable", ""))
        except (StageDiscoveryError, TypeError, ValueError):
            if is_own:
                candidate.unlink(missing_ok=True)
                removed.append(candidate)
            continue
        alive = process_alive(pid, platform=platform) and validate_process_identity(
            pid=pid,
            started_at=started_at,
            executable=executable,
            platform=platform,
        )
        stale = not alive
        if is_own and current_boot_id is not None and boot_id != current_boot_id:
            stale = True
        if stale:
            candidate.unlink(missing_ok=True)
            removed.append(candidate)
    return removed


def write_discovery(
    data_dir: Path | str,
    *,
    host: str,
    port: int,
    boot_id: str,
    capability: str,
    pid: int | None = None,
    started_at: str | None = None,
    executable: str | None = None,
    platform: str | None = None,
) -> StageDiscovery:
    value = _require_supported(platform)
    uid = _uid()
    if host not in ALLOWED_LOOPBACK_HOSTS:
        raise StageDiscoveryError("discovery host must be exact loopback")
    if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
        raise StageDiscoveryError("discovery port invalid")
    if not isinstance(boot_id, str) or _BOOT_ID_RE.fullmatch(boot_id) is None:
        raise StageDiscoveryError("boot id invalid")
    if not isinstance(capability, str) or _CAPABILITY_RE.fullmatch(capability) is None:
        raise StageDiscoveryError("capability invalid")
    identity = process_identity(pid, platform=platform)
    if started_at is not None:
        identity = ProcessIdentity(
            pid=identity.pid,
            started_at=started_at,
            executable=identity.executable,
        )
    if executable is not None:
        identity = ProcessIdentity(
            pid=identity.pid,
            started_at=identity.started_at,
            executable=os.path.realpath(executable),
        )
    if value == "linux" and not identity.started_at.isdigit():
        raise StageDiscoveryError("start time invalid")
    payload = {
        "v": 1,
        "transport": "loopback",
        "host": host,
        "port": port,
        "pid": identity.pid,
        "boot_id": boot_id,
        "started_at": identity.started_at,
        "executable": identity.executable,
        "data_dir_hash": data_dir_hash(data_dir),
        "capability": capability,
    }
    _validate_payload(payload, data_dir=data_dir, platform=platform)
    path = discovery_path(data_dir, create_runtime=True, platform=platform, uid=uid)
    cleanup_stale_discovery(data_dir, current_boot_id=boot_id, platform=platform)
    _safe_target_absent_or_owned(path, uid)
    _atomic_write(path, payload)
    return StageDiscovery(
        path=path,
        host=host,
        port=port,
        pid=identity.pid,
        boot_id=boot_id,
        started_at=identity.started_at,
        executable=identity.executable,
        data_dir_hash=str(payload["data_dir_hash"]),
        capability=capability,
    )


def remove_discovery(
    data_dir: Path | str,
    *,
    boot_id: str,
    platform: str | None = None,
) -> bool:
    if not is_supported_platform(platform):
        return False
    uid = _uid()
    try:
        path = discovery_path(data_dir, create_runtime=False, platform=platform, uid=uid)
        info = path.lstat()
    except (OSError, StageDiscoveryError):
        return False
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != uid
        or stat.S_IMODE(info.st_mode) != DISCOVERY_FILE_MODE
    ):
        return False
    try:
        payload = _parse_discovery_bytes(_open_readonly_discovery(path, uid))
    except StageDiscoveryError:
        return False
    if str(payload.get("boot_id", "")) != boot_id:
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


def new_boot_id() -> str:
    return secrets.token_urlsafe(16)


def new_capability() -> str:
    return secrets.token_urlsafe(32)


def new_handshake_nonce() -> str:
    return secrets.token_urlsafe(24)


@dataclass
class HandshakeEntry:
    server_nonce: str
    client_nonce: str
    connection_key: tuple[str, int]
    issued_at: float


class HandshakeNonceCache:
    """Bounded single-use server nonce cache with 30 s TTL and oldest eviction.

    Aborted handshakes have no ASGI disconnect hook here: they remain bounded
    only by the per-connection entry TTL/cap and are cleared on app exit.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = HANDSHAKE_NONCE_TTL_SECONDS,
        max_entries: int = HANDSHAKE_CACHE_MAX,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._ttl = float(ttl_seconds)
        self._max = int(max_entries)
        self._clock: Callable[[], float] = clock if clock is not None else time.monotonic
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, HandshakeEntry] = OrderedDict()

    def _prune_locked(self, now: float) -> None:
        expired = [key for key, entry in self._entries.items() if now - entry.issued_at > self._ttl]
        for key in expired:
            self._entries.pop(key, None)
        while len(self._entries) > self._max:
            self._entries.popitem(last=False)

    def issue(
        self,
        *,
        server_nonce: str,
        client_nonce: str,
        connection_key: tuple[str, int],
        now: float | None = None,
    ) -> None:
        current = float(now) if now is not None else float(self._clock())
        with self._lock:
            self._prune_locked(current)
            while len(self._entries) >= self._max:
                self._entries.popitem(last=False)
            self._entries[server_nonce] = HandshakeEntry(
                server_nonce=server_nonce,
                client_nonce=client_nonce,
                connection_key=connection_key,
                issued_at=current,
            )

    def consume(
        self,
        *,
        server_nonce: str,
        client_nonce: str,
        connection_key: tuple[str, int],
        now: float | None = None,
    ) -> bool:
        current = float(now) if now is not None else float(self._clock())
        with self._lock:
            self._prune_locked(current)
            entry = self._entries.get(server_nonce)
            if entry is None:
                return False
            if current - entry.issued_at > self._ttl:
                self._entries.pop(server_nonce, None)
                return False
            if entry.client_nonce != client_nonce or entry.connection_key != connection_key:
                return False
            self._entries.pop(server_nonce, None)
            return True

    def verify_client_proof(
        self,
        *,
        connection_key: tuple[str, int],
        capability: str,
        proof: str,
        now: float | None = None,
    ) -> bool:
        if not isinstance(proof, str) or len(proof) != 64:
            return False
        if any(char not in "0123456789abcdef" for char in proof):
            return False
        current = float(now) if now is not None else float(self._clock())
        with self._lock:
            self._prune_locked(current)
            for server_nonce, entry in list(self._entries.items()):
                if entry.connection_key != connection_key:
                    continue
                expected = compute_client_proof(
                    capability,
                    server_nonce=entry.server_nonce,
                    client_nonce=entry.client_nonce,
                )
                if hmac.compare_digest(proof, expected):
                    self._entries.pop(server_nonce, None)
                    return True
            return False

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def size(self) -> int:
        with self._lock:
            return len(self._entries)

    def reset_on_exit(self) -> None:
        self.clear()


__all__ = [
    "ALLOWED_LOOPBACK_HOSTS",
    "DISCOVERY_FILE_MODE",
    "DISCOVERY_MAX_BYTES",
    "HANDSHAKE_CACHE_MAX",
    "HANDSHAKE_NONCE_TTL_SECONDS",
    "RUNTIME_DIR_MODE",
    "SUPPORTED_PLATFORMS",
    "HandshakeEntry",
    "HandshakeNonceCache",
    "ProcessIdentity",
    "StageDiscovery",
    "StageDiscoveryError",
    "UnsupportedPlatformError",
    "canonical_json_bytes",
    "cleanup_stale_discovery",
    "compute_client_proof",
    "compute_server_proof",
    "current_platform",
    "data_dir_hash",
    "discovery_filename",
    "discovery_path",
    "hmac_hex",
    "is_supported_platform",
    "loopback_host_header_allowed",
    "loopback_peer_allowed",
    "new_boot_id",
    "new_capability",
    "new_handshake_nonce",
    "process_alive",
    "process_identity",
    "read_discovery",
    "remove_discovery",
    "resolved_data_dir",
    "runtime_dir",
    "valid_handshake_token",
    "validate_process_identity",
    "write_discovery",
]
