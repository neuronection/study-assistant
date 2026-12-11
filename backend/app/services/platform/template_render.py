"""Restricted ``{{variable}}`` template renderer (plan 87 §4.6 / plan 88a).

Only allowlisted variable substitution is supported. There are no
expressions, filters, loops, conditionals, includes, imports, macros or
attribute traversal — a template may not execute code. Unknown variables,
structural Jinja syntax and oversized templates are rejected at save time
and are never rendered from the database.

The allowlist is the product's code-owned ``CONTEXT_VARS``; a stored
template can never widen it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

TOKEN_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
# A lone `}}` is ordinary text (JSON examples in prompts use it); only an
# opening template delimiter starts syntax the restricted dialect refuses.
UNSUPPORTED_MARKERS = ("{{", "{%", "{#")

MAX_TEMPLATE_BYTES = 8 * 1024
MAX_RENDERED_BYTES = 16 * 1024
MAX_SUBSTITUTIONS = 100


class TemplateError(ValueError):
    """A template uses syntax outside the restricted dialect."""


def _encode_size(value: str) -> int:
    return len(value.encode("utf-8"))


def _reject_unparsed(template: str, spans: list[tuple[int, int]]) -> None:
    last = 0
    for start, end in spans:
        fragment = template[last:start]
        if any(marker in fragment for marker in UNSUPPORTED_MARKERS):
            raise TemplateError("template contains unsupported syntax")
        last = end
    tail = template[last:]
    if any(marker in tail for marker in UNSUPPORTED_MARKERS):
        raise TemplateError("template contains unsupported syntax")


def validate_template(template: str, allowed: Mapping[str, Any]) -> None:
    """Raise ``TemplateError`` unless the template is plain allowed tokens."""
    if not isinstance(template, str):
        raise TemplateError("template must be a string")
    if _encode_size(template) > MAX_TEMPLATE_BYTES:
        raise TemplateError(
            f"template exceeds the {MAX_TEMPLATE_BYTES}-byte size limit"
        )
    matches = list(TOKEN_RE.finditer(template))
    if len(matches) > MAX_SUBSTITUTIONS:
        raise TemplateError(
            f"template exceeds the {MAX_SUBSTITUTIONS}-substitution limit"
        )
    for match in matches:
        name = match.group(1)
        if name not in allowed:
            raise TemplateError(f"unknown template variable '{name}'")
    _reject_unparsed(template, [match.span() for match in matches])


def render_template(
    template: str,
    context: Mapping[str, Any] | None,
    allowed: Mapping[str, Any],
) -> str:
    """Substitute allowlisted variables; never evaluate template code."""
    validate_template(template, allowed)
    values = context or {}
    rendered = TOKEN_RE.sub(
        lambda match: ""
        if values.get(match.group(1)) is None
        else str(values.get(match.group(1))),
        template,
    )
    encoded = rendered.encode("utf-8")
    if len(encoded) > MAX_RENDERED_BYTES:
        rendered = encoded[:MAX_RENDERED_BYTES].decode("utf-8", errors="ignore")
    return rendered
