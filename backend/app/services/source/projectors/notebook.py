"""Bounded notebook v4 projector running the embedded worker in a child process."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from contextlib import suppress
from pathlib import Path
from typing import Any

from ....extensions.isolation import process_spawn_options
from ..errors import SourceProjectionCancelled, SourceRefusal
from ..limits import (
    NOTEBOOK_WALL_TIMEOUT_SECONDS,
    NOTEBOOK_WORKER_STDOUT_MAX_BYTES,
    SOURCE_MAX_CELL_SOURCE_BYTES,
    SOURCE_MAX_LINE_INDEX_ENTRIES,
    SOURCE_MAX_NOTEBOOK_CELLS,
    SOURCE_MAX_NOTEBOOK_FILE_BYTES,
    SOURCE_MAX_PROJECTED_BYTES,
)
from ..locate import compute_line_starts
from ..notebook_worker import NOTEBOOK_WORKER_SOURCE
from . import ProjectedUnit

_ALLOWED_CELL_TYPES = frozenset(("code", "markdown", "raw"))
_BIDI_AND_INVISIBLE = frozenset(
    {
        "\u061c",
        "\u200b",
        "\u200c",
        "\u200d",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2060",
        "\u2061",
        "\u2062",
        "\u2063",
        "\u2064",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
        "\ufeff",
    }
)
_NOTEBOOK_WORKER_STDERR_MAX_BYTES = 65_536
_NOTEBOOK_WORKER_READ_CHUNK = 65_536
_sleep = time.sleep


def _cell_text_refusal(text: str) -> str | None:
    if "\u0000" in text:
        return "binary_or_undecodable"
    for char in text:
        if char in "\t\n\r":
            continue
        code = ord(char)
        if 0xD800 <= code <= 0xDFFF:
            return "unsafe_text"
        if unicodedata.category(char) == "Cc":
            return "unsafe_text"
        if char in _BIDI_AND_INVISIBLE:
            return "unsafe_text"
    return None


def _stdout_reader(
    stream: Any,
    cap: int,
    chunks: list[bytes],
    total: list[int],
    overflow: threading.Event,
    failed: threading.Event,
) -> None:
    try:
        while True:
            remaining = cap + 1 - total[0]
            if remaining <= 0:
                overflow.set()
                return
            chunk = stream.read(min(_NOTEBOOK_WORKER_READ_CHUNK, remaining))
            if not chunk:
                return
            chunks.append(chunk)
            total[0] += len(chunk)
            if total[0] > cap:
                overflow.set()
                return
    except (OSError, ValueError):
        failed.set()


def _stdin_writer(stream: Any, data: bytes) -> None:
    try:
        for offset in range(0, len(data), _NOTEBOOK_WORKER_READ_CHUNK):
            stream.write(data[offset : offset + _NOTEBOOK_WORKER_READ_CHUNK])
        with suppress(OSError, ValueError):
            stream.flush()
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        with suppress(OSError, ValueError):
            stream.close()


def _stderr_discarder(stream: Any) -> None:
    read = 0
    try:
        while read < _NOTEBOOK_WORKER_STDERR_MAX_BYTES:
            chunk = stream.read(
                min(
                    _NOTEBOOK_WORKER_READ_CHUNK,
                    _NOTEBOOK_WORKER_STDERR_MAX_BYTES - read,
                )
            )
            if not chunk:
                return
            read += len(chunk)
    except (OSError, ValueError):
        return


def _kill_process_group(proc: subprocess.Popen[bytes], pgid: int | None) -> None:
    if pgid is not None and hasattr(os, "killpg"):
        with suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(pgid, signal.SIGKILL)
    try:
        if proc.poll() is None:
            proc.kill()
    except OSError:
        pass


def _close_stream(stream: Any) -> None:
    if stream is None:
        return
    with suppress(OSError, ValueError):
        stream.close()


def _run_worker(
    data: bytes,
    *,
    wall_timeout: float,
    cancel_event: threading.Event | None = None,
) -> bytes:
    cap = NOTEBOOK_WORKER_STDOUT_MAX_BYTES
    source = NOTEBOOK_WORKER_SOURCE
    command = [sys.executable, "-I", "-B", "-c", source]
    with tempfile.TemporaryDirectory(prefix="sa-notebook-worker-") as workdir:
        options = process_spawn_options(workdir=Path(workdir))
        options.pop("preexec_fn", None)
        options.update(
            {
                "stdin": subprocess.PIPE,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": False,
                "bufsize": 0,
            }
        )
        try:
            proc = subprocess.Popen(command, **options)
        except OSError:
            raise SourceRefusal("projection_failed") from None
        pgid = proc.pid if options.get("start_new_session") else None
        chunks: list[bytes] = []
        total = [0]
        overflow = threading.Event()
        read_failed = threading.Event()
        writer = threading.Thread(
            target=_stdin_writer,
            args=(proc.stdin, data),
            daemon=True,
            name="notebook-worker-stdin",
        )
        reader = threading.Thread(
            target=_stdout_reader,
            args=(proc.stdout, cap, chunks, total, overflow, read_failed),
            daemon=True,
            name="notebook-worker-stdout",
        )
        discarder = threading.Thread(
            target=_stderr_discarder,
            args=(proc.stderr,),
            daemon=True,
            name="notebook-worker-stderr",
        )
        writer.start()
        reader.start()
        discarder.start()
        timed_out = False
        over_cap = False
        interrupted = False
        cancelled = False
        try:
            deadline = time.monotonic() + wall_timeout
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                if overflow.is_set():
                    over_cap = True
                    break
                if proc.poll() is not None:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    break
                _sleep(min(0.01, remaining))
            if not over_cap and not timed_out and not cancelled:
                remaining = max(0.0, deadline - time.monotonic())
                reader.join(timeout=remaining)
                if reader.is_alive():
                    timed_out = True
            if not over_cap and not timed_out and not cancelled:
                try:
                    proc.wait(timeout=max(0.0, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    timed_out = True
        except BaseException:
            interrupted = True
            raise
        finally:
            needs_kill = (
                interrupted
                or cancelled
                or timed_out
                or over_cap
                or proc.poll() is None
                or overflow.is_set()
            )
            if needs_kill:
                _kill_process_group(proc, pgid)
            _close_stream(proc.stdin)
            _close_stream(proc.stdout)
            _close_stream(proc.stderr)
            if proc.poll() is None:
                _kill_process_group(proc, pgid)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                _kill_process_group(proc, pgid)
                proc.wait(timeout=5)
            for thread in (writer, reader, discarder):
                thread.join(timeout=2)
        if cancelled:
            raise SourceProjectionCancelled()
        if timed_out:
            raise SourceRefusal("notebook_timeout")
        if over_cap:
            raise SourceRefusal("projected_too_large")
        if read_failed.is_set():
            raise SourceRefusal("projection_failed")
        returncode = proc.returncode
        if returncode != 0:
            if returncode == -signal.SIGXCPU:
                raise SourceRefusal("notebook_timeout")
            raise SourceRefusal("projection_failed")
        return b"".join(chunks)


def _parse_worker_output(raw: bytes) -> list[ProjectedUnit]:
    if len(raw) > NOTEBOOK_WORKER_STDOUT_MAX_BYTES:
        raise SourceRefusal("projected_too_large")
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise SourceRefusal("projection_failed") from None
    try:
        payload = json.loads(text)
    except (ValueError, RecursionError, MemoryError):
        raise SourceRefusal("projection_failed") from None
    if isinstance(payload, dict) and set(payload) == {"refusal"}:
        code = payload.get("refusal")
        if isinstance(code, str):
            raise SourceRefusal(code)
        raise SourceRefusal("projection_failed")
    if (
        not isinstance(payload, dict)
        or set(payload) != {"units"}
        or not isinstance(payload.get("units"), list)
    ):
        raise SourceRefusal("projection_failed")
    entries = payload["units"]
    if len(entries) > SOURCE_MAX_NOTEBOOK_CELLS:
        raise SourceRefusal("too_many_cells")
    parsed: list[tuple[int, str, str, int, str, list[int]]] = []
    total = 0
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or set(entry) != {
            "ordinal",
            "cell_type",
            "text",
            "byte_length",
            "source_digest",
        }:
            raise SourceRefusal("projection_failed")
        ordinal = entry.get("ordinal")
        cell_type = entry.get("cell_type")
        cell_text = entry.get("text")
        byte_length = entry.get("byte_length")
        digest = entry.get("source_digest")
        if isinstance(ordinal, bool) or not isinstance(ordinal, int) or ordinal != index:
            raise SourceRefusal("projection_failed")
        if not isinstance(cell_type, str) or cell_type not in _ALLOWED_CELL_TYPES:
            raise SourceRefusal("malformed_notebook")
        if not isinstance(cell_text, str):
            raise SourceRefusal("projection_failed")
        if isinstance(byte_length, bool) or not isinstance(byte_length, int) or byte_length < 0:
            raise SourceRefusal("projection_failed")
        if not isinstance(digest, str):
            raise SourceRefusal("projection_failed")
        refusal = _cell_text_refusal(cell_text)
        if refusal is not None:
            raise SourceRefusal(refusal)
        try:
            encoded = cell_text.encode("utf-8", errors="strict")
        except UnicodeEncodeError:
            raise SourceRefusal("unsafe_text") from None
        if len(encoded) != byte_length:
            raise SourceRefusal("projection_failed")
        if hashlib.sha256(encoded).hexdigest() != digest:
            raise SourceRefusal("projection_failed")
        if byte_length > SOURCE_MAX_CELL_SOURCE_BYTES:
            raise SourceRefusal("cell_too_large")
        total += byte_length
        if total > SOURCE_MAX_PROJECTED_BYTES:
            raise SourceRefusal("projected_too_large")
        line_starts = compute_line_starts(cell_text)
        if len(line_starts) > SOURCE_MAX_LINE_INDEX_ENTRIES:
            raise SourceRefusal("line_index_exceeded")
        parsed.append((ordinal, cell_type, cell_text, byte_length, digest, line_starts))
    cell_count = len(parsed)
    return [
        ProjectedUnit(
            unit_key=f"cell-{ordinal:04d}",
            ordinal=ordinal,
            kind=f"notebook_{cell_type}",
            text=cell_text,
            byte_length=byte_length,
            source_digest=digest,
            line_starts=line_starts,
            line_count=len(line_starts),
            enrichment={"cell_count": cell_count},
        )
        for ordinal, cell_type, cell_text, byte_length, digest, line_starts in parsed
    ]


def project_notebook(
    data: bytes,
    *,
    filename: str,
    cancel_event: threading.Event | None = None,
) -> list[ProjectedUnit]:
    del filename
    if len(data) > SOURCE_MAX_NOTEBOOK_FILE_BYTES:
        raise SourceRefusal("file_too_large")
    try:
        raw = _run_worker(
            data,
            wall_timeout=NOTEBOOK_WALL_TIMEOUT_SECONDS,
            cancel_event=cancel_event,
        )
        return _parse_worker_output(raw)
    except (SourceRefusal, SourceProjectionCancelled):
        raise
    except MemoryError:
        raise SourceRefusal("projection_failed") from None
    except Exception:
        raise SourceRefusal("projection_failed") from None
