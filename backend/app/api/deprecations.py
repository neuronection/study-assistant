"""Deprecation response headers and alias-hit telemetry (ADR-0084 / plan 89-5).

Every old-path alias returns the RFC 9745 ``Deprecation`` header (an
``@``-prefixed unix timestamp for the canonical-path release) and an
RFC 8594 ``Sunset`` HTTP-date. The canonical paths carry neither. The
values are anchored to ``contracts/deprecations.json`` in dev.

Each alias request also emits exactly one structured, greppable
``alias_route_hit`` record keyed by the canonical target, so a soak
can prove zero alias traffic before a retired path is removed.
"""

from __future__ import annotations

import logging

from fastapi import Request, Response

logger = logging.getLogger(__name__)

#: The canonical path shipped on 2026-12-12 (UTC midnight).
DEPRECATION_HEADER = "@1797033600"
#: The compatibility window close (``contracts/deprecations.json``).
SUNSET_HEADER = "Wed, 30 Jun 2027 00:00:00 GMT"

#: The versioned API base; the table names paths, it makes no calls.
_API = "/api/v1"

#: Study alias path -> canonical replacement (``contracts/deprecations.json``).
ALIAS_CANONICAL: dict[str, str] = {
    f"{_API}/providers": f"{_API}/ai/providers",
    f"{_API}/models": f"{_API}/ai/models",
    f"{_API}/tasks": f"{_API}/ai/tasks",
    f"{_API}/search-providers": f"{_API}/tools/web-search",
    f"{_API}/mcp": f"{_API}/tools/connectors",
    f"{_API}/ai/mcp": f"{_API}/mcp-server/descriptor",
    f"{_API}/ai/tools": f"{_API}/tools/catalog",
    f"{_API}/skills": f"{_API}/tools/skills",
    f"{_API}/persona-defaults": f"{_API}/personas/default",
    f"{_API}/admin/persona-defaults": f"{_API}/admin/personas/default",
}

#: Longest prefix first, so a nested alias is never shadowed by a shorter one.
_ALIAS_PREFIXES = tuple(sorted(ALIAS_CANONICAL, key=len, reverse=True))


def canonical_alias(path: str) -> tuple[str, str]:
    """Resolve a request path to ``(alias_prefix, canonical_prefix)``.

    Longest-prefix match on a path boundary (``path == prefix`` or
    ``path.startswith(prefix + "/")``). The canonical is the fixed mapped
    prefix only — never the suffixed path — so an id-bearing suffix can
    never enter the telemetry record. An unmatched path is its own alias
    with no canonical.
    """
    for prefix in _ALIAS_PREFIXES:
        if path == prefix or path.startswith(prefix + "/"):
            return prefix, ALIAS_CANONICAL[prefix]
    return path, ""


def deprecation_headers(request: Request, response: Response) -> None:
    """Attach the family's exact deprecation headers and log the alias hit."""
    response.headers["Deprecation"] = DEPRECATION_HEADER
    response.headers["Sunset"] = SUNSET_HEADER
    alias_prefix, canonical = canonical_alias(request.url.path)
    logger.info(
        "alias_route_hit product=study alias=%s canonical=%s method=%s",
        alias_prefix,
        canonical,
        request.method,
    )


__all__ = [
    "ALIAS_CANONICAL",
    "DEPRECATION_HEADER",
    "SUNSET_HEADER",
    "canonical_alias",
    "deprecation_headers",
]
