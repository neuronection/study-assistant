"""Source format detection and the default-off format feature flags."""

from __future__ import annotations

from pathlib import PurePosixPath

from ...core.config import Settings, get_settings
from ...core.vocab import MaterialKind, SourceFormat
from .limits import SOURCE_PROJECTOR_VERSION

CURATED_CODE_SUFFIXES: tuple[str, ...] = (
    ".py",
    ".pyi",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".java",
    ".kt",
    ".kts",
    ".c",
    ".h",
    ".cpp",
    ".hpp",
    ".cc",
    ".cs",
    ".go",
    ".rs",
    ".rb",
    ".php",
    ".swift",
    ".sh",
    ".bash",
    ".zsh",
    ".sql",
    ".r",
    ".lua",
    ".scala",
    ".pl",
    ".m",
    ".mm",
)

NOTEBOOK_SUFFIXES: tuple[str, ...] = (".ipynb",)

CODE_FORMAT_BY_SUFFIX: dict[str, str] = dict.fromkeys(
    CURATED_CODE_SUFFIXES, SourceFormat.CODE.value
)
SOURCE_FORMAT_BY_SUFFIX: dict[str, str] = {
    **CODE_FORMAT_BY_SUFFIX,
    **dict.fromkeys(NOTEBOOK_SUFFIXES, SourceFormat.NOTEBOOK.value),
}


def source_format_for_suffix(filename: str) -> str | None:
    suffix = PurePosixPath(filename.lower()).suffix
    return SOURCE_FORMAT_BY_SUFFIX.get(suffix)


def source_format_for_kind(kind: str) -> str | None:
    if kind == MaterialKind.CODE.value:
        return SourceFormat.CODE.value
    if kind == MaterialKind.NOTEBOOK.value:
        return SourceFormat.NOTEBOOK.value
    return None


def source_format_for_material(material: object) -> str | None:
    kind = getattr(material, "kind", None)
    return source_format_for_kind(str(kind)) if kind is not None else None


def projector_identity(format_id: str) -> tuple[str, str]:
    return format_id, SOURCE_PROJECTOR_VERSION


def source_format_enabled(format_id: str, settings: Settings | None = None) -> bool:
    active = settings or get_settings()
    if format_id == SourceFormat.CODE.value:
        return bool(active.source_code_enabled)
    if format_id == SourceFormat.NOTEBOOK.value:
        return bool(active.source_notebook_enabled)
    return False
