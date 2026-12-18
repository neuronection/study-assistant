from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings
from app.domain.models import Material, SourceRevision, SourceUnit
from app.extensions import isolation
from app.main import create_app
from app.services.source import limits
from app.services.source import service as source_service
from app.services.source.errors import SourceRefusal
from app.services.source.notebook_worker import NOTEBOOK_WORKER_SOURCE
from app.services.source.projectors.notebook import project_notebook
from app.services.source.revisions import record_material_revision


def _notebook() -> bytes:
    return json.dumps(
        {
            "nbformat": 4,
            "cells": [
                {
                    "cell_type": "code",
                    "source": "print('isolated')\n",
                    "id": "cell-0001-PRESERVED-ID",
                    "outputs": [{"text": ["SYNTHETIC-OUTPUT"]}],
                }
            ],
        }
    ).encode()


def _capture_popen(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    original = subprocess.Popen
    captured: list[dict[str, Any]] = []

    def recording(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        proc = original(*args, **kwargs)
        captured.append({"proc": proc, "args": args, "kwargs": kwargs})
        return proc

    monkeypatch.setattr(subprocess, "Popen", recording)
    return captured


def test_embedded_worker_source_is_stdlib_only_and_has_no_child_path() -> None:
    compile(NOTEBOOK_WORKER_SOURCE, "<notebook-worker>", "exec")
    for forbidden in ("__file__", "app.services", "app/services", "/home/", "notebook_worker.py"):
        assert forbidden not in NOTEBOOK_WORKER_SOURCE
    imports = [
        line.strip()
        for line in NOTEBOOK_WORKER_SOURCE.splitlines()
        if line.strip().startswith(("import ", "from "))
    ]
    allowed = {
        "import hashlib",
        "import json",
        "import sys",
        "import unicodedata",
        "import resource",
    }
    assert set(imports) <= allowed
    assert "resource.setrlimit" in NOTEBOOK_WORKER_SOURCE
    assert "RLIMIT_AS" in NOTEBOOK_WORKER_SOURCE
    assert "RLIMIT_CPU" in NOTEBOOK_WORKER_SOURCE
    worker_files = list(
        (Path(__file__).resolve().parents[1] / "app" / "services" / "source").glob(
            "notebook_worker*"
        )
    )
    assert [path.name for path in worker_files] == ["notebook_worker.py"]
    assert not (worker_files[0].parent / "projectors" / "notebook_worker.py").exists()
    assert NOTEBOOK_WORKER_SOURCE.startswith('"""Embedded notebook v4 projector worker')


def test_worker_spawn_options_have_explicit_stdio_scrubbed_env_temp_cwd_no_preexec(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = _capture_popen(monkeypatch)
    monkeypatch.setenv("SA_SOURCE_NOTEBOOK_ENABLED", "1")
    monkeypatch.setenv("SA_SOURCE_CODE_ENABLED", "1")
    original_options = isolation.process_spawn_options

    def unsafe_options(**kwargs: Any) -> dict[str, Any]:
        options = original_options(**kwargs)
        options["preexec_fn"] = lambda: None
        return options

    monkeypatch.setattr(
        "app.services.source.projectors.notebook.process_spawn_options", unsafe_options
    )
    units = project_notebook(_notebook(), filename="isolation.ipynb")
    assert units[0].unit_key == "cell-0000"
    call = captured[0]
    kwargs = call["kwargs"]
    assert kwargs["stdin"] == subprocess.PIPE
    assert kwargs["stdout"] == subprocess.PIPE
    assert kwargs["stderr"] == subprocess.PIPE
    assert kwargs["text"] is False
    assert kwargs["close_fds"] is True
    assert "preexec_fn" not in kwargs
    if hasattr(os, "setsid"):
        assert kwargs["start_new_session"] is True
    assert set(kwargs["env"]) <= set(isolation.PROCESS_ENV_ALLOWLIST)
    assert "SA_SOURCE_NOTEBOOK_ENABLED" not in kwargs["env"]
    assert "SA_SOURCE_CODE_ENABLED" not in kwargs["env"]
    assert Path(kwargs["cwd"]).name.startswith("sa-notebook-worker-")
    command = call["args"][0]
    assert command[:4] == [sys.executable, "-I", "-B", "-c"]
    assert command[4] == NOTEBOOK_WORKER_SOURCE


def test_worker_rlimits_are_applied_inside_child_startup() -> None:
    try:
        import resource
    except ImportError:
        pytest.skip("POSIX rlimits unavailable on this platform")
    if not (
        hasattr(resource, "setrlimit")
        and hasattr(resource, "getrlimit")
        and hasattr(resource, "RLIMIT_AS")
    ):
        pytest.skip("POSIX rlimits unavailable on this platform")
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
        assert memory in (-1, limits.NOTEBOOK_MAX_MEMORY_MB * 1024 * 1024)
        assert cpu in (-1, limits.NOTEBOOK_CPU_SECONDS)


def test_worker_cancellation_reaps_process_group(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = _capture_popen(monkeypatch)
    monkeypatch.setattr(
        "app.services.source.projectors.notebook.NOTEBOOK_WORKER_SOURCE",
        "import time\ntime.sleep(30)\n",
    )
    killpg_calls: list[tuple[int, int]] = []
    original_killpg = os.killpg

    def recording_killpg(pgid: int, sig: int) -> None:
        killpg_calls.append((pgid, sig))
        original_killpg(pgid, sig)

    if hasattr(os, "killpg"):
        monkeypatch.setattr(os, "killpg", recording_killpg)

    def cancel(*_args: Any) -> None:
        raise asyncio.CancelledError()

    monkeypatch.setattr("app.services.source.projectors.notebook._sleep", cancel)
    with pytest.raises(asyncio.CancelledError):
        project_notebook(_notebook(), filename="cancel.ipynb")
    proc = captured[0]["proc"]
    assert proc.poll() is not None
    if hasattr(os, "killpg"):
        assert (proc.pid, signal.SIGKILL) in killpg_calls
    with pytest.raises(ProcessLookupError):
        os.kill(proc.pid, 0)


def test_worker_stdout_cap_overrun_kills_and_reaps_with_no_partial_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = _capture_popen(monkeypatch)
    monkeypatch.setattr(
        "app.services.source.projectors.notebook.NOTEBOOK_WORKER_STDOUT_MAX_BYTES", 512
    )
    monkeypatch.setattr(
        "app.services.source.projectors.notebook.NOTEBOOK_WORKER_SOURCE",
        "import sys, time\n"
        "sys.stdout.buffer.write(b'{\"units\":[{\"ordinal\":0,' + b' ' * 5000 + b']}')\n"
        "sys.stdout.buffer.flush()\n"
        "time.sleep(30)\n",
    )
    with pytest.raises(SourceRefusal) as excinfo:
        project_notebook(_notebook(), filename="cap.ipynb")
    assert excinfo.value.refusal_code == "projected_too_large"
    proc = captured[0]["proc"]
    assert proc.poll() is not None
    with pytest.raises(ProcessLookupError):
        os.kill(proc.pid, 0)


def test_stdin_and_stderr_are_never_inherited_and_sentinels_stay_out_of_logs(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    captured = _capture_popen(monkeypatch)
    sentinel = "SYNTHETIC-STDIN-STDERR-SENTINEL-987"
    caplog.set_level("DEBUG")
    payload = b'{"nbformat":4,"cells":[{"cell_type":"code","source":"' + sentinel.encode() + b'"}]}'
    monkeypatch.setattr(
        "app.services.source.projectors.notebook.NOTEBOOK_WORKER_SOURCE",
        NOTEBOOK_WORKER_SOURCE,
    )
    # Directly verify the worker protocol under an explicit pipe while the
    # parent stdin is never passed to the child.
    parent_stdin_sentinel = "SYNTHETIC-PARENT-STDIN-987"
    monkeypatch.setattr(
        sys,
        "stdin",
        type("FakeStdin", (), {"read": lambda self: parent_stdin_sentinel})(),
    )
    units = project_notebook(payload, filename="stdin.ipynb")
    assert units[0].text == sentinel
    assert captured[0]["kwargs"]["stdin"] == subprocess.PIPE
    assert captured[0]["kwargs"]["stderr"] == subprocess.PIPE
    assert sentinel not in caplog.text
    assert parent_stdin_sentinel not in caplog.text


def test_real_asyncio_task_cancellation_kills_child_and_releases_gate_after_reap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_service.reset_projection_gate()
    try:
        tmp = Path(tempfile.mkdtemp(prefix="sa-source-cancel-"))
        app = create_app(
            Settings(
                data_dir=tmp,
                log_level="WARNING",
                source_notebook_enabled=True,
            )
        )
        with TestClient(app) as client:
            assert isinstance(client.app, FastAPI)
            profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
            course_id = str(client.post("/api/v1/courses", json={"title": "Cancel"}).json()["id"])
            with app.state.session_factory() as session:
                blob = app.state.blobs.put(_notebook(), session=session)
                material = Material(
                    profile_id=profile_id,
                    course_id=course_id,
                    kind="notebook",
                    title="Cancel",
                    filename="cancel.ipynb",
                    blob_sha=blob.sha256,
                    status="ready",
                )
                session.add(material)
                session.flush()
                revision = record_material_revision(
                    session, material=material, blob_sha=blob.sha256
                )
                assert revision is not None
                session.commit()
                material_id = material.id

            monkeypatch.setattr(
                "app.services.source.projectors.notebook.NOTEBOOK_WORKER_SOURCE",
                "import time\ntime.sleep(30)\n",
            )
            spawned = threading.Event()
            original_popen = subprocess.Popen
            procs: list[subprocess.Popen[bytes]] = []

            def recording_popen(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
                proc = original_popen(*args, **kwargs)
                procs.append(proc)
                spawned.set()
                return proc

            monkeypatch.setattr(subprocess, "Popen", recording_popen)

            async def scenario() -> None:
                with app.state.session_factory() as session:
                    material = session.get(Material, material_id)
                    assert material is not None
                    service = source_service.SourceService(
                        session, app.state.blobs, settings=app.state.settings
                    )
                    task = asyncio.create_task(
                        service.get_source_summary(
                            profile_id=profile_id,
                            material=material,
                        )
                    )
                    await asyncio.to_thread(spawned.wait, 5)
                    assert spawned.is_set()
                    assert len(procs) == 1
                    proc = procs[0]
                    assert proc.poll() is None
                    assert not source_service._PROJECTION_GATE.try_acquire(profile_id)
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await asyncio.wait_for(task, timeout=5)
                    assert proc.poll() is not None
                    with pytest.raises(ProcessLookupError):
                        os.kill(proc.pid, 0)
                    assert source_service._PROJECTION_GATE.try_acquire(profile_id)
                    source_service._PROJECTION_GATE.release(profile_id)
                with app.state.session_factory() as session:
                    assert session.scalars(select(SourceUnit)).all() == []
                    revision = session.scalars(
                        select(SourceRevision).where(SourceRevision.material_id == material_id)
                    ).one()
                    assert revision.projection_status == "pending"
                    assert revision.refusal_code is None

            asyncio.run(scenario())
            assert len(procs) == 1
    finally:
        source_service.reset_projection_gate()


def test_projection_semaphore_bounds_global_two_per_profile_one() -> None:
    assert limits.SOURCE_PROJECTION_MAX_CONCURRENCY == 2
    assert limits.SOURCE_PROJECTION_PER_PROFILE_CONCURRENCY == 1
    source_service.reset_projection_gate()
    try:
        gate = source_service._PROJECTION_GATE
        assert gate.try_acquire("profile-a")
        assert not gate.try_acquire("profile-a")
        assert gate.try_acquire("profile-b")
        assert not gate.try_acquire("profile-c")
        gate.release("profile-a")
        gate.release("profile-b")
        assert gate.try_acquire("profile-c")
        gate.release("profile-c")
    finally:
        source_service.reset_projection_gate()
