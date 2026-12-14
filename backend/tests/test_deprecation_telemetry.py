"""Plan 89-5: alias-hit telemetry for study's deprecated route aliases.

The telemetry must record exactly one ``deprecated_route_hit`` line per alias
request, keyed by the canonical target, without logging query strings,
headers, bodies or user ids.
"""

from __future__ import annotations

import logging

import pytest
from fastapi import Response
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.api.deprecations import canonical_alias, deprecation_headers

LOGGER = "app.api.deprecations"
EVENT = "deprecated_route_hit"


def _hits(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [
        record
        for record in caplog.records
        if record.name == LOGGER and record.getMessage().startswith(EVENT)
    ]


def _assert_single_hit(
    caplog: pytest.LogCaptureFixture, *, alias: str, canonical: str, method: str
) -> None:
    hits = _hits(caplog)
    assert len(hits) == 1, [record.getMessage() for record in hits]
    assert hits[0].getMessage() == (
        f"{EVENT} product=study alias={alias} canonical={canonical} method={method}"
    )


def _request(path: str, method: str = "GET") -> Request:
    return Request(
        {
            "type": "http",
            "method": method,
            "scheme": "http",
            "path": path,
            "query_string": b"secret=leak-me",
            "headers": [],
            "server": ("testserver", 80),
        }
    )


def test_alias_request_emits_one_record(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger=LOGGER):
        response = client.get("/api/v1/models")
    assert response.status_code == 200, response.text
    _assert_single_hit(caplog, alias="/api/v1/models", canonical="/api/v1/ai/models", method="GET")


def test_alias_subpath_keeps_its_suffix(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger=LOGGER):
        response = client.get("/api/v1/providers/presets")
    assert response.status_code == 200, response.text
    _assert_single_hit(
        caplog,
        alias="/api/v1/providers",
        canonical="/api/v1/ai/providers/presets",
        method="GET",
    )


def test_alias_mapping_keeps_the_documented_subpath_suffix() -> None:
    assert canonical_alias("/api/v1/skills/versions") == (
        "/api/v1/skills",
        "/api/v1/tools/skills/versions",
    )


def test_canonical_path_emits_no_record(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger=LOGGER):
        response = client.get("/api/v1/ai/models")
    assert response.status_code == 200, response.text
    assert _hits(caplog) == []


def test_unrelated_path_emits_no_record(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger=LOGGER):
        response = client.get("/api/v1/health")
    assert response.status_code == 200, response.text
    assert _hits(caplog) == []


def test_unmatched_alias_logs_raw_path_with_empty_canonical(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger=LOGGER):
        deprecation_headers(_request("/api/v1/unknown", method="DELETE"), Response())
    _assert_single_hit(caplog, alias="/api/v1/unknown", canonical="", method="DELETE")
