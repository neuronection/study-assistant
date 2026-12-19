import importlib
import webbrowser
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from app.api.desktop import DesktopFileAccess
from app.core.config import Settings
from app.main import create_app
from app.shell import DesktopBridge, find_free_port

main = importlib.import_module("studyassistant.__main__")
resolve_mode = main.resolve_mode


class _FakeWindow:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.calls: list[object] = []

    def create_file_dialog(self, kind: object) -> tuple[str, ...]:
        self.calls.append(kind)
        return (str(self.path),)


def test_pick_data_dir_does_not_register_file_root(tmp_path: Path) -> None:
    access = DesktopFileAccess()
    bridge = DesktopBridge(access)
    window = _FakeWindow(tmp_path)
    bridge._bind(cast(Any, window))
    assert bridge.pick_data_dir() == str(tmp_path)
    assert access.root_for(tmp_path) is None
    assert len(window.calls) == 1


def test_pick_folder_registers_file_root(tmp_path: Path) -> None:
    access = DesktopFileAccess()
    bridge = DesktopBridge(access)
    window = _FakeWindow(tmp_path)
    bridge._bind(cast(Any, window))
    assert bridge.pick_folder() == str(tmp_path)
    assert access.root_for(tmp_path.resolve()) == tmp_path.resolve()


def test_desktop_bridge_issues_fresh_one_time_shell_codes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nx_auth.instance import IdentityMode

    monkeypatch.setenv("SA_SHELL", "1")
    settings = Settings(
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "config",
        spa_dist=tmp_path / "no-spa",
        log_level="WARNING",
        app_env="test",
        identity_mode=IdentityMode.DESKTOP,
        shell_secret="test-shell-secret",
    )
    app = create_app(settings)
    access = DesktopFileAccess()
    bridge = DesktopBridge(access, code_issuer=app.state.auth.issue_shell_code)
    first = bridge.issue_shell_code()
    second = bridge.issue_shell_code()
    assert first and second
    assert first != second
    assert len(first) >= 32 and len(second) >= 32
    store = app.state.auth.shell_bootstrap
    assert store.consume_code(first) is True
    assert store.consume_code(first) is False
    assert store.consume_code(second) is True
    assert DesktopBridge(access).issue_shell_code() is None


def test_run_browser_refuses_open_profile_without_opening_browser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import shell as shell_module
    from app.local import BrowserEntrypointError

    monkeypatch.setenv("SA_SHELL", "1")
    settings = Settings(
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "config",
        spa_dist=tmp_path / "no-spa",
        log_level="WARNING",
        app_env="test",
    )
    monkeypatch.setattr(shell_module, "configure_browser_entrypoint", lambda: None)
    monkeypatch.setattr(shell_module, "get_settings", lambda: settings)

    def refuse(_settings: Settings) -> Any:
        raise BrowserEntrypointError(
            "Browser/dev mode cannot open an existing 'open' desktop profile"
        )

    monkeypatch.setattr(shell_module, "create_app", refuse)
    opened: list[tuple[Any, ...]] = []
    monkeypatch.setattr(webbrowser, "open", lambda *args, **kwargs: opened.append(args))
    with pytest.raises(SystemExit, match="Browser/dev mode cannot open"):
        shell_module.run_browser()
    assert opened == []


def test_find_free_port() -> None:
    port = find_free_port()
    assert 0 < port < 65536


def test_resolve_mode_defaults_to_app() -> None:
    assert resolve_mode([]) == "app"
    assert resolve_mode(["studyassistant"]) == "app"


def test_resolve_mode_accepts_app_and_web() -> None:
    assert resolve_mode(["studyassistant", "app"]) == "app"
    assert resolve_mode(["studyassistant", "web"]) == "web"
    assert resolve_mode(["studyassistant", "mcp"]) == "mcp"


def test_resolve_mode_rejects_unknown() -> None:
    with pytest.raises(SystemExit, match="unknown mode: desktop"):
        resolve_mode(["studyassistant", "desktop"])


def test_spa_served_when_built(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html><body>spa</body></html>")
    settings = Settings(data_dir=tmp_path / "data", spa_dist=dist, log_level="WARNING")
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert "spa" in response.text


def test_spa_deep_link_serves_index_html(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html><body>spa</body></html>")
    settings = Settings(data_dir=tmp_path / "data", spa_dist=dist, log_level="WARNING")
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/courses/3/sections/9")
        assert response.status_code == 200
        assert "spa" in response.text


def test_spa_fallback_does_not_shadow_api_404(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html><body>spa</body></html>")
    settings = Settings(data_dir=tmp_path / "data", spa_dist=dist, log_level="WARNING")
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/api/v1/no-such-endpoint")
        assert response.status_code == 404
        assert response.headers["content-type"].startswith("application/json")


def test_root_hint_when_not_built(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, spa_dist=tmp_path / "missing-dist", log_level="WARNING")
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert response.json()["detail"].startswith("frontend not built")


def test_explicit_spa_dist_without_index_not_served(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    settings = Settings(data_dir=tmp_path, spa_dist=empty, log_level="WARNING")
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get("/").json()["detail"].startswith("frontend not built")


def test_shell_rendered_beacon_sets_state(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, spa_dist=tmp_path / "missing-dist", log_level="WARNING")
    app = create_app(settings)
    assert getattr(app.state, "spa_rendered", False) is False
    with TestClient(app) as client:
        response = client.post("/api/v1/shell/rendered")
    assert response.status_code == 204
    assert app.state.spa_rendered is True
