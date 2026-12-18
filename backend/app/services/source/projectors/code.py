"""Strict UTF-8 code projector with parse-only Python symbol extraction."""

from __future__ import annotations

import ast
import hashlib
import unicodedata
from typing import Any

from ..errors import SourceRefusal
from ..limits import (
    SOURCE_MAX_CODE_FILE_BYTES,
    SOURCE_MAX_LINE_INDEX_ENTRIES,
    SOURCE_MAX_PROJECTED_BYTES,
    SOURCE_MAX_PYTHON_SYMBOLS,
)
from ..locate import compute_line_starts
from . import ProjectedUnit

_UTF_BOMS = (
    b"\x00\x00\xfe\xff",
    b"\xff\xfe\x00\x00",
    b"\xfe\xff",
    b"\xff\xfe",
)
_UTF8_BOM = b"\xef\xbb\xbf"
_BIDI_AND_INVISIBLE = frozenset(
    {
        "\u061c",
        "\u200b",
        "\u200c",
        "\u200d",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2060",
        "\u2061",
        "\u2062",
        "\u2063",
        "\u2064",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
        "\ufeff",
    }
)


def ensure_safe_source_text(text: str) -> None:
    for char in text:
        if char in "\n\r\t":
            continue
        code = ord(char)
        if 0xD800 <= code <= 0xDFFF:
            raise SourceRefusal("unsafe_text")
        if unicodedata.category(char) in {"Cc", "Cs"}:
            raise SourceRefusal("unsafe_text")
        if char in _BIDI_AND_INVISIBLE:
            raise SourceRefusal("unsafe_text")


def canonical_code_text(data: bytes, *, max_bytes: int = SOURCE_MAX_CODE_FILE_BYTES) -> str:
    if len(data) > max_bytes:
        raise SourceRefusal("file_too_large")
    if data.startswith(_UTF_BOMS) or b"\x00" in data:
        raise SourceRefusal("binary_or_undecodable")
    body = data[len(_UTF8_BOM) :] if data.startswith(_UTF8_BOM) else data
    if b"\x00" in body:
        raise SourceRefusal("binary_or_undecodable")
    try:
        text = body.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise SourceRefusal("binary_or_undecodable") from None
    if "\x00" in text:
        raise SourceRefusal("binary_or_undecodable")
    ensure_safe_source_text(text)
    return text


def _symbol_kind(node: ast.AST, parent_kind: str | None) -> str | None:
    if isinstance(node, ast.ClassDef):
        return "class"
    if isinstance(node, ast.AsyncFunctionDef):
        return "method" if parent_kind == "class" else "async_function"
    if isinstance(node, ast.FunctionDef):
        return "method" if parent_kind == "class" else "function"
    return None


def _python_enrichment(text: str) -> dict[str, Any] | None:
    try:
        tree = ast.parse(text)
    except (SyntaxError, RecursionError, MemoryError, ValueError):
        return None
    symbols: list[dict[str, Any]] = []
    state = {"truncated": False}

    def visit(nodes: list[ast.stmt], parent_kind: str | None) -> None:
        for node in nodes:
            if state["truncated"]:
                return
            kind = _symbol_kind(node, parent_kind)
            if kind is not None:
                if len(symbols) >= SOURCE_MAX_PYTHON_SYMBOLS:
                    state["truncated"] = True
                    return
                symbols.append(
                    {
                        "name": str(getattr(node, "name", "")),
                        "kind": kind,
                        "start_line": int(getattr(node, "lineno", 1)),
                        "end_line": int(
                            getattr(node, "end_lineno", getattr(node, "lineno", 1)) or 1
                        ),
                    }
                )
                child_kind = "class" if kind == "class" else "function"
                visit(list(getattr(node, "body", []) or []), child_kind)
            elif isinstance(node, (ast.Module, ast.If, ast.Try, ast.With, ast.AsyncWith)):
                visit(list(getattr(node, "body", []) or []), parent_kind)

    if isinstance(tree, ast.Module):
        visit(list(tree.body), None)
    return {"symbols": symbols, "symbols_truncated": bool(state["truncated"])}


def project_code(data: bytes, *, filename: str) -> list[ProjectedUnit]:
    text = canonical_code_text(data, max_bytes=SOURCE_MAX_CODE_FILE_BYTES)
    try:
        canonical_bytes = text.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        raise SourceRefusal("binary_or_undecodable") from None
    byte_length = len(canonical_bytes)
    if byte_length > SOURCE_MAX_PROJECTED_BYTES:
        raise SourceRefusal("projected_too_large")
    line_starts = compute_line_starts(text)
    if len(line_starts) > SOURCE_MAX_LINE_INDEX_ENTRIES:
        raise SourceRefusal("line_index_exceeded")
    digest = hashlib.sha256(canonical_bytes).hexdigest()
    enrichment = _python_enrichment(text) if filename.lower().endswith(".py") else None
    return [
        ProjectedUnit(
            unit_key="code",
            ordinal=0,
            kind="code",
            text=text,
            byte_length=byte_length,
            source_digest=digest,
            line_starts=line_starts,
            line_count=len(line_starts),
            enrichment=enrichment,
        )
    ]
