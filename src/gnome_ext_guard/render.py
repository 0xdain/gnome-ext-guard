"""Dependency-free human and JSON rendering helpers."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import TextIO

from .models import EgoResult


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
) -> str:
    """Render a deterministic plain-text table with two spaces between columns."""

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

    def format_row(cells: Sequence[str]) -> str:
        return "  ".join(cell.ljust(widths[index]) for index, cell in enumerate(cells)).rstrip()

    lines = [format_row([header.upper() for header in headers])]
    lines.append("  ".join("-" * width for width in widths))
    lines.extend(format_row(row) for row in cleaned_rows)
    table = "\n".join(lines)
    if color:
        header_line, rest = table.split("\n", 1)
        table = f"\x1b[1m{header_line}\x1b[0m\n{rest}"
    return table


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
