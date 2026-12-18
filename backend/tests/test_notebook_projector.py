from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from app.services.source import limits
from app.services.source.errors import SourceRefusal
from app.services.source.locate import compute_line_starts, slice_bytes, source_locator
from app.services.source.notebook_worker import NOTEBOOK_WORKER_SOURCE
from app.services.source.projectors import notebook as notebook_module
from app.services.source.projectors.notebook import project_notebook

SOURCE_MARKER = "SYNTHETIC-CELL-SOURCE-MARKER"
OUTPUT_MARKER = "SYNTHETIC-OUTPUT-MARKER-741"
ATTACHMENT_MARKER = "SYNTHETIC-ATTACHMENT-MARKER-742"
METADATA_MARKER = "SYNTHETIC-METADATA-MARKER-743"
EXECUTION_MARKER = "SYNTHETIC-EXECUTION-COUNT-999"
ID_MARKER = "cell-0001-preserved-id-marker"
HTML_MARKER = "<script>alert('SYNTHETIC-ACTIVE-HTML')</script><svg onload=alert(1)>"
REMOTE_MARKER = "https://remote.invalid/synthetic-tracker.png"


def _notebook_bytes(
    cells: list[dict[str, Any]],
    *,
    extra: dict[str, Any] | None = None,
    ensure_ascii: bool = False,
    bom: bool = False,
) -> bytes:
    document: dict[str, Any] = {"nbformat": 4, "cells": cells}
    if extra:
        document.update(extra)
    data = json.dumps(document, ensure_ascii=ensure_ascii, separators=(",", ":")).encode("utf-8")
    return (b"\xef\xbb\xbf" + data) if bom else data


def _cell(cell_type: str = "code", source: Any = "print(1)\n", **extra: Any) -> dict[str, Any]:
    cell: dict[str, Any] = {"cell_type": cell_type, "source": source}
    cell.update(extra)
    return cell


def _recording_popen(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    original = subprocess.Popen
    captured: list[dict[str, Any]] = []

    def recording(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        proc = original(*args, **kwargs)
        captured.append({"proc": proc, "args": args, "kwargs": kwargs})
        return proc

    monkeypatch.setattr(subprocess, "Popen", recording)
    return captured


def test_v4_cells_snapshot_ordinal_ids_never_preserved_ids_outputs_never_emitted() -> None:
    cells = [
        _cell(
            "code",
            ["print('", SOURCE_MARKER, "')\n", "x = 1\r\n"],
            id="cell-0001",
            outputs=[
                {
                    "output_type": "stream",
                    "name": "stdout",
                    "text": [OUTPUT_MARKER, HTML_MARKER, REMOTE_MARKER],
                }
            ],
            execution_count=int(EXECUTION_MARKER.rsplit("-", 1)[-1]),
            metadata={"marker": METADATA_MARKER, ID_MARKER: True},
            attachments={"note.svg": ATTACHMENT_MARKER},
        ),
        _cell(
            "markdown",
            "**md** é",
            id="cell-0000",
            attachments={"a.png": ATTACHMENT_MARKER},
            metadata={"marker": METADATA_MARKER},
        ),
        _cell("raw", ["raw", " text"], id=ID_MARKER),
    ]
    units = project_notebook(_notebook_bytes(cells), filename="lesson.ipynb")
    assert [unit.unit_key for unit in units] == ["cell-0000", "cell-0001", "cell-0002"]
    assert [unit.ordinal for unit in units] == [0, 1, 2]
    assert [unit.kind for unit in units] == ["notebook_code", "notebook_markdown", "notebook_raw"]
    assert units[0].text == f"print('{SOURCE_MARKER}')\nx = 1\r\n"
    assert units[1].text == "**md** é"
    assert units[2].text == "raw text"
    for unit in units:
        haystack = json.dumps(
            {
                "unit_key": unit.unit_key,
                "text": unit.text,
                "digest": unit.source_digest,
                "enrichment": unit.enrichment,
            },
            ensure_ascii=False,
        )
        for marker in (
            OUTPUT_MARKER,
            ATTACHMENT_MARKER,
            METADATA_MARKER,
            EXECUTION_MARKER,
            HTML_MARKER,
            REMOTE_MARKER,
            ID_MARKER,
            "cell-0001-preserved-id-marker",
        ):
            assert marker not in haystack
        assert unit.unit_key != ID_MARKER
        assert unit.byte_length == len(unit.text.encode("utf-8"))
        assert unit.source_digest == hashlib.sha256(unit.text.encode("utf-8")).hexdigest()
        assert unit.line_starts == compute_line_starts(unit.text)
        assert unit.line_count == len(unit.line_starts)


def test_cell_source_text_persisted_slice_locator_reconstructs_without_raw_json_math() -> None:
    cell_source = 'line1\nline2 "quoted" \\ slash 😀 e\u0301\r\nend'
    cells = [
        _cell(
            "code",
            source=cell_source,
            id="cell-0042",
            outputs=[{"text": [OUTPUT_MARKER]}],
            attachments={"a": ATTACHMENT_MARKER},
            metadata={"m": METADATA_MARKER},
            execution_count=3,
        )
    ]
    raw = _notebook_bytes(cells)
    units = project_notebook(raw, filename="slice.ipynb")
    assert len(units) == 1
    unit = units[0]
    assert unit.unit_key == "cell-0000"
    assert unit.text == cell_source
    assert OUTPUT_MARKER not in unit.text
    assert ATTACHMENT_MARKER not in unit.text
    assert METADATA_MARKER not in unit.text
    assert "\\n" not in unit.text

    start = cell_source.index("line2")
    start_byte = len(cell_source[:start].encode("utf-8"))
    sliced, start_byte, end_byte = slice_bytes(unit.text, start_byte, len(b"line2"))
    assert sliced == "line2"
    locator = source_locator(
        format_id="notebook",
        revision_id="00000000-0000-0000-0000-000000000000",
        revision_key="a" * 64,
        unit_key=unit.unit_key,
        unit_kind=unit.kind,
        source_digest=unit.source_digest,
        text=unit.text,
        start_byte=start_byte,
        end_byte=end_byte,
    )
    assert locator["coordinate_space"] == "source"
    assert locator["unit_key"] == "cell-0000"
    assert locator["source_digest"] == unit.source_digest
    assert locator["line_start"] == 2
    assert locator["line_end"] == 3
    assert locator["column_start"] == 0
    assert locator["column_end"] == 5
    raw_json = raw.decode("utf-8")
    assert "\\n" in raw_json
    assert '\\"quoted\\"' in raw_json
    assert cell_source not in raw_json


def test_notebook_bom_utf8_accepted_utf16_rejected_crlf_cr_lf_coordinate_goldens() -> None:
    cells = [
        _cell("code", "line1\r\nline2\nline3\rline4"),
        _cell("markdown", ["a", "\r\n", "b"]),
        _cell("code", "a😀e\u0301\n"),
        _cell("raw", ""),
    ]
    units = project_notebook(_notebook_bytes(cells, bom=True), filename="bom.ipynb")
    assert units[0].text == "line1\r\nline2\nline3\rline4"
    assert units[0].line_starts == [0, 7, 13, 19]
    assert units[0].line_count == 4
    assert units[1].text == "a\r\nb"
    assert units[1].line_starts == [0, 3]
    assert units[2].text == "a😀e\u0301\n"
    assert units[2].line_starts == [0, 9]
    assert units[2].line_count == 2
    assert units[3].text == ""
    assert units[3].byte_length == 0
    assert units[3].line_starts == [0]
    assert units[3].line_count == 1
    assert units[3].source_digest == hashlib.sha256(b"").hexdigest()

    document = json.dumps({"nbformat": 4, "cells": [_cell("code", "x")]})
    for encoding in ("utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-be"):
        payload = document.encode(encoding)
        if encoding in ("utf-16-le", "utf-32-be"):
            payload = (b"\xff\xfe" if encoding == "utf-16-le" else b"\x00\x00\xfe\xff") + payload
        with pytest.raises(SourceRefusal) as excinfo:
            project_notebook(payload, filename="binary.ipynb")
        assert excinfo.value.refusal_code == "binary_or_undecodable", encoding


def test_literal_cell_0001_duplicate_missing_ids_no_collision_empty_cells() -> None:
    cells = [
        _cell("code", "first\n", id="cell-0001"),
        _cell("code", "second\n", id="cell-0001"),
        _cell("markdown", "third\n"),
        _cell("raw", "", id="not-a-valid-notebook-id!"),
    ]
    units = project_notebook(_notebook_bytes(cells), filename="ids.ipynb")
    assert [unit.unit_key for unit in units] == [
        "cell-0000",
        "cell-0001",
        "cell-0002",
        "cell-0003",
    ]
    assert [unit.text for unit in units] == ["first\n", "second\n", "third\n", ""]
    assert len({unit.unit_key for unit in units}) == 4
    assert units[3].byte_length == 0
    assert units[3].line_starts == [0]
    assert units[3].line_count == 1

    empty = project_notebook(_notebook_bytes([]), filename="empty.ipynb")
    assert empty == []


def test_duplicate_keys_depth_size_cell_projected_caps_typed_refusals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    duplicate = b'{"nbformat":4,"nbformat":4,"cells":[]}'
    nested_duplicate = (
        b'{"nbformat":4,"cells":[{"cell_type":"code","source":"","metadata":{"a":1,"a":2}}]}'
    )
    for payload in (duplicate, nested_duplicate):
        with pytest.raises(SourceRefusal) as excinfo:
            project_notebook(payload, filename="dup.ipynb")
        assert excinfo.value.refusal_code == "duplicate_key"

    deep = b'{"nbformat":4,"cells":[],"x":' + b"[" * 64 + b"0" + b"]" * 64 + b"}"
    with pytest.raises(SourceRefusal) as excinfo:
        project_notebook(deep, filename="deep.ipynb")
    assert excinfo.value.refusal_code == "depth_exceeded"
    within = b'{"nbformat":4,"cells":[],"x":' + b"[" * 63 + b"0" + b"]" * 63 + b"}"
    assert project_notebook(within, filename="within.ipynb") == []

    malformed_cases = [
        b"{}",
        b'{"nbformat":3,"cells":[]}',
        b'{"nbformat":4,"cells":{}}',
        b'{"nbformat":4,"cells":[1]}',
        b'{"nbformat":4,"cells":[{"cell_type":"heading","source":""}]}',
        b'{"nbformat":4,"cells":[{"cell_type":"code","source":3}]}',
        b'{"nbformat":4,"cells":[{"cell_type":"code","source":["ok",3]}]}',
        b'{"nbformat":4,"cells":[],"metadata":{"x":NaN}}',
        b"[]",
        b"{not json",
    ]
    for payload in malformed_cases:
        with pytest.raises(SourceRefusal) as excinfo:
            project_notebook(payload, filename="bad.ipynb")
        assert excinfo.value.refusal_code == "malformed_notebook", payload

    valid = _notebook_bytes([_cell("code", "ok")])
    original_cap = limits.SOURCE_MAX_NOTEBOOK_FILE_BYTES
    monkeypatch.setattr(
        "app.services.source.projectors.notebook.SOURCE_MAX_NOTEBOOK_FILE_BYTES",
        len(valid) - 1,
    )
    with pytest.raises(SourceRefusal) as excinfo:
        project_notebook(valid, filename="big.ipynb")
    assert excinfo.value.refusal_code == "file_too_large"
    monkeypatch.setattr(
        "app.services.source.projectors.notebook.SOURCE_MAX_NOTEBOOK_FILE_BYTES",
        original_cap,
    )
    assert project_notebook(valid, filename="ok.ipynb")

    too_many = _notebook_bytes([_cell("code", "", id=str(i)) for i in range(501)])
    with pytest.raises(SourceRefusal) as excinfo:
        project_notebook(too_many, filename="many.ipynb")
    assert excinfo.value.refusal_code == "too_many_cells"
    max_cells = _notebook_bytes([_cell("code", "") for _ in range(500)])
    assert len(project_notebook(max_cells, filename="maxcells.ipynb")) == 500

    over_cell = _notebook_bytes([_cell("code", "a" * (limits.SOURCE_MAX_CELL_SOURCE_BYTES + 1))])
    with pytest.raises(SourceRefusal) as excinfo:
        project_notebook(over_cell, filename="cell.ipynb")
    assert excinfo.value.refusal_code == "cell_too_large"
    at_cell_cap = _notebook_bytes([_cell("code", "a" * limits.SOURCE_MAX_CELL_SOURCE_BYTES)])
    assert project_notebook(at_cell_cap, filename="cellcap.ipynb")[0].byte_length == (
        limits.SOURCE_MAX_CELL_SOURCE_BYTES
    )

    over_projected = _notebook_bytes([_cell("code", "a" * 220_000) for _ in range(5)])
    with pytest.raises(SourceRefusal) as excinfo:
        project_notebook(over_projected, filename="projected.ipynb")
    assert excinfo.value.refusal_code == "projected_too_large"

    many_lines = _notebook_bytes([_cell("code", "\n" * (limits.SOURCE_MAX_LINE_INDEX_ENTRIES + 1))])
    with pytest.raises(SourceRefusal) as excinfo:
        project_notebook(many_lines, filename="lines.ipynb")
    assert excinfo.value.refusal_code == "line_index_exceeded"


def test_worker_timeout_stdout_cap_kill_reap_stderr_discard(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    captured = _recording_popen(monkeypatch)
    sentinel = "SYNTHETIC-WORKER-STDERR-SENTINEL-741"
    monkeypatch.setattr(
        notebook_module,
        "NOTEBOOK_WORKER_SOURCE",
        (f"import sys, time\nsys.stderr.write({sentinel!r})\nsys.stderr.flush()\ntime.sleep(30)\n"),
    )
    monkeypatch.setattr(notebook_module, "NOTEBOOK_WALL_TIMEOUT_SECONDS", 0.25)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(SourceRefusal) as excinfo:
        project_notebook(b"{}", filename="slow.ipynb")
    assert excinfo.value.refusal_code == "notebook_timeout"
    assert sentinel not in str(excinfo.value)
    assert sentinel not in caplog.text
    proc = captured[0]["proc"]
    assert proc.poll() is not None
    with pytest.raises(ProcessLookupError):
        os.kill(proc.pid, 0)


def test_worker_stdout_cap_worst_case_escaping_non_ascii_at_projected_cap_succeeds() -> None:
    per_cell = limits.SOURCE_MAX_CELL_SOURCE_BYTES
    pattern = '"\\\n\r\té😀'
    repeated = pattern * (per_cell // len(pattern.encode("utf-8")))
    repeated += '"' * (per_cell - len(repeated.encode("utf-8")))
    assert len(repeated.encode("utf-8")) == per_cell
    cells = [
        _cell("code", '"' * per_cell),
        _cell("code", '"' * per_cell),
        _cell("code", '"' * per_cell),
        _cell("code", repeated),
    ]
    raw = _notebook_bytes(cells)
    assert len(raw) <= limits.SOURCE_MAX_NOTEBOOK_FILE_BYTES
    units = project_notebook(raw, filename="worst.ipynb")
    assert len(units) == 4
    assert sum(unit.byte_length for unit in units) == limits.SOURCE_MAX_PROJECTED_BYTES
    assert units[0].text == '"' * per_cell
    assert units[3].text == repeated


def test_worker_stdout_over_cap_killed_no_partial_units(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = _recording_popen(monkeypatch)
    monkeypatch.setattr(notebook_module, "NOTEBOOK_WORKER_STDOUT_MAX_BYTES", 256)
    monkeypatch.setattr(
        notebook_module,
        "NOTEBOOK_WORKER_SOURCE",
        (
            "import sys, time\n"
            "sys.stdout.buffer.write(b'{\"units\":[]}' + b'X' * 100000)\n"
            "sys.stdout.buffer.flush()\n"
            "time.sleep(30)\n"
        ),
    )
    with pytest.raises(SourceRefusal) as excinfo:
        project_notebook(b"{}", filename="over.ipynb")
    assert excinfo.value.refusal_code == "projected_too_large"
    proc = captured[0]["proc"]
    assert proc.poll() is not None
    with pytest.raises(ProcessLookupError):
        os.kill(proc.pid, 0)

    # Restore the parent cap and exercise the worker's own defensive encoded
    # size check: the worker must exit normally with a tiny refusal document.
    captured.clear()
    monkeypatch.setattr(
        "app.services.source.projectors.notebook.NOTEBOOK_WORKER_STDOUT_MAX_BYTES",
        limits.NOTEBOOK_WORKER_STDOUT_MAX_BYTES,
    )
    tiny_worker = NOTEBOOK_WORKER_SOURCE.replace(
        f"STDOUT_MAX_BYTES = {limits.NOTEBOOK_WORKER_STDOUT_MAX_BYTES}",
        "STDOUT_MAX_BYTES = 64",
    )
    assert tiny_worker != NOTEBOOK_WORKER_SOURCE
    monkeypatch.setattr(
        "app.services.source.projectors.notebook.NOTEBOOK_WORKER_SOURCE", tiny_worker
    )
    with pytest.raises(SourceRefusal) as excinfo:
        project_notebook(_notebook_bytes([_cell("code", "x" * 300)]), filename="tinycap.ipynb")
    assert excinfo.value.refusal_code == "projected_too_large"
    worker_proc = captured[0]["proc"]
    assert worker_proc.poll() == 0
    assert worker_proc.returncode == 0


def test_worker_500_cell_framing_and_worst_case_escaping() -> None:
    pattern = '"\\\n\r\té😀'
    pattern_bytes = len(pattern.encode("utf-8"))
    per_cell = limits.SOURCE_MAX_PROJECTED_BYTES // limits.SOURCE_MAX_NOTEBOOK_CELLS
    source = pattern * (per_cell // pattern_bytes)
    source += '"' * (per_cell - len(source.encode("utf-8")))
    assert len(source.encode("utf-8")) == per_cell
    cells = [_cell("code", source) for _ in range(limits.SOURCE_MAX_NOTEBOOK_CELLS)]
    raw = _notebook_bytes(cells)
    assert len(raw) <= limits.SOURCE_MAX_NOTEBOOK_FILE_BYTES
    units = project_notebook(raw, filename="framing.ipynb")
    assert len(units) == limits.SOURCE_MAX_NOTEBOOK_CELLS
    assert units[0].unit_key == "cell-0000"
    assert units[-1].unit_key == "cell-0499"
    assert all(unit.enrichment == {"cell_count": 500} for unit in units)
    assert sum(unit.byte_length for unit in units) <= limits.SOURCE_MAX_PROJECTED_BYTES


def test_cell_source_nul_binary_or_undecodable_other_cc_bidi_surrogate_unsafe_text() -> None:
    cases = [
        ("\u0000", "binary_or_undecodable"),
        ("\x07", "unsafe_text"),
        ("\u202e", "unsafe_text"),
        ("\u200b", "unsafe_text"),
        ("\ud800", "unsafe_text"),
    ]
    for cell_source, expected in cases:
        payload = json.dumps(
            {"nbformat": 4, "cells": [_cell("code", cell_source)]},
            ensure_ascii=True,
        ).encode("utf-8")
        with pytest.raises(SourceRefusal) as excinfo:
            project_notebook(payload, filename="chars.ipynb")
        assert excinfo.value.refusal_code == expected, repr(cell_source)
    raw_nul = b'{"nbformat":4,"cells":[{"cell_type":"code","source":"a\x00b"}]}'
    with pytest.raises(SourceRefusal) as excinfo:
        project_notebook(raw_nul, filename="nul.ipynb")
    assert excinfo.value.refusal_code == "binary_or_undecodable"
    allowed = project_notebook(
        _notebook_bytes([_cell("code", "a\tb\nc\r\nd")]), filename="allowed.ipynb"
    )
    assert allowed[0].text == "a\tb\nc\r\nd"


def test_worker_spawn_explicit_stdio_scrubbed_env_temp_cwd_child_rlimits_no_preexec(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = _recording_popen(monkeypatch)
    monkeypatch.setenv("SA_SOURCE_NOTEBOOK_ENABLED", "1")
    units = project_notebook(_notebook_bytes([_cell("code", "ok\n")]), filename="spawn.ipynb")
    assert units[0].text == "ok\n"
    call = captured[0]
    kwargs = call["kwargs"]
    assert kwargs["stdin"] == subprocess.PIPE
    assert kwargs["stdout"] == subprocess.PIPE
    assert kwargs["stderr"] == subprocess.PIPE
    assert kwargs["text"] is False
    assert kwargs["close_fds"] is True
    assert "preexec_fn" not in kwargs
    if hasattr(os, "setsid"):
        assert kwargs.get("start_new_session") is True
    env = kwargs["env"]
    assert set(env) <= {"PATH", "HOME", "LANG", "TZ"}
    assert "SA_SOURCE_NOTEBOOK_ENABLED" not in env
    assert "sa-notebook-worker-" in str(kwargs["cwd"])
    assert Path(kwargs["cwd"]).name.startswith("sa-notebook-worker-")
    command = call["args"][0]
    assert command[:4] == [sys.executable, "-I", "-B", "-c"]
    assert command[4] == NOTEBOOK_WORKER_SOURCE
    assert all("notebook_worker.py" not in part for part in command)

    resource_mod: Any = None
    try:
        import resource as resource_mod
    except ImportError:
        resource_mod = None
    if (
        resource_mod is not None
        and hasattr(resource_mod, "setrlimit")
        and hasattr(resource_mod, "getrlimit")
    ):
        prelude = NOTEBOOK_WORKER_SOURCE.rsplit("\nmain()", 1)[0]
        probe = (
            prelude
            + "\n_apply_limits()\n"
            + "import resource\n"
            + "print(resource.getrlimit(resource.RLIMIT_AS)[0], "
            + "resource.getrlimit(resource.RLIMIT_CPU)[0])\n"
        )
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", probe],
            capture_output=True,
            text=True,
            timeout=10,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin"},
            check=False,
        )
        assert result.returncode == 0, result.stderr
        memory, cpu = (int(part) for part in result.stdout.split())
        if sys.platform.startswith("linux"):
            assert memory == limits.NOTEBOOK_MAX_MEMORY_MB * 1024 * 1024
            assert cpu == limits.NOTEBOOK_CPU_SECONDS
        else:
            assert memory <= limits.NOTEBOOK_MAX_MEMORY_MB * 1024 * 1024 or memory == -1
            assert cpu <= limits.NOTEBOOK_CPU_SECONDS or cpu == -1


def test_worker_cancellation_reaps_child(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = _recording_popen(monkeypatch)
    monkeypatch.setattr(
        notebook_module,
        "NOTEBOOK_WORKER_SOURCE",
        "import time\ntime.sleep(30)\n",
    )

    def cancel(*_args: Any) -> None:
        raise asyncio.CancelledError()

    monkeypatch.setattr(notebook_module, "_sleep", cancel)
    with pytest.raises(asyncio.CancelledError):
        project_notebook(b"{}", filename="cancel.ipynb")
    proc = captured[0]["proc"]
    assert proc.poll() is not None
    with pytest.raises(ProcessLookupError):
        os.kill(proc.pid, 0)


def test_worker_stdin_not_inherited_and_no_sentinel_logs(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    captured = _recording_popen(monkeypatch)
    sentinel = "SYNTHETIC-PARENT-STDIN-SENTINEL-741"
    monkeypatch.setattr(sys, "stdin", type("FakeStdin", (), {"read": lambda self: sentinel})())
    caplog.set_level(logging.DEBUG)
    payload = _notebook_bytes(
        [
            _cell(
                "code",
                sentinel,
                id="cell-0001-PRESERVED-ID-SENTINEL",
                outputs=[{"text": [sentinel]}],
            )
        ]
    )
    units = project_notebook(payload, filename=sentinel + ".ipynb")
    assert units[0].text == sentinel
    assert captured[0]["kwargs"]["stdin"] == subprocess.PIPE
    refusal_payload = (
        b'{"nbformat":4,"cells":[{"cell_type":"code","source":"'
        + sentinel.encode()
        + b'\\u0000"}]}'
    )
    with pytest.raises(SourceRefusal) as excinfo:
        project_notebook(refusal_payload, filename=sentinel + ".ipynb")
    assert excinfo.value.refusal_code == "binary_or_undecodable"
    combined = caplog.text + str(excinfo.value) + " ".join(unit.unit_key for unit in units)
    assert sentinel not in caplog.text
    assert sentinel not in str(excinfo.value)
    assert "PRESERVED-ID-SENTINEL" not in combined
    assert "cell-0001-PRESERVED" not in " ".join(unit.unit_key for unit in units)


def test_max_size_valid_notebook_timing() -> None:
    limit = limits.SOURCE_MAX_NOTEBOOK_FILE_BYTES
    document: dict[str, Any] = {
        "nbformat": 4,
        "cells": [
            {
                "cell_type": "code",
                "source": "print('ok')\n",
                "outputs": [{"output_type": "stream", "text": [""]}],
                "metadata": {"k": "v"},
                "execution_count": 1,
            }
        ],
    }
    base_length = len(
        json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    filler = "Z" * (limit - base_length)
    document["cells"][0]["outputs"][0]["text"] = [filler]
    payload = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert len(payload) == limit
    started = time.monotonic()
    units = project_notebook(payload, filename="max.ipynb")
    elapsed = time.monotonic() - started
    assert units[0].text == "print('ok')\n"
    assert units[0].byte_length == len("print('ok')\n")
    assert "Z" * 1000 not in units[0].text
    assert elapsed < limits.NOTEBOOK_WALL_TIMEOUT_SECONDS
    assert elapsed < 8.0
