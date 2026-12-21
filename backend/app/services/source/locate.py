"""Unit-relative line, byte and UTF-16 coordinates for source units.

All offsets are relative to one unit's canonical text (``source_units.text``).
Line numbers are 1-based for locators; columns are 0-based UTF-16 code-unit
offsets from the start of the line, excluding the terminator. Line terminators
are ``\\r\\n``, ``\\n`` and lone ``\\r``; ``\\r\\n`` is one terminator and a
range boundary may never split it.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

LOCATOR_SCHEMA_VERSION_SOURCE = 2
LOCATOR_SCHEMA_VERSION_PRIOR = 1
LOCATOR_SCHEMA_VERSION_EXTERNAL = 3
SOURCE_COORDINATE_SPACE = "source"
EXTERNAL_COORDINATE_SPACE = "external"


def _utf16_units(chunk: str) -> int:
    units = 0
    for char in chunk:
        code = ord(char)
        if 0xD800 <= code <= 0xDFFF:
            raise ValueError("text contains an unpaired surrogate")
        units += 2 if code > 0xFFFF else 1
    return units


def _decode_bytes(chunk: bytes) -> str:
    try:
        return chunk.decode("utf-8", errors="strict")
    except UnicodeDecodeError as error:
        raise ValueError("offset is not a UTF-8 character boundary") from error


def _line_table(text: str) -> tuple[list[int], list[int], bytes]:
    try:
        data = text.encode("utf-8", errors="strict")
    except UnicodeEncodeError as error:
        raise ValueError("text contains an unpaired surrogate") from error
    starts = [0]
    ends: list[int] = []
    index = 0
    length = len(data)
    while index < length:
        byte = data[index]
        if byte == 0x0A:
            ends.append(index)
            index += 1
            starts.append(index)
        elif byte == 0x0D:
            ends.append(index)
            if index + 1 < length and data[index + 1] == 0x0A:
                index += 2
            else:
                index += 1
            starts.append(index)
        else:
            index += 1
    ends.append(length)
    return starts, ends, data


def compute_line_starts(text: str) -> list[int]:
    starts, _ends, _data = _line_table(text)
    return starts


def line_count(text: str) -> int:
    return len(compute_line_starts(text))


def _validate_offset(data: bytes, offset: int, *, reject_crlf_split: bool = True) -> None:
    if isinstance(offset, bool) or not isinstance(offset, int):
        raise ValueError("offset must be an integer")
    if offset < 0 or offset > len(data):
        raise ValueError("offset is out of range")
    if offset < len(data) and (data[offset] & 0xC0) == 0x80:
        raise ValueError("offset is not a UTF-8 character boundary")
    if offset > 0:
        _decode_bytes(data[:offset])
    if (
        reject_crlf_split
        and offset > 0
        and offset < len(data)
        and data[offset - 1] == 0x0D
        and data[offset] == 0x0A
    ):
        raise ValueError("offset splits a CRLF terminator")


def byte_to_utf16(text: str, byte_offset: int) -> int:
    starts, ends, data = _line_table(text)
    del starts, ends
    _validate_offset(data, byte_offset)
    return _utf16_units(_decode_bytes(data[:byte_offset]))


def utf16_to_byte(text: str, utf16_offset: int) -> int:
    if isinstance(utf16_offset, bool) or not isinstance(utf16_offset, int):
        raise ValueError("UTF-16 offset must be an integer")
    if utf16_offset < 0:
        raise ValueError("UTF-16 offset is out of range")
    data = text.encode("utf-8", errors="strict")
    units = 0
    byte_offset = 0
    for char in text:
        if units == utf16_offset:
            return byte_offset
        width = 2 if ord(char) > 0xFFFF else 1
        if units + width > utf16_offset:
            raise ValueError("UTF-16 offset splits a surrogate pair")
        units += width
        byte_offset += len(char.encode("utf-8"))
    if units == utf16_offset:
        return len(data)
    raise ValueError("UTF-16 offset is out of range")


@dataclass(frozen=True)
class Position:
    line: int
    column: int
    utf16: int
    line_index: int


@dataclass(frozen=True)
class SourceRangeCoordinates:
    start_byte: int
    end_byte: int
    start_utf16: int
    end_utf16: int
    line_start: int
    line_end: int
    column_start: int
    column_end: int


def position_at(text: str, byte_offset: int) -> Position:
    starts, ends, data = _line_table(text)
    _validate_offset(data, byte_offset)
    line_index = bisect_right(starts, byte_offset) - 1
    if line_index < 0:
        line_index = 0
    content_end = ends[line_index]
    if byte_offset > content_end:
        raise ValueError("offset is inside a line terminator")
    column = _utf16_units(_decode_bytes(data[starts[line_index] : byte_offset]))
    total = _utf16_units(_decode_bytes(data[:byte_offset]))
    return Position(
        line=line_index + 1,
        column=column,
        utf16=total,
        line_index=line_index,
    )


def selection_coordinates(text: str, start_byte: int, end_byte: int) -> SourceRangeCoordinates:
    starts, ends, data = _line_table(text)
    _validate_offset(data, start_byte)
    _validate_offset(data, end_byte)
    if start_byte >= end_byte:
        raise ValueError("selection must be non-empty")
    start_index = bisect_right(starts, start_byte) - 1
    if start_index < 0:
        start_index = 0
    if start_byte > ends[start_index]:
        raise ValueError("start offset is inside a line terminator")
    column_start = _utf16_units(_decode_bytes(data[starts[start_index] : start_byte]))
    start_utf16 = _utf16_units(_decode_bytes(data[:start_byte]))
    end_utf16 = _utf16_units(_decode_bytes(data[:end_byte]))

    end_index = bisect_right(starts, end_byte) - 1
    if end_index < 0:
        end_index = 0
    if end_byte == starts[end_index] and end_index > 0:
        last_line = end_index - 1
        line_end = end_index + 1
        column_end = _utf16_units(_decode_bytes(data[starts[last_line] : ends[last_line]]))
    else:
        last_line = end_index
        if end_byte > ends[last_line]:
            raise ValueError("end offset is inside a line terminator")
        line_end = end_index + 2
        column_end = _utf16_units(_decode_bytes(data[starts[last_line] : end_byte]))
    return SourceRangeCoordinates(
        start_byte=start_byte,
        end_byte=end_byte,
        start_utf16=start_utf16,
        end_utf16=end_utf16,
        line_start=start_index + 1,
        line_end=line_end,
        column_start=column_start,
        column_end=column_end,
    )


def slice_bytes(text: str, start_byte: int, count: int) -> tuple[str, int, int]:
    """Validate a bounded slice and return (text slice, start, end)."""
    starts, ends, data = _line_table(text)
    del starts, ends
    _validate_offset(data, start_byte)
    if start_byte == len(data):
        return "", start_byte, start_byte
    end_byte = min(start_byte + count, len(data))
    _validate_offset(data, end_byte)
    return _decode_bytes(data[start_byte:end_byte]), start_byte, end_byte


def source_locator(
    *,
    format_id: str,
    revision_id: str,
    revision_key: str,
    unit_key: str,
    unit_kind: str,
    source_digest: str,
    text: str,
    start_byte: int,
    end_byte: int,
) -> dict[str, Any]:
    coordinates = selection_coordinates(text, start_byte, end_byte)
    return {
        "coordinate_space": SOURCE_COORDINATE_SPACE,
        "format_id": format_id,
        "revision_id": revision_id,
        "revision_key": revision_key,
        "unit_key": unit_key,
        "unit_kind": unit_kind,
        "source_digest": source_digest,
        "start_byte": coordinates.start_byte,
        "end_byte": coordinates.end_byte,
        "start_utf16": coordinates.start_utf16,
        "end_utf16": coordinates.end_utf16,
        "line_start": coordinates.line_start,
        "line_end": coordinates.line_end,
        "column_start": coordinates.column_start,
        "column_end": coordinates.column_end,
    }


@dataclass(frozen=True)
class AdaptedLocator:
    schema_version: int
    prior_format: bool
    coordinate_space: str | None
    raw: dict[str, Any]

    @property
    def is_prior_format(self) -> bool:
        return self.prior_format

    @property
    def is_external(self) -> bool:
        return (
            self.schema_version == LOCATOR_SCHEMA_VERSION_EXTERNAL
            or self.coordinate_space == EXTERNAL_COORDINATE_SPACE
        )

    @property
    def is_source(self) -> bool:
        return (
            self.schema_version == LOCATOR_SCHEMA_VERSION_SOURCE
            and self.coordinate_space == SOURCE_COORDINATE_SPACE
        )

    def as_dict(self) -> dict[str, Any]:
        return dict(self.raw)


@dataclass(frozen=True)
class SourceJumpTarget:
    revision_id: str
    revision_key: str
    format_id: str
    unit_key: str
    unit_kind: str
    source_digest: str
    start_byte: int
    end_byte: int
    start_utf16: int
    end_utf16: int
    line_start: int
    line_end: int
    column_start: int
    column_end: int


class LegacyLocatorAdapter:
    """Reads schema version 1 locators unchanged with an explicit flag.

    Prior-format locators keep their ``chunk``/``extraction`` coordinate space
    and offsets are never reinterpreted as source bytes.
    """

    @staticmethod
    def adapt(
        locator_schema_version: int | None,
        locator: Mapping[str, Any] | None,
    ) -> AdaptedLocator:
        version = 1 if locator_schema_version is None else int(locator_schema_version)
        raw = dict(locator) if locator is not None else {}
        space = raw.get("coordinate_space")
        coordinate_space = space if isinstance(space, str) else None
        return AdaptedLocator(
            schema_version=version,
            prior_format=version == LOCATOR_SCHEMA_VERSION_PRIOR,
            coordinate_space=coordinate_space,
            raw=raw,
        )

    @staticmethod
    def jump_target(
        locator_schema_version: int | None,
        locator: Mapping[str, Any] | None,
    ) -> SourceJumpTarget:
        adapted = LegacyLocatorAdapter.adapt(locator_schema_version, locator)
        if adapted.schema_version == LOCATOR_SCHEMA_VERSION_EXTERNAL or not adapted.is_source:
            raise ValueError("locator is not a source locator")
        raw = adapted.raw

        def required_int(key: str) -> int:
            value = raw.get(key)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"source locator field '{key}' is invalid")
            return value

        def required_str(key: str) -> str:
            value = raw.get(key)
            if not isinstance(value, str) or not value:
                raise ValueError(f"source locator field '{key}' is invalid")
            return value

        start_byte = required_int("start_byte")
        end_byte = required_int("end_byte")
        if start_byte < 0 or end_byte <= start_byte:
            raise ValueError("source locator byte range is invalid")
        return SourceJumpTarget(
            revision_id=required_str("revision_id"),
            revision_key=required_str("revision_key"),
            format_id=required_str("format_id"),
            unit_key=required_str("unit_key"),
            unit_kind=required_str("unit_kind"),
            source_digest=required_str("source_digest"),
            start_byte=start_byte,
            end_byte=end_byte,
            start_utf16=required_int("start_utf16"),
            end_utf16=required_int("end_utf16"),
            line_start=required_int("line_start"),
            line_end=required_int("line_end"),
            column_start=required_int("column_start"),
            column_end=required_int("column_end"),
        )
