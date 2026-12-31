from __future__ import annotations

import unittest

from gnome_ext_guard.gvariant import GvariantError, format_string_array, parse_string_array


class StringArrayParsingTests(unittest.TestCase):
    def test_parses_regular_and_typed_values(self) -> None:
        self.assertEqual(
            parse_string_array("['alpha@test', 'beta@test']"), ("alpha@test", "beta@test")
        )
        self.assertEqual(parse_string_array("[]"), ())
        self.assertEqual(parse_string_array("@as []"), ())
        self.assertEqual(parse_string_array("  ['one'] \n"), ("one",))
        self.assertEqual(parse_string_array("['quote\\'d']"), ("quote'd",))

    def test_rejects_non_array_or_non_string_values(self) -> None:
        for value in ("", "'single'", "['ok', 3]", "('a',)", "[unquoted]", "@as 5", "[", "{}"):
            with self.subTest(value=value), self.assertRaises(GvariantError):
                parse_string_array(value)


class StringArrayFormattingTests(unittest.TestCase):
    def test_round_trip(self) -> None:
        cases = [
            (),
            ("alpha@test",),
            ("alpha@test", "beta@test"),
            ("quote'd", "back\\slash"),
            ("line\nbreak",),
        ]
        for values in cases:
            with self.subTest(values=values):
                text = format_string_array(values)
                self.assertEqual(parse_string_array(text), values)

    def test_empty_uses_typed_gvariant(self) -> None:
        self.assertEqual(format_string_array([]), "@as []")


if __name__ == "__main__":
    unittest.main()
