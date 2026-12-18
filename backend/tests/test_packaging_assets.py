import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGING = REPO_ROOT / "packaging"


def _read(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


def test_spec_bundles_spa_alembic_and_entry() -> None:
    spec = _read("packaging/studyassistant.spec")
    for needle in (
        '"frontend/dist"',
        '"alembic"',
        '"app/data"',
        "alembic.ini",
        "studyassistant",
        "__main__.py",
        "runtime_hook.py",
        "sqlite_vec",
        "webview.platforms",
        '"contracts"',
        "app/extensions",
        "_package_data",
    ):
        assert needle in spec, f"spec missing {needle}"


def test_runtime_resource_paths_resolve_in_a_frozen_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib

    from app.core import resources

    bundled = tmp_path / "bundle"
    (bundled / "contracts").mkdir(parents=True)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundled), raising=False)
    assert resources.contracts_dir() == bundled / "contracts"

    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    importlib.reload(resources)
    assert resources.contracts_dir().name == "contracts"
    assert (resources.contracts_dir() / "extension-manifest.schema.json").is_file()


def test_spec_referenced_paths_exist() -> None:
    assert (REPO_ROOT / "backend" / "studyassistant" / "__main__.py").is_file()
    assert (REPO_ROOT / "backend" / "alembic.ini").is_file()
    assert (REPO_ROOT / "backend" / "alembic" / "env.py").is_file()
    assert (REPO_ROOT / "backend" / "alembic" / "versions").is_dir()
    assert (PACKAGING / "runtime_hook.py").is_file()
    assert (REPO_ROOT / "assets" / "icon-512.png").is_file()


def test_runtime_hook_handles_frozen_paths() -> None:
    hook = _read("packaging/runtime_hook.py")
    for needle in ("_MEIPASS", "typelibs", "schemas", "GI_TYPELIB_PATH"):
        assert needle in hook, f"runtime hook missing {needle}"


def test_build_script_syntax_and_targets() -> None:
    script = PACKAGING / "build-linux.sh"
    assert script.is_file()
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run([bash, "-n", str(script)], capture_output=True)
    assert result.returncode == 0, result.stderr.decode()
    source = script.read_text(encoding="utf-8")
    for needle in (
        "dpkg-deb",
        "appimagetool",
        "libwebkit2gtk-4.1",
        "pyinstaller",
        "libglib2.0-0",
        "libgirepository-1.0-1",
        "Stripping bundled GUI stack",
        "libpython3",
    ):
        assert needle in source, f"build script missing {needle}"


def test_release_workflow_covers_tag_and_artifacts() -> None:
    workflow = _read(".github/workflows/release.yml")
    assert "packages: write" in workflow, "release workflow must grant packages:write for GHCR"
    for needle in (
        'tags: ["v*"]',
        "ubuntu-22.04",
        "ppa:deadsnakes/ppa",
        "UV_PYTHON_DOWNLOADS",
        "UV_PYTHON_PREFERENCE",
        "libgirepository1.0-dev",
        "windows-latest",
        "build-linux.sh",
        "SA_ONEFILE",
        "*.deb",
        "*.AppImage",
        "-windows-x64.exe",
        "body_path",
        "prerelease",
        "docs/releases",
        "xvfb-run",
        "WEBKIT_DISABLE_COMPOSITING_MODE",
    ):
        assert needle in workflow, f"release workflow missing {needle}"


def test_ci_workflow_installs_girepository_1_0_dev() -> None:
    workflow = _read(".github/workflows/ci.yml")
    assert "libgirepository1.0-dev" in workflow, "ci workflow missing libgirepository1.0-dev"
    assert "libgirepository-2.0-dev" not in workflow, (
        "ci workflow installs girepository-2.0; pygobject 3.50 needs gobject-introspection-1.0"
    )
    assert "uv sync --frozen" in workflow


def test_packaging_bundles_embedded_notebook_worker_source() -> None:
    from app.services.source.notebook_worker import NOTEBOOK_WORKER_SOURCE

    assert compile(NOTEBOOK_WORKER_SOURCE, "<notebook-worker>", "exec") is not None
    source = _read("backend/app/services/source/projectors/notebook.py")
    assert "from ..notebook_worker import NOTEBOOK_WORKER_SOURCE" in source
    assert '"-I", "-B", "-c", source' in source
    assert not (
        REPO_ROOT / "backend" / "app" / "services" / "source" / "projectors" / "notebook_worker.py"
    ).exists()


def test_ci_workflow_guards_openapi_and_generated_types_drift() -> None:
    workflow = _read(".github/workflows/ci.yml")
    assert "export-openapi.py" in workflow, "backend job must regenerate the OpenAPI schema"
    assert "git diff --exit-code -- frontend/openapi.json" in workflow, (
        "backend job must guard schema drift"
    )
    assert "git diff --exit-code -- frontend/src/lib/api-schema.d.ts" in workflow, (
        "frontend job must guard generated types drift"
    )
    assert "openapi-typescript openapi.json" in workflow, (
        "frontend job must regenerate api-schema.d.ts"
    )
