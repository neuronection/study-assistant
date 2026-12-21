"""Study's explicit route-class rules (plan 258 T3.1 / ADR-0088).

One declaration used by both runtime (`install_identity`) and the extractor
(`scripts/extract-api-routes.py`). Every live HTTP route/mount must resolve to
exactly one closed class; the `/api` catch-all is fail-closed session auth.
"""

from __future__ import annotations

from typing import Any


def study_route_rules(*, spa_build: bool = False) -> tuple[dict[str, Any], ...]:
    """Return the closed route-class rules for Study's live HTTP surface."""
    rules: list[dict[str, Any]] = [
        # Canonical MCP descriptor (exact) and its retired descriptor alias.
        {
            "match": "exact",
            "path": "/api/v1/mcp-server/descriptor",
            "route_class": "session",
        },
        {"match": "exact", "path": "/api/v1/ai/mcp", "route_class": "session"},
        # Product-local local-harness stage forwarding route (plan 243 H1B):
        # always mounted/extracted as an exact machine route; hidden 404/403
        # on server/web before auth-kit.
        {
            "match": "exact",
            "path": "/api/v1/local/mcp-stage",
            "route_class": "machine",
        },
        # Instance facts: only exact /config is public; update-check is session.
        {"match": "exact", "path": "/api/v1/instance/config", "route_class": "public"},
        {
            "match": "exact",
            "path": "/api/v1/instance/update-check",
            "route_class": "session",
        },
        # Docs / OpenAPI / health / render beacon.
        {"match": "exact", "path": "/api/docs", "route_class": "public"},
        {"match": "exact", "path": "/openapi.json", "route_class": "public"},
        {"match": "exact", "path": "/api/v1/health", "route_class": "public"},
        {"match": "exact", "path": "/health", "route_class": "public"},
        {"match": "exact", "path": "/ready", "route_class": "public"},
        {"match": "exact", "path": "/api/v1/shell/rendered", "route_class": "public"},
        # Bootstrap exchanges.
        {
            "match": "exact",
            "path": "/api/v1/shell/exchange",
            "route_class": "bootstrap",
            "bootstrap_kind": "exchange",
        },
        {
            "match": "exact",
            "path": "/api/v1/auth/desktop/exchange",
            "route_class": "bootstrap",
            "bootstrap_kind": "exchange",
        },
        {
            "match": "exact",
            "path": "/api/v1/me/mcp-clients/exchange",
            "route_class": "bootstrap",
            "bootstrap_kind": "exchange",
        },
        # Refresh carve-out (exact route only).
        {
            "match": "exact",
            "path": "/api/v1/auth/refresh",
            "route_class": "bootstrap",
            "bootstrap_kind": "refresh",
        },
        # Auth public / session routes (explicit, not a broad exemption).
        {"match": "exact", "path": "/api/v1/auth/login", "route_class": "public"},
        {"match": "exact", "path": "/api/v1/auth/register", "route_class": "public"},
        {"match": "exact", "path": "/api/v1/auth/demo", "route_class": "public"},
        {"match": "prefix", "path": "/api/v1/auth/mfa", "route_class": "public"},
        {"match": "prefix", "path": "/api/v1/auth/setup", "route_class": "public"},
        {"match": "exact", "path": "/api/v1/auth/logout", "route_class": "session"},
        {"match": "exact", "path": "/api/v1/auth/logout-all", "route_class": "session"},
        {"match": "exact", "path": "/api/v1/auth/me", "route_class": "session"},
        {"match": "prefix", "path": "/api/v1/auth/step-up", "route_class": "session"},
        # Connected clients management (exact exchange overrides the prefix).
        {"match": "prefix", "path": "/api/v1/me/mcp-clients", "route_class": "management"},
        # Native external-harness proposal approval/read API (session only).
        {"match": "prefix", "path": "/api/v1/proposals", "route_class": "session"},
        # Native staged-selection claim/consume/discard API (session only).
        {"match": "prefix", "path": "/api/v1/staged-selections", "route_class": "session"},
        # Navigation-served shell-exempt session prefixes. The upload POST at
        # exact /personas/media is NOT shell-exempt; only GET subresources are.
        {
            "match": "prefix",
            "path": "/api/v1/blobs",
            "route_class": "session",
            "shell_exempt": True,
        },
        {"match": "exact", "path": "/api/v1/personas/media", "route_class": "session"},
        {
            "match": "prefix",
            "path": "/api/v1/personas/media",
            "route_class": "session",
            "shell_exempt": True,
        },
    ]
    if spa_build:
        rules.append(
            {
                "match": "mount",
                "path": "/",
                "route_class": "public",
                "static": True,
                "opaque": True,
            }
        )
    else:
        rules.append({"match": "exact", "path": "/", "route_class": "public"})
    rules.append(
        {
            "match": "prefix",
            "path": "/api",
            "route_class": "session",
            "catch_all": True,
        }
    )
    return tuple(rules)


__all__ = ["study_route_rules"]
