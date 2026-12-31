from __future__ import annotations

import io
import json
import unittest

from gnome_ext_guard.models import EgoResult
from gnome_ext_guard.render import (
    ego_cell,
    plural,
    render_table,
    styled,
    tri_yes_no,
    truncate,
    write_json,
)
from gnome_ext_guard.runtime import color_enabled


class TtyBuffer(io.StringIO):
    def isatty(self) -> bool:
        return True


class RenderTests(unittest.TestCase):
    def test_truncate_collapses_lines_and_fits(self) -> None:
        self.assertEqual(truncate("a\n  b\tc", 20), "a b c")
        self.assertEqual(truncate("abcdefgh", 5), "ab...")
        self.assertEqual(truncate("abcdefgh", 3), "abc")
        self.assertEqual(truncate("abc", 3), "abc")

    def test_table_is_plain_deterministic_and_aligned(self) -> None:
        table = render_table(
            ["Name", "Value"],
            [["alpha", "1"], ["a very long name", "22"]],
            max_widths=[8, 5],
        )
        self.assertEqual(
            table.splitlines(),
            [
                "NAME      VALUE",
                "--------  -----",
                "alpha     1",
                "a ver...  22",
            ],
        )
        self.assertNotIn("\x1b[", table)

    def test_color_only_styles_header_by_default(self) -> None:
        table = render_table(["A"], [["x"]], color=True)
        self.assertTrue(table.startswith("\x1b[1mA\x1b[0m"))

    def test_colorize_styles_selected_cells_without_changing_alignment(self) -> None:
        colored = render_table(
            ["Name", "Status", "Guard"],
            [["alpha", "ok", "-"], ["beta", "bad", "yes"]],
            colorize=lambda row, column, _cell: (
                "32" if (row, column) == (0, 1) else ("31" if (row, column) == (1, 1) else None)
            ),
        )
        plain = render_table(
            ["Name", "Status", "Guard"],
            [["alpha", "ok", "-"], ["beta", "bad", "yes"]],
        )
        self.assertIn("\x1b[32mok    \x1b[0m", colored)
        self.assertIn("\x1b[31mbad   \x1b[0m", colored)
        self.assertEqual(
            colored.replace("\x1b[32m", "").replace("\x1b[31m", "").replace("\x1b[0m", ""),
            plain,
        )
        self.assertEqual(styled("hello", "1;33", True), "\x1b[1;33mhello\x1b[0m")
        self.assertEqual(styled("hello", "1;33", False), "hello")
        self.assertEqual(styled("hello", "", True), "hello")

    def test_helpers(self) -> None:
        self.assertEqual(plural(1, "key"), "1 key")
        self.assertEqual(plural(0, "key"), "0 keys")
        self.assertEqual(plural(2, "entry", "entries"), "2 entries")
        self.assertEqual(tri_yes_no(True), "yes")
        self.assertEqual(tri_yes_no(False), "no")
        self.assertEqual(tri_yes_no(None), "?")
        self.assertEqual(ego_cell(EgoResult("compatible", version=7, pk=1)), "v7")
        self.assertEqual(ego_cell(EgoResult("incompatible")), "none")
        self.assertEqual(ego_cell(EgoResult("unlisted")), "unlisted")
        self.assertEqual(ego_cell(EgoResult("unavailable")), "error")
        self.assertEqual(ego_cell(EgoResult("not_checked")), "-")

    def test_write_json_is_sorted_unicode_and_newline_terminated(self) -> None:
        stream = io.StringIO()
        write_json(stream, {"b": "café", "a": 1})
        self.assertEqual(stream.getvalue(), '{\n  "a": 1,\n  "b": "café"\n}\n')
        self.assertEqual(json.loads(stream.getvalue())["b"], "café")

    def test_color_enabled_policy(self) -> None:
        tty = TtyBuffer()
        self.assertTrue(color_enabled(tty, {"TERM": "xterm"}))
        self.assertFalse(color_enabled(tty, {"TERM": "xterm", "NO_COLOR": ""}))
        self.assertFalse(color_enabled(tty, {"TERM": "dumb"}))
        self.assertFalse(color_enabled(io.StringIO(), {"TERM": "xterm"}))


if __name__ == "__main__":
    unittest.main()
