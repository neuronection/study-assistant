from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ProjectedUnit:
    unit_key: str
    ordinal: int
    kind: str
    text: str
    byte_length: int
    source_digest: str
    line_starts: list[int]
    line_count: int
    enrichment: dict[str, Any] | None = None
