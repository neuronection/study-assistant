import ctypes
import json
import os
import socket
import sys
import threading
import time
import webbrowser
from collections.abc import Callable, MutableMapping, Sequence
from pathlib import Path
from typing import Any, TypedDict

import structlog
import uvicorn
import webview
from fastapi import FastAPI

from .api.desktop import DesktopFileAccess
from .core.config import get_settings
from .local import (
    BrowserEntrypointError,
    configure_browser_entrypoint,
    preflight_browser_entrypoint,
)
from .main import create_app

logger = structlog.get_logger(__name__)

_RENDERED_SENTINEL_SEC = 10.0

_SNAP_POLLUTED_VARS = (
    "LD_LIBRARY_PATH",
    "LD_PRELOAD",
    "GDK_BACKEND",
    "GIO_MODULE_DIR",
    "GSETTINGS_SCHEMA_DIR",
    "XDG_DATA_HOME",
    "XDG_CONFIG_DIRS",
    "XDG_CACHE_HOME",
)


def sanitize_environment(
    environ: MutableMapping[str, str] | None = None,
) -> MutableMapping[str, str]:
    env: MutableMapping[str, str] = os.environ if environ is None else environ

    def get(name: str) -> str | None:
        return env.get(name)

    def put(name: str, value: str) -> None:
        env[name] = value

    def drop(name: str) -> None:
        env.pop(name, None)

    for name in _SNAP_POLLUTED_VARS:
        original = get(f"{name}_VSCODE_SNAP_ORIG")
        if original is not None:
            if original:
                put(name, original)
            else:
                drop(name)
            continue
        value = get(name)
        if not value:
            continue
        if name in ("LD_LIBRARY_PATH", "LD_PRELOAD"):
            kept = [e for e in value.split(":") if e and "/snap/" not in e]
            if kept:
                put(name, ":".join(kept))
            else:
                drop(name)
        elif "/snap/" in value:
            drop(name)
    return env


def find_free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class WindowState(TypedDict, total=False):
    width: int
    height: int
    x: int
    y: int
    maximized: bool


WINDOW_STATE_FILE = "window-state.json"
DEFAULT_WINDOW_WIDTH = 1280
DEFAULT_WINDOW_HEIGHT = 800
MIN_WINDOW_WIDTH = 640
MIN_WINDOW_HEIGHT = 480
VISIBLE_MARGIN = 80


def default_window_state() -> WindowState:
    return {"width": DEFAULT_WINDOW_WIDTH, "height": DEFAULT_WINDOW_HEIGHT}


def _screen_for(x: int, y: int, screens: Sequence[Any]) -> Any | None:
    for screen in screens:
        if screen.x <= x < screen.x + screen.width and screen.y <= y < screen.y + screen.height:
            return screen
    return None


def clamp_window_state(state: WindowState, screens: Sequence[Any]) -> WindowState:
    width = state.get("width", DEFAULT_WINDOW_WIDTH)
    height = state.get("height", DEFAULT_WINDOW_HEIGHT)
    clamped: WindowState = {"width": width, "height": height}
    if "maximized" in state:
        clamped["maximized"] = bool(state["maximized"])
    if not screens:
        return clamped

    primary = screens[0]
    screen = primary
    if "x" in state and "y" in state:
        screen = _screen_for(int(state["x"]), int(state["y"]), screens) or primary
    width = max(MIN_WINDOW_WIDTH, min(width, screen.width))
    height = max(MIN_WINDOW_HEIGHT, min(height, screen.height))
    clamped["width"] = width
    clamped["height"] = height

    if "x" in state and "y" in state:
        left_limit = screen.x - width + VISIBLE_MARGIN
        right_limit = screen.x + screen.width - VISIBLE_MARGIN
        x = max(left_limit, min(int(state["x"]), right_limit))
        y = max(screen.y, min(int(state["y"]), screen.y + screen.height - VISIBLE_MARGIN))
        clamped["x"] = x
        clamped["y"] = y
    else:
        clamped["x"] = screen.x + (screen.width - width) // 2
        clamped["y"] = screen.y + (screen.height - height) // 2
    return clamped


class WindowGeometryTracker:
    def __init__(
        self,
        width: int,
        height: int,
        x: int,
        y: int,
        maximized: bool = False,
    ) -> None:
        self._placed = (x, y)
        self._base: tuple[int, int] | None = None
        self._pre_maximize: tuple[int, int] | None = None
        self.state: WindowState = {
            "width": width,
            "height": height,
            "x": x,
            "y": y,
            "maximized": maximized,
        }

    def on_moved(self, x: int, y: int) -> None:
        if self.state.get("maximized"):
            return
        if self._base is None:
            self._base = (x, y)
            return
        self.state["x"] = self._placed[0] + x - self._base[0]
        self.state["y"] = self._placed[1] + y - self._base[1]

    def on_resized(self, width: int, height: int) -> None:
        if self.state.get("maximized"):
            return
        self.state["width"] = width
        self.state["height"] = height

    def on_maximized(self) -> None:
        self._pre_maximize = (self.state["width"], self.state["height"])
        self.state["maximized"] = True

    def on_restored(self) -> None:
        self.state["maximized"] = False
        if self._pre_maximize is not None:
            self.state["width"], self.state["height"] = self._pre_maximize


def _window_state_path(data_dir: Path) -> Path:
    return data_dir / WINDOW_STATE_FILE


def load_window_state(data_dir: Path, screens: Sequence[Any]) -> WindowState:
    path = _window_state_path(data_dir)
    state: WindowState = default_window_state()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            state = {
                "width": int(raw.get("width", DEFAULT_WINDOW_WIDTH)),
                "height": int(raw.get("height", DEFAULT_WINDOW_HEIGHT)),
            }
            if isinstance(raw.get("x"), int) and isinstance(raw.get("y"), int):
                state["x"] = raw["x"]
                state["y"] = raw["y"]
            if isinstance(raw.get("maximized"), bool):
                state["maximized"] = raw["maximized"]
    except (OSError, ValueError, TypeError):
        return default_window_state()
    return clamp_window_state(state, screens)


def save_window_state(data_dir: Path, state: WindowState) -> None:
    path = _window_state_path(data_dir)
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(dict(state)), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def run_browser() -> None:
    # Browser mode has no pywebview bridge: fresh profiles boot in
    # authenticated desktop mode (first-user registration/login), and an
    # existing open desktop profile is refused clearly instead of showing
    # a dead login gate. Existing profile mode is init-only.
    configure_browser_entrypoint()
    try:
        preflight_browser_entrypoint()
        settings = get_settings()
        # Attach the cookie shell gate (plan 258 §4.6) before the app is
        # built — create_app arms it only for shell-attached processes;
        # shell-less desktop dev (run-dev.sh) stays ungated. (The desktop
        # identity itself is declared by app/local.py's bootstrap.)
        os.environ["SA_SHELL"] = "1"
        app = create_app(settings)
        app.state.stage_ipc_host = settings.host
        app.state.stage_ipc_port = settings.port
    except BrowserEntrypointError as error:
        raise SystemExit(f"\n{error}\n") from None
    url = f"http://{settings.host}:{settings.port}"
    threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    uvicorn.run(app, host=settings.host, port=settings.port, log_level=settings.log_level.lower())


def _egl_probe() -> bool:
    try:
        egl = ctypes.CDLL("libEGL.so.1")
        egl.eglGetDisplay.restype = ctypes.c_void_p
        egl.eglGetDisplay.argtypes = [ctypes.c_void_p]
        display = egl.eglGetDisplay(ctypes.c_void_p(0))
        if not display:
            return False
        egl.eglInitialize.restype = ctypes.c_uint32
        egl.eglInitialize.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        initialized = egl.eglInitialize(display, None, None)
        egl.eglTerminate(display)
        return bool(initialized)
    except Exception:
        return False


_MESA_EGL_JSON = Path("/usr/share/glvnd/egl_vendor.d/50_mesa.json")


def _software_render_env(env: MutableMapping[str, str]) -> None:
    env["LIBGL_ALWAYS_SOFTWARE"] = "1"
    env["WEBKIT_DISABLE_DMABUF_RENDERER"] = "1"
    env["WEBKIT_DISABLE_COMPOSITING_MODE"] = "1"
    # X11 is the most compatible WebKit surface — the Wayland path forces
    # the EGL/DMABUF machinery even with the knobs above.
    env["GDK_BACKEND"] = "x11"
    # WebKitGTK's bubblewrap sandbox silently kills the WebProcess in
    # some packaged-app layouts (page never loads, blank view).
    env["WEBKIT_DISABLE_SANDBOX"] = "1"
    # LIBGL_ALWAYS_SOFTWARE only steers Mesa; when glvnd's default EGL/GLX
    # vendor is broken hardware (EGL_BAD_PARAMETER even with every knob
    # above), pinning Mesa's vendor makes the software path reachable
    # (career-assistant v0.11.x field report on Mint 22).
    if _MESA_EGL_JSON.exists():
        env["__EGL_VENDOR_LIBRARY_FILENAMES"] = str(_MESA_EGL_JSON)
        env["__GLX_VENDOR_LIBRARY_NAME"] = "mesa"


def apply_webkit_compat_env(
    environ: MutableMapping[str, str] | None = None,
    marker: Path | None = None,
) -> MutableMapping[str, str]:
    """Force software WebKit rendering when the machine has no usable GPU.

    Skipped when the GPU path is forced with `SA_WEBKIT_GPU=1`; the probe
    is skipped when a previous relaunch already marked the soft fallback
    (`SA_WEBKIT_SOFT_FALLBACK=1`) or when the persisted marker exists —
    the marker lets every later boot start in software instead of
    repeating the blank + relaunch cycle.
    """
    env: MutableMapping[str, str] = os.environ if environ is None else environ
    if sys.platform != "linux" or env.get("SA_WEBKIT_GPU") == "1":
        return env
    persisted = marker is not None and marker.exists()
    if env.get("SA_WEBKIT_SOFT_FALLBACK") != "1" and not persisted and _egl_probe():
        return env
    _software_render_env(env)
    if marker is not None:
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("1", encoding="utf-8")
        except OSError:
            pass
    return env


_MODE_WORDS = {"app", "web", "mcp", "reset"}


def _relaunch_argv(mode: str) -> list[str]:
    extra = [arg for arg in sys.argv[1:] if arg not in _MODE_WORDS]
    if getattr(sys, "frozen", False):
        return [sys.executable, *extra, mode]
    return [sys.executable, "-m", "studyassistant", *extra, mode]


def _plan_fallback(env: MutableMapping[str, str]) -> tuple[str, str]:
    if env.get("SA_WEBKIT_SOFT_FALLBACK") == "1":
        env["SA_WEBKIT_BROWSER_FALLBACK"] = "1"
        return "web", "webkit_still_dead_relaunching_browser_mode"
    env["SA_WEBKIT_SOFT_FALLBACK"] = "1"
    return "app", "webkit_renderer_dead_relaunching_software"


def _relaunch_self() -> None:
    mode, event = _plan_fallback(os.environ)
    argv = _relaunch_argv(mode)
    logger.warning("%s — relaunching %s (%s)", event, mode, " ".join(argv))
    os.execv(argv[0], argv)


def _watch_renderer(
    app: FastAPI, cancel: threading.Event, timeout_sec: float, relaunch: Callable[[], None]
) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if getattr(app.state, "spa_rendered", False) or cancel.is_set():
            return
        time.sleep(0.25)
    if cancel.is_set() or getattr(app.state, "spa_rendered", False):
        return
    relaunch()


class DesktopBridge:
    def __init__(
        self,
        access: DesktopFileAccess,
        *,
        code_issuer: Callable[[], str] | None = None,
    ) -> None:
        self._access = access
        self._code_issuer = code_issuer
        self._window: webview.Window | None = None

    def _bind(self, window: webview.Window) -> None:
        self._window = window

    def issue_shell_code(self) -> str | None:
        """Mint a fresh one-time shell bootstrap code from process memory.

        Exposed to the SPA through pywebview's js_api only; the code is
        single-use, short-lived and boot-bound (auth-kit
        `ShellBootstrapStore`) and never travels in a URL, storage or log.
        """
        issuer = self._code_issuer
        if issuer is None:
            return None
        return issuer()

    def pick_folder(self) -> str | None:
        window = self._window
        if window is None:
            return None
        selected = window.create_file_dialog(webview.FileDialog.FOLDER)
        if not selected:
            return None
        folder = selected[0]
        try:
            self._access.register_root(folder)
        except OSError:
            logger.warning("desktop_folder_register_failed", folder=folder)
            return None
        return folder

    def pick_data_dir(self) -> str | None:
        window = self._window
        if window is None:
            return None
        selected = window.create_file_dialog(webview.FileDialog.FOLDER)
        return selected[0] if selected else None


def run() -> None:
    sanitize_environment()
    # Attach the cookie shell gate (plan 258 §4.6) before create_app — see
    # run_browser(). (The desktop identity itself is declared by
    # app/local.py's bootstrap.)
    os.environ["SA_SHELL"] = "1"
    settings = get_settings()
    apply_webkit_compat_env(marker=Path(settings.data_dir) / "webkit_soft_fallback")
    app = create_app(settings)
    desktop_files = DesktopFileAccess()
    app.state.desktop_files = desktop_files
    auth = getattr(app.state, "auth", None)
    code_issuer = (
        auth.issue_shell_code
        if auth is not None and getattr(auth, "shell_attached", False)
        else None
    )
    bridge = DesktopBridge(desktop_files, code_issuer=code_issuer)
    port = find_free_port()
    app.state.stage_ipc_host = settings.host
    app.state.stage_ipc_port = port
    server = uvicorn.Server(
        uvicorn.Config(app, host=settings.host, port=port, log_level=settings.log_level.lower())
    )
    thread = threading.Thread(target=server.run, name="uvicorn", daemon=True)
    thread.start()
    sentinel_cancel = threading.Event()
    gpu_forced = os.environ.get("SA_WEBKIT_GPU") == "1"
    render_mode = (
        "forced-gpu"
        if gpu_forced
        else ("software" if os.environ.get("WEBKIT_DISABLE_DMABUF_RENDERER") == "1" else "gpu")
    )
    logger.warning(
        "webkit render mode: %s (soft_fallback=%s persisted=%s mesa_json=%s session=%s)",
        render_mode,
        os.environ.get("SA_WEBKIT_SOFT_FALLBACK", "0"),
        (Path(settings.data_dir) / "webkit_soft_fallback").exists(),
        _MESA_EGL_JSON.exists(),
        os.environ.get("XDG_SESSION_TYPE", "?"),
    )
    if sys.platform == "linux" and not gpu_forced:
        threading.Thread(
            target=_watch_renderer,
            args=(app, sentinel_cancel, _RENDERED_SENTINEL_SEC, _relaunch_self),
            name="webkit-sentinel",
            daemon=True,
        ).start()
    state = load_window_state(settings.data_dir, webview.screens)
    # No shell secret in the URL: the SPA asks the bridge js_api for a fresh
    # one-time code and exchanges it same-origin in a JSON POST body.
    spa_url = f"http://{settings.host}:{port}"
    created = webview.create_window(
        settings.app_name,
        spa_url,
        width=state["width"],
        height=state["height"],
        x=state.get("x"),
        y=state.get("y"),
        maximized=state.get("maximized", False),
        js_api=bridge,
    )
    if created is None:
        raise RuntimeError("webview window creation failed")
    window = created
    bridge._bind(window)
    tracker = WindowGeometryTracker(
        width=state["width"],
        height=state["height"],
        x=state.get("x", 0),
        y=state.get("y", 0),
        maximized=state.get("maximized", False),
    )
    window.events.moved += tracker.on_moved
    window.events.resized += tracker.on_resized
    window.events.maximized += tracker.on_maximized
    window.events.restored += tracker.on_restored

    def persist_window_state() -> None:
        save_window_state(settings.data_dir, tracker.state)

    window.events.closed += persist_window_state
    webview.start(private_mode=False, debug=settings.debug)
    sentinel_cancel.set()
    server.should_exit = True
    thread.join(timeout=5)
