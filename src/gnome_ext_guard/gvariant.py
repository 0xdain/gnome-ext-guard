"""Small helpers for the GVariant string-array values stored in dconf."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable

_TYPE_ANNOTATION_RE = re.compile(r"^@[A-Za-z0-9_]+\s*")


class GvariantError(ValueError):
    """A dconf value was not a string array in the expected GVariant form."""


def parse_string_array(text: str) -> tuple[str, ...]:
    """Parse a dconf/GVariant array of strings, including ``@as []``."""

    value = text.strip()
    if not value:
        raise GvariantError("empty value is not a GVariant string array")
    if value.startswith("@"):
        value = _TYPE_ANNOTATION_RE.sub("", value, count=1)
    if not (value.startswith("[") and value.endswith("]")):
        raise GvariantError(f"expected a GVariant array of strings, got {text[:60]!r}")
    try:
        parsed = ast.literal_eval(value)
    except (SyntaxError, ValueError) as exc:
        raise GvariantError(f"invalid GVariant string array: {exc}") from exc
    if not isinstance(parsed, list) or any(not isinstance(item, str) for item in parsed):
        raise GvariantError("expected a GVariant array containing only strings")
    return tuple(parsed)


def _quote(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f"'{escaped}'"


def format_string_array(values: Iterable[str]) -> str:
    """Format strings as a GVariant string array accepted by ``dconf write``."""

    items = list(values)
    if not items:
        return "@as []"
    return "[" + ", ".join(_quote(item) for item in items) + "]"
