#!/usr/bin/env python3
"""Emit the Study Assistant live route table (schema 2, mount/class aware).

Plan 258 T3.1 / ADR-0088: the extractor reads the vendored
``contracts/api-route-classes.json`` byte-identically (validated against the
auth-kit copy), classifies every live route/mount through Study's single rule
declaration, and writes ``contracts/api-routes.extracted.json`` with
``route_class``, ``source``, ``bootstrap_kind``, ``shell_exempt`` and exact
overrides. The deliberate no-SPA extraction shape emits the ``GET /``
placeholder; the SPA-build shape is covered by the route-class fixtures.

Usage:
  scripts/extract-api-routes.py --write   # regenerate the committed artifact
  scripts/extract-api-routes.py --check   # exit 1 on drift (default)
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import sys
from pathlib import Path
from typing import Any

# The boot guard pins keys for production; extraction is a build step and
# must not need a live deployment secret.
os.environ.setdefault("SA_APP_ENV", "test")

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND = REPO_ROOT / "backend"
ARTIFACT = REPO_ROOT / "contracts" / "api-routes.extracted.json"
ROUTE_CLASSES = REPO_ROOT / "contracts" / "api-route-classes.json"
PRODUCT = "study-assistant"

#: Canonical and alias prefixes (ADR-0084 plan 89-2 + tools.mcp-server split).
COMMON_PREFIXES: dict[str, tuple[str, ...]] = {
    "tools.personas": (
        "/api/v1/personas",
        "/api/v1/persona-defaults",
        "/api/v1/admin/personas",
        "/api/v1/admin/persona-defaults",
    ),
    "ai.providers": ("/api/v1/ai/providers", "/api/v1/providers"),
    "ai.models": ("/api/v1/ai/models", "/api/v1/models"),
    "ai.tasks": ("/api/v1/ai/tasks", "/api/v1/tasks"),
    "tools.catalog": ("/api/v1/tools/catalog", "/api/v1/ai/tools"),
    "tools.connectors": ("/api/v1/tools/connectors", "/api/v1/mcp"),
    "tools.mcp-server": ("/api/v1/mcp-server",),
    "tools.web-search": ("/api/v1/tools/web-search", "/api/v1/search-providers"),
    "tools.skills": ("/api/v1/tools/skills", "/api/v1/skills"),
}

#: Route-level deprecation ids from dev/contracts/deprecations.json.
ROUTE_DEPRECATIONS: dict[str, str] = {
    "/api/v1/providers": "route-study-providers",
    "/api/v1/models": "route-study-models",
    "/api/v1/tasks": "route-study-tasks",
    "/api/v1/search-providers": "route-study-search-providers",
    "/api/v1/mcp": "route-study-mcp",
    "/api/v1/ai/tools": "route-study-ai-tools",
    "/api/v1/skills": "route-study-skills",
    "/api/v1/persona-defaults": "route-study-persona-defaults",
    "/api/v1/admin/persona-defaults": "route-study-admin-persona-defaults",
    "/api/v1/ai/mcp": "route-study-ai-mcp",
}


def common_resource(path: str) -> str | None:
    for resource, prefixes in COMMON_PREFIXES.items():
        for prefix in prefixes:
            if path == prefix or path.startswith(prefix + "/"):
                return resource
    return None


def deprecation_id(path: str) -> str | None:
    matches = [
        (prefix, dep_id)
        for prefix, dep_id in ROUTE_DEPRECATIONS.items()
        if path == prefix or path.startswith(prefix + "/")
    ]
    if not matches:
        return None
    matches.sort(key=lambda item: len(item[0]), reverse=True)
    return matches[0][1]


def _vendored_contract() -> dict[str, Any]:
    """Load the Study-vendored route-class contract byte-identically."""
    from nx_auth import route_classes

    raw = ROUTE_CLASSES.read_bytes()
    auth_contract = Path(route_classes.__file__).with_name("contracts") / "api-route-classes.json"
    if auth_contract.is_file() and auth_contract.read_bytes() != raw:
        raise SystemExit(
            "contracts/api-route-classes.json is not byte-identical to the auth-kit vendored copy"
        )
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SystemExit(f"contracts/api-route-classes.json is malformed: {error}") from error
    route_classes.validate_contract(data)
    return data


def extracted_routes() -> list[dict[str, Any]]:
    import tempfile

    from alembic import command
    from alembic.config import Config

    sys.path.insert(0, str(BACKEND))
    from nx_auth.route_classes import build_classifier

    from app.auth.route_rules import study_route_rules
    from app.core.config import Settings
    from app.main import create_app

    _vendored_contract()
    classifier = build_classifier(study_route_rules(spa_build=False))

    with tempfile.TemporaryDirectory() as data_dir:
        root = Path(data_dir)
        db_path = root / "study.sqlite3"
        alembic_cfg = Config(str(BACKEND / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(BACKEND / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
        command.upgrade(alembic_cfg, "head")
        settings = Settings(
            data_dir=root,
            config_dir=root / "config",
            spa_dist=root / "no-spa",
            log_level="WARNING",
            app_env="test",
            # Include the debug docs route so live route-class coverage sees it.
            debug=True,
        )
        app = create_app(settings)
        schema = app.openapi()
        route_rows = {
            str(route.path): route
            for route in app.routes
            if getattr(route, "path", None) in {"/api/docs", "/openapi.json"}
        }
        mounts = [route for route in app.routes if route.__class__.__name__ == "Mount"]

    http_methods = {"get", "put", "post", "delete", "patch", "trace"}
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for path, methods in schema.get("paths", {}).items():
        for raw_method, operation in methods.items():
            if raw_method.lower() not in http_methods:
                continue
            method = raw_method.upper()
            name = str(operation.get("operationId") or f"{method.lower()}_{path}")
            classification = classifier.classify(method, path)
            row: dict[str, Any] = {
                "method": method,
                "path": path,
                "name": name,
                "route_class": classification.route_class,
                "source": "mount" if classification.source == "mount" else "router",
            }
            if classification.bootstrap_kind is not None:
                row["bootstrap_kind"] = classification.bootstrap_kind
            if classification.shell_exempt:
                row["shell_exempt"] = True
            resource = common_resource(path)
            if resource is not None:
                row["common_resource"] = resource
            dep_id = deprecation_id(path)
            if operation.get("deprecated") is True or dep_id is not None:
                row["deprecated"] = True
                if dep_id is not None:
                    row["deprecation_id"] = dep_id
            rows.append(row)
            seen.add((method, path))

    # /api/docs and /openapi.json are Starlette routes outside OpenAPI.
    for doc_path, doc_name in (
        ("/api/docs", "api_docs"),
        ("/openapi.json", "openapi_json"),
    ):
        if doc_path in route_rows and ("GET", doc_path) not in seen:
            classification = classifier.classify("GET", doc_path)
            rows.append(
                {
                    "method": "GET",
                    "path": doc_path,
                    "name": doc_name,
                    "route_class": classification.route_class,
                    "source": "mount" if classification.source == "mount" else "router",
                }
            )
            seen.add(("GET", doc_path))

    # Mount markers (opaque ASGI/static mounts), e.g. conditional SPA "/".
    route_classes = {route.path for route in mounts}
    if "/" in route_classes:
        for route in mounts:
            if route.path != "/":
                continue
            classification = classifier.classify("*", "/")
            row = {
                "method": "*",
                "path": "/",
                "name": "spa",
                "route_class": classification.route_class,
                "source": "mount",
                "static": bool(classification.static),
                "product_local": bool(classification.product_local),
                "opaque": True,
            }
            if classification.shell_exempt:
                row["shell_exempt"] = True
            rows.append(row)
    # Strip any route row shadowed by a mount marker at the same path/method.
    rows.sort(
        key=lambda row: (str(row["path"]), str(row.get("method", "")), str(row.get("name", "")))
    )
    return rows


def render() -> str:
    payload = {
        "schema": 2,
        "product": PRODUCT,
        "generated_by": "scripts/extract-api-routes.py",
        "routes": extracted_routes(),
    }
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--write", action="store_true", help="rewrite contracts/api-routes.extracted.json"
    )
    group.add_argument(
        "--check", action="store_true", help="fail when the live route table differs (default)"
    )
    args = parser.parse_args()

    rendered = render()
    if args.write or not ARTIFACT.is_file():
        ARTIFACT.parent.mkdir(parents=True, exist_ok=True)
        ARTIFACT.write_text(rendered, encoding="utf-8")
        print(f"{ARTIFACT.relative_to(REPO_ROOT)} written")
        return 0

    committed = ARTIFACT.read_text(encoding="utf-8")
    if committed == rendered:
        print(f"{ARTIFACT.relative_to(REPO_ROOT)} OK")
        return 0

    diff = "\n".join(
        difflib.unified_diff(
            committed.splitlines(),
            rendered.splitlines(),
            fromfile="api-routes.extracted.json (committed)",
            tofile="live route table",
            lineterm="",
        )
    )
    print("API route extraction drift detected:", file=sys.stderr)
    print(diff, file=sys.stderr)
    print(
        "\nIf this change is deliberate, regenerate the artifact:\n"
        "  python scripts/extract-api-routes.py --write",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
