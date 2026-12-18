"""Versioned projector registry keyed by source format."""

from __future__ import annotations

from collections.abc import Callable

from ...core.vocab import SourceFormat
from .errors import SourceRefusal
from .limits import SOURCE_PROJECTOR_VERSION
from .projectors import ProjectedUnit
from .projectors.code import project_code

Projector = Callable[..., list[ProjectedUnit]]


def _project_notebook_unavailable(data: bytes, *, filename: str) -> list[ProjectedUnit]:
    del data, filename
    raise SourceRefusal("unsupported_format")


PROJECTORS: dict[str, Projector] = {
    SourceFormat.CODE.value: project_code,
    SourceFormat.NOTEBOOK.value: _project_notebook_unavailable,
}


def projector_for(
    format_id: str,
    projector_version: str = SOURCE_PROJECTOR_VERSION,
) -> Projector | None:
    if projector_version != SOURCE_PROJECTOR_VERSION:
        return None
    return PROJECTORS.get(format_id)


def supported_formats() -> frozenset[str]:
    return frozenset({SourceFormat.CODE.value})
