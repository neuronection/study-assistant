# ruff: noqa: E501
import hashlib

import pytest

from app.services.source import limits
from app.services.source.errors import SourceRefusal
from app.services.source.locate import (
    byte_to_utf16,
    compute_line_starts,
    position_at,
    selection_coordinates,
    utf16_to_byte,
)
from app.services.source.projectors.code import (
    canonical_code_text,
    ensure_safe_source_text,
    project_code,
)


def test_limits_contract_values() -> None:
    assert limits.SOURCE_MAX_CODE_FILE_BYTES == 512 * 1024
    assert limits.SOURCE_MAX_NOTEBOOK_FILE_BYTES == 16 * 1024 * 1024
    assert limits.SOURCE_MAX_NOTEBOOK_CELLS == 500
    assert limits.SOURCE_MAX_CELL_SOURCE_BYTES == 256 * 1024
    assert limits.SOURCE_MAX_PROJECTED_BYTES == 1024 * 1024
    assert limits.SOURCE_MAX_LINE_INDEX_ENTRIES == 100_000
    assert limits.SOURCE_MAX_PYTHON_SYMBOLS == 500
    assert limits.SOURCE_UNIT_SLICE_DEFAULT_BYTES == 16_384
    assert limits.SOURCE_UNIT_SLICE_MAX_BYTES == 65_536
    assert limits.SOURCE_UNIT_PAGE_DEFAULT == 50
    assert limits.SOURCE_UNIT_PAGE_MAX == 200
    assert limits.SOURCE_JSON_MAX_DEPTH == 64
    assert limits.NOTEBOOK_WALL_TIMEOUT_SECONDS == 10
    assert limits.NOTEBOOK_CPU_SECONDS == 5
    assert limits.NOTEBOOK_MAX_MEMORY_MB == 256
    assert limits.NOTEBOOK_WORKER_UNIT_FRAMING_BYTES == 1024
    assert limits.NOTEBOOK_WORKER_PROTOCOL_HEADER_BYTES == 65_536
    assert limits.NOTEBOOK_WORKER_STDOUT_MAX_BYTES == 2_674_688
    assert limits.SOURCE_PROJECTION_MAX_CONCURRENCY == 2
    assert limits.SOURCE_PROJECTION_PER_PROFILE_CONCURRENCY == 1
    assert limits.SOURCE_PROJECTOR_VERSION == "1"


def test_code_golden_offsets_bom_crlf_cr_lf_emoji_combining_empty_lines() -> None:
    payload = "\ufeffline1\r\nline2\nline3\rline4".encode()
    units = project_code(payload, filename="sample.py")
    assert len(units) == 1
    unit = units[0]
    assert unit.unit_key == "code"
    assert unit.ordinal == 0
    assert unit.kind == "code"
    assert unit.text == "line1\r\nline2\nline3\rline4"
    assert unit.byte_length == len(unit.text.encode("utf-8"))
    assert unit.source_digest == hashlib.sha256(unit.text.encode("utf-8")).hexdigest()
    assert unit.line_starts == [0, 7, 13, 19]
    assert unit.line_count == 4

    emoji = "a😀e\u0301\n"
    emoji_units = project_code(emoji.encode(), filename="emoji.txt")
    emoji_unit = emoji_units[0]
    assert emoji_unit.line_starts == [0, len(emoji.encode())]
    assert emoji_unit.line_starts == [0, 9]
    assert emoji_unit.line_count == 2
    assert emoji_unit.byte_length == len(emoji.encode())
    assert byte_to_utf16(emoji, 1) == 1
    assert byte_to_utf16(emoji, len("a😀".encode())) == 3
    assert byte_to_utf16(emoji, len("a😀e\u0301".encode())) == 5
    assert utf16_to_byte(emoji, 3) == len("a😀".encode())
    with pytest.raises(ValueError):
        utf16_to_byte(emoji, 2)

    empty = project_code(b"", filename="empty.txt")[0]
    assert empty.text == ""
    assert empty.byte_length == 0
    assert empty.line_starts == [0]
    assert empty.line_count == 1
    assert empty.source_digest == hashlib.sha256(b"").hexdigest()

    trailing = project_code(b"a\n", filename="a.txt")[0]
    assert trailing.line_starts == [0, 2]
    assert trailing.line_count == 2


def test_coordinate_rule_multiline_midline_line_end_column_end_on_last_line_single_line_and_terminators() -> (
    None
):
    text = "ab\r\ncd\nef\rgh"
    assert compute_line_starts(text) == [0, 4, 7, 10]

    single = selection_coordinates(text, 1, 2)
    assert (single.line_start, single.column_start) == (1, 1)
    assert (single.line_end, single.column_end) == (2, 2)
    assert (single.start_utf16, single.end_utf16) == (1, 2)

    single_line = selection_coordinates(text, 0, 2)
    assert (single_line.line_start, single_line.column_start) == (1, 0)
    assert (single_line.line_end, single_line.column_end) == (2, 2)

    multi = selection_coordinates(text, 1, 8)
    assert (multi.line_start, multi.column_start) == (1, 1)
    assert (multi.line_end, multi.column_end) == (4, 1)
    assert (multi.start_utf16, multi.end_utf16) == (1, 8)

    after_crlf = selection_coordinates(text, 0, 4)
    assert (after_crlf.line_start, after_crlf.column_start) == (1, 0)
    assert (after_crlf.line_end, after_crlf.column_end) == (2, 2)
    assert after_crlf.end_utf16 == 4

    after_lf = selection_coordinates(text, 4, 7)
    assert (after_lf.line_start, after_lf.column_start) == (2, 0)
    assert (after_lf.line_end, after_lf.column_end) == (3, 2)
    assert after_lf.end_utf16 == 7

    after_cr = selection_coordinates(text, 7, 10)
    assert (after_cr.line_start, after_cr.column_start) == (3, 0)
    assert (after_cr.line_end, after_cr.column_end) == (4, 2)
    assert after_cr.end_utf16 == 10

    unit_end = selection_coordinates(text, 0, len(text.encode()))
    assert (unit_end.line_start, unit_end.column_start) == (1, 0)
    assert (unit_end.line_end, unit_end.column_end) == (5, 2)
    assert unit_end.line_end == len(compute_line_starts(text)) + 1 == 5

    with pytest.raises(ValueError):
        selection_coordinates(text, 0, 3)
    with pytest.raises(ValueError):
        selection_coordinates(text, 3, 4)
    with pytest.raises(ValueError):
        selection_coordinates(text, 0, 0)
    with pytest.raises(ValueError):
        selection_coordinates("a😀b", 0, 2)

    pos = position_at(text, 7)
    assert (pos.line, pos.column, pos.utf16, pos.line_index) == (3, 0, 7, 2)
    pos_mid = position_at(text, 8)
    assert (pos_mid.line, pos_mid.column, pos_mid.utf16) == (3, 1, 8)


def test_code_rejects_binary_utf16_nul_unsafe_text_invalid_utf8() -> None:
    cases = [
        ("utf16le", b"\xff\xfea\x00\x00", "binary_or_undecodable"),
        ("utf16be", b"\xfe\xff\x00a", "binary_or_undecodable"),
        ("utf32le", b"\xff\xfe\x00\x00a\x00\x00\x00", "binary_or_undecodable"),
        ("utf32be", b"\x00\x00\xfe\xff\x00\x00\x00a", "binary_or_undecodable"),
        ("nul", b"a\x00b", "binary_or_undecodable"),
        ("invalid_utf8", b"abc\xff", "binary_or_undecodable"),
        ("overlong", b"\xc0\xaf", "binary_or_undecodable"),
        ("control", b"a\x07b", "unsafe_text"),
        ("bidi", "a\u202eb".encode(), "unsafe_text"),
        ("bom_twice", b"\xef\xbb\xbf\xef\xbb\xbfabc", "unsafe_text"),
    ]
    for name, data, code in cases:
        with pytest.raises(SourceRefusal) as excinfo:
            project_code(data, filename=f"{name}.txt")
        assert excinfo.value.refusal_code == code

    assert canonical_code_text(b"a\tb\r\nc\rd") == "a\tb\r\nc\rd"
    with pytest.raises(SourceRefusal) as excinfo:
        ensure_safe_source_text("ok\ud800")
    assert excinfo.value.refusal_code == "unsafe_text"


def test_code_size_cap_refuses_before_decode() -> None:
    over = b"\xff" * (limits.SOURCE_MAX_CODE_FILE_BYTES + 1)
    with pytest.raises(SourceRefusal) as excinfo:
        project_code(over, filename="big.py")
    assert excinfo.value.refusal_code == "file_too_large"
    with pytest.raises(SourceRefusal) as excinfo:
        canonical_code_text(over, max_bytes=limits.SOURCE_MAX_CODE_FILE_BYTES)
    assert excinfo.value.refusal_code == "file_too_large"


def test_line_index_and_projected_caps_typed_refusals_no_units(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    many_lines = b"\n" * (limits.SOURCE_MAX_LINE_INDEX_ENTRIES + 1)
    with pytest.raises(SourceRefusal) as excinfo:
        project_code(many_lines, filename="lines.txt")
    assert excinfo.value.refusal_code == "line_index_exceeded"

    import app.services.source.projectors.code as code_module

    monkeypatch.setattr(code_module, "SOURCE_MAX_PROJECTED_BYTES", 3)
    with pytest.raises(SourceRefusal) as excinfo:
        project_code(b"abcd", filename="projected.txt")
    assert excinfo.value.refusal_code == "projected_too_large"


def test_python_ast_symbols_parse_only_off_loop_truncation_and_syntax_error_readable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = (
        "class Shape:\n    def area(self):\n        return 1\n\nasync def later():\n    return 2\n"
    )
    unit = project_code(source.encode(), filename="shape.py")[0]
    assert unit.text == source
    assert unit.enrichment is not None
    symbols = unit.enrichment["symbols"]
    assert [symbol["name"] for symbol in symbols] == ["Shape", "area", "later"]
    assert [symbol["kind"] for symbol in symbols] == ["class", "method", "async_function"]
    assert symbols[0]["start_line"] == 1 and symbols[0]["end_line"] == 3
    assert unit.enrichment["symbols_truncated"] is False

    non_python = project_code(source.encode(), filename="shape.txt")[0]
    assert non_python.enrichment is None

    syntax_error = project_code(b"def broken(:\n", filename="broken.py")[0]
    assert syntax_error.text == "def broken(:\n"
    assert syntax_error.enrichment is None

    many = "".join(f"def f{index}():\n    pass\n" for index in range(600))
    capped = project_code(many.encode(), filename="many.py")[0]
    assert capped.enrichment is not None
    assert len(capped.enrichment["symbols"]) == limits.SOURCE_MAX_PYTHON_SYMBOLS
    assert capped.enrichment["symbols"][0]["name"] == "f0"
    assert capped.enrichment["symbols"][-1]["name"] == "f499"
    assert capped.enrichment["symbols_truncated"] is True

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("user code must never be executed")

    monkeypatch.setattr("builtins.exec", forbidden)
    monkeypatch.setattr("builtins.eval", forbidden)
    import_only = b"import os\nos.system('echo nope')\n"
    unit = project_code(import_only, filename="danger.py")[0]
    assert unit.text == "import os\nos.system('echo nope')\n"
