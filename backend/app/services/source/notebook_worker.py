"""Embedded stdlib-only notebook v4 projector worker source (plan 118 S2-N).

The source is embedded in the application module and executed with
``sys.executable -I -B -c NOTEBOOK_WORKER_SOURCE`` so packaging never depends
on a child script path. It reads bounded notebook bytes from stdin and writes
one compact UTF-8 JSON document to stdout: either
``{"units":[{ordinal,cell_type,text,byte_length,source_digest}]}`` or
``{"refusal":"<closed refusal code>"}``. Only cell source text is returned;
outputs, attachments, metadata, execution_count and preserved notebook cell
ids are ignored and never emitted.
"""

from __future__ import annotations

from .limits import (
    NOTEBOOK_CPU_SECONDS,
    NOTEBOOK_MAX_MEMORY_MB,
    NOTEBOOK_WORKER_STDOUT_MAX_BYTES,
    SOURCE_JSON_MAX_DEPTH,
    SOURCE_MAX_CELL_SOURCE_BYTES,
    SOURCE_MAX_NOTEBOOK_CELLS,
    SOURCE_MAX_NOTEBOOK_FILE_BYTES,
    SOURCE_MAX_PROJECTED_BYTES,
)

_WORKER_TEMPLATE = r'''"""Embedded notebook v4 projector worker (stdin JSON -> stdout JSON)."""

import hashlib
import json
import sys
import unicodedata

try:
    import resource
except Exception:
    resource = None


MAX_FILE_BYTES = __MAX_FILE_BYTES__
MAX_CELLS = __MAX_CELLS__
MAX_CELL_BYTES = __MAX_CELL_BYTES__
MAX_PROJECTED_BYTES = __MAX_PROJECTED_BYTES__
MAX_DEPTH = __MAX_DEPTH__
STDOUT_MAX_BYTES = __STDOUT_MAX_BYTES__
MEMORY_MB = __MEMORY_MB__
CPU_SECONDS = __CPU_SECONDS__

_ALLOWED_CELL_TYPES = frozenset(("code", "markdown", "raw"))
_UTF8_BOM = b"\xef\xbb\xbf"
_UTF_BOMS = (
    b"\x00\x00\xfe\xff",
    b"\xff\xfe\x00\x00",
    b"\xfe\xff",
    b"\xff\xfe",
)
_BIDI_AND_INVISIBLE = frozenset(
    (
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
    )
)
class _DuplicateKey(Exception):
    pass


def _apply_limits():
    if resource is None:
        return
    try:
        memory = int(MEMORY_MB) * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    except Exception:
        pass
    try:
        cpu = int(CPU_SECONDS)
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    except Exception:
        pass


def _write(payload):
    try:
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8", "strict")
    except Exception:
        encoded = b'{"refusal":"projection_failed"}'
    try:
        sys.stdout.buffer.write(encoded)
        sys.stdout.buffer.flush()
    except Exception:
        pass


def _refuse(code):
    _write({"refusal": str(code)})


def _depth_exceeded(text):
    depth = 0
    index = 0
    length = len(text)
    while index < length:
        quote = text.find('"', index)
        end = length if quote == -1 else quote
        position = index
        while position < end:
            char = text[position]
            if char == "{" or char == "[":
                depth += 1
                if depth > MAX_DEPTH:
                    return True
            elif char == "}" or char == "]":
                if depth > 0:
                    depth -= 1
            position += 1
        if quote == -1:
            return False
        closing_search = quote + 1
        while True:
            closing = text.find('"', closing_search)
            if closing == -1:
                return False
            backslashes = 0
            probe = closing - 1
            while probe > quote and text[probe] == "\\":
                backslashes += 1
                probe -= 1
            if backslashes % 2 == 0:
                index = closing + 1
                break
            closing_search = closing + 1
    return False


def _reject_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKey()
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("nonfinite")


def _cell_text_error(text):
    if "\u0000" in text:
        return "binary_or_undecodable"
    for char in text:
        if char in "\t\n\r":
            continue
        code = ord(char)
        if 0xD800 <= code <= 0xDFFF:
            return "unsafe_text"
        if unicodedata.category(char) == "Cc":
            return "unsafe_text"
        if char in _BIDI_AND_INVISIBLE:
            return "unsafe_text"
    return None


def main():
    _apply_limits()
    try:
        raw = sys.stdin.buffer.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            _refuse("file_too_large")
            return
        if raw.startswith(_UTF_BOMS):
            _refuse("binary_or_undecodable")
            return
        body = raw[len(_UTF8_BOM):] if raw.startswith(_UTF8_BOM) else raw
        if b"\x00" in body:
            _refuse("binary_or_undecodable")
            return
        try:
            text = body.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            _refuse("binary_or_undecodable")
            return
        if _depth_exceeded(text):
            _refuse("depth_exceeded")
            return
        try:
            document = json.loads(
                text,
                object_pairs_hook=_reject_duplicates,
                parse_constant=_reject_constant,
            )
        except _DuplicateKey:
            _refuse("duplicate_key")
            return
        except (ValueError, RecursionError):
            _refuse("malformed_notebook")
            return
        if not isinstance(document, dict):
            _refuse("malformed_notebook")
            return
        nbformat = document.get("nbformat")
        if isinstance(nbformat, bool) or not isinstance(nbformat, int) or nbformat != 4:
            _refuse("malformed_notebook")
            return
        cells = document.get("cells")
        if not isinstance(cells, list):
            _refuse("malformed_notebook")
            return
        if len(cells) > MAX_CELLS:
            _refuse("too_many_cells")
            return
        units = []
        total = 0
        for ordinal, cell in enumerate(cells):
            if not isinstance(cell, dict):
                _refuse("malformed_notebook")
                return
            cell_type = cell.get("cell_type")
            if not isinstance(cell_type, str) or cell_type not in _ALLOWED_CELL_TYPES:
                _refuse("malformed_notebook")
                return
            source = cell.get("source")
            if isinstance(source, str):
                cell_text = source
            elif isinstance(source, list):
                parts = []
                for part in source:
                    if not isinstance(part, str):
                        _refuse("malformed_notebook")
                        return
                    parts.append(part)
                cell_text = "".join(parts)
            else:
                _refuse("malformed_notebook")
                return
            size = len(cell_text.encode("utf-8", "surrogatepass"))
            if size > MAX_CELL_BYTES:
                _refuse("cell_too_large")
                return
            total += size
            if total > MAX_PROJECTED_BYTES:
                _refuse("projected_too_large")
                return
            error = _cell_text_error(cell_text)
            if error is not None:
                _refuse(error)
                return
            try:
                encoded = cell_text.encode("utf-8", "strict")
            except UnicodeEncodeError:
                _refuse("unsafe_text")
                return
            units.append(
                {
                    "ordinal": ordinal,
                    "cell_type": cell_type,
                    "text": cell_text,
                    "byte_length": len(encoded),
                    "source_digest": hashlib.sha256(encoded).hexdigest(),
                }
            )
        payload = {"units": units}
        try:
            encoded_payload = json.dumps(
                payload,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8", "strict")
        except Exception:
            _refuse("projection_failed")
            return
        if len(encoded_payload) > STDOUT_MAX_BYTES:
            _refuse("projected_too_large")
            return
        try:
            sys.stdout.buffer.write(encoded_payload)
            sys.stdout.buffer.flush()
        except Exception:
            pass
    except MemoryError:
        _refuse("projection_failed")
    except Exception:
        _refuse("projection_failed")


main()
'''


def _render_worker_source() -> str:
    replacements = {
        "__MAX_FILE_BYTES__": str(SOURCE_MAX_NOTEBOOK_FILE_BYTES),
        "__MAX_CELLS__": str(SOURCE_MAX_NOTEBOOK_CELLS),
        "__MAX_CELL_BYTES__": str(SOURCE_MAX_CELL_SOURCE_BYTES),
        "__MAX_PROJECTED_BYTES__": str(SOURCE_MAX_PROJECTED_BYTES),
        "__MAX_DEPTH__": str(SOURCE_JSON_MAX_DEPTH),
        "__STDOUT_MAX_BYTES__": str(NOTEBOOK_WORKER_STDOUT_MAX_BYTES),
        "__MEMORY_MB__": str(NOTEBOOK_MAX_MEMORY_MB),
        "__CPU_SECONDS__": str(NOTEBOOK_CPU_SECONDS),
    }
    rendered = _WORKER_TEMPLATE
    for token, value in replacements.items():
        rendered = rendered.replace(token, value)
    return rendered


NOTEBOOK_WORKER_SOURCE = _render_worker_source()
