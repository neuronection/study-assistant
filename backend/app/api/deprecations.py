"""Deprecation response headers for the plan-89 route aliases (ADR-0084).

Every deprecated alias returns the RFC 9745 ``Deprecation`` header (an
``@``-prefixed unix timestamp for the canonical-path release) and an
RFC 8594 ``Sunset`` HTTP-date. The canonical paths carry neither. The
values are anchored to ``contracts/deprecations.json`` in dev.
"""

from __future__ import annotations

from fastapi import Response

#: The canonical path shipped on 2026-12-12 (UTC midnight).
DEPRECATION_HEADER = "@1797033600"
#: The compatibility window close (``contracts/deprecations.json``).
SUNSET_HEADER = "Wed, 30 Jun 2027 00:00:00 GMT"


def deprecation_headers(response: Response) -> None:
    """Attach the family's exact deprecation headers to an alias response."""
    response.headers["Deprecation"] = DEPRECATION_HEADER
    response.headers["Sunset"] = SUNSET_HEADER


__all__ = ["DEPRECATION_HEADER", "SUNSET_HEADER", "deprecation_headers"]
