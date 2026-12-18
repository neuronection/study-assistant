import copy

import pytest

from app.services.source.locate import (
    LegacyLocatorAdapter,
    SourceJumpTarget,
    source_locator,
)


def _source_locator_fixture() -> dict[str, object]:
    return source_locator(
        format_id="code",
        revision_id="11111111-1111-1111-1111-111111111111",
        revision_key="a" * 64,
        unit_key="code",
        unit_kind="code",
        source_digest="b" * 64,
        text="alpha\nbeta",
        start_byte=2,
        end_byte=5,
    )


def test_v1_chunk_text_locators_unchanged_never_reinterpreted_and_v2_jump_uses_source_helper() -> (
    None
):
    chunk = {
        "coordinate_space": "chunk",
        "chunk_id": "chunk-1",
        "char_start": 0,
        "char_end": 5,
        "start": 0,
        "end": 5,
        "line": 1,
    }
    original = copy.deepcopy(chunk)
    adapted = LegacyLocatorAdapter.adapt(1, chunk)
    assert adapted.schema_version == 1
    assert adapted.prior_format is True
    assert adapted.coordinate_space == "chunk"
    assert adapted.raw == original
    assert adapted.as_dict() == original
    assert chunk == original
    with pytest.raises(ValueError):
        LegacyLocatorAdapter.jump_target(1, chunk)

    text_locator = {
        "coordinate_space": "extraction",
        "page": 2,
        "start": 10,
        "end": 20,
    }
    text_adapted = LegacyLocatorAdapter.adapt(1, text_locator)
    assert text_adapted.coordinate_space == "extraction"
    assert text_adapted.raw == text_locator
    assert text_adapted.prior_format is True
    assert text_adapted.is_prior_format is True

    missing_version = LegacyLocatorAdapter.adapt(None, text_locator)
    assert missing_version.schema_version == 1
    assert missing_version.prior_format is True

    v2_locator = _source_locator_fixture()
    v2 = LegacyLocatorAdapter.adapt(2, v2_locator)
    assert v2.schema_version == 2
    assert v2.prior_format is False
    assert v2.coordinate_space == "source"
    assert v2.raw == v2_locator
    jump = LegacyLocatorAdapter.jump_target(2, v2_locator)
    assert isinstance(jump, SourceJumpTarget)
    assert jump.revision_id == "11111111-1111-1111-1111-111111111111"
    assert jump.revision_key == "a" * 64
    assert jump.unit_key == "code"
    assert jump.unit_kind == "code"
    assert jump.start_byte == 2
    assert jump.end_byte == 5
    assert jump.start_utf16 == 2
    assert jump.end_utf16 == 5
    assert jump.line_start == 1
    assert jump.line_end == 2
    assert jump.column_start == 2
    assert jump.column_end == 5

    wrong_space = {**v2_locator, "coordinate_space": "chunk"}
    with pytest.raises(ValueError):
        LegacyLocatorAdapter.jump_target(2, wrong_space)
    with pytest.raises(ValueError):
        LegacyLocatorAdapter.jump_target(
            2,
            {"coordinate_space": "source", "start_byte": 4, "end_byte": 4},
        )
