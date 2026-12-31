"""Dependency-free human and JSON rendering helpers."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import TextIO

from .models import EgoResult


def styled(text: str, code: str, enabled: bool) -> str:
    """Wrap text in a single ANSI SGR sequence when color output is enabled."""

    if not enabled or not code:
        return text
    return f"\x1b[{code}m{text}\x1b[0m"


def truncate(text: str, limit: int) -> str:
    """Collapse a table cell to one line and fit it within a width."""

    flat = " ".join(str(text).split())
    if len(flat) <= limit:
        return flat
    if limit <= 3:
        return flat[:limit]
    return flat[: limit - 3] + "..."


def render_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    max_widths: Sequence[int] | None = None,
    color: bool = False,
    colorize: Callable[[int, int, str], str | None] | None = None,
) -> str:
    """Render a deterministic plain-text table with two spaces between columns.

    ``colorize(row_index, column_index, cell)`` may return an ANSI SGR code for
    a body cell. Padding is applied before styling, so color never affects
    column alignment.
    """

    width_count = len(headers)
    if max_widths is None:
        max_widths = [10_000] * width_count
    cleaned_rows = [
        [truncate(cell, max_widths[index]) for index, cell in enumerate(row)] for row in rows
    ]
    widths = []
    for index, header in enumerate(headers):
        widths.append(
            max(
                len(header),
                max((len(row[index]) for row in cleaned_rows), default=0),
            )
        )

    def format_row(cells: Sequence[str], row_index: int | None = None) -> str:
        formatted: list[str] = []
        for index, cell in enumerate(cells):
            padded = cell.ljust(widths[index])
            code = colorize(row_index, index, cell) if colorize and row_index is not None else None
            formatted.append(styled(padded, code or "", bool(code)))
        return "  ".join(formatted).rstrip()

    header_line = format_row([header.upper() for header in headers])
    lines = [styled(header_line, "1", color)]
    lines.append("  ".join("-" * width for width in widths))
    lines.extend(format_row(row, row_index) for row_index, row in enumerate(cleaned_rows))
    return "\n".join(lines)


def write_json(stream: TextIO, payload: object) -> None:
    json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
    stream.write("\n")


def plural(count: int, singular: str, plural_form: str | None = None) -> str:
    word = singular if count == 1 else (plural_form or singular + "s")
    return f"{count} {word}"


def tri_yes_no(value: bool | None) -> str:
    if value is True:
        return "yes"
    if value is False:
        return "no"
    return "?"


def ego_cell(ego: EgoResult) -> str:
    if ego.state == "compatible":
        return f"v{ego.version}"
    if ego.state == "incompatible":
        return "none"
    if ego.state == "unlisted":
        return "unlisted"
    if ego.state == "unavailable":
        return "error"
    return "-"
