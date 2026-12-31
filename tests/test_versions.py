from __future__ import annotations

import unittest

from gnome_ext_guard.models import PackageUpdate
from gnome_ext_guard.versions import (
    VersionError,
    family_from_package_version,
    family_from_running_version,
    normalize_target,
    parse_pacman_updates,
)


class NormalizeTargetTests(unittest.TestCase):
    def test_modern_families(self) -> None:
        self.assertEqual(normalize_target("51"), "51")
        self.assertEqual(normalize_target("51.2"), "51")
        self.assertEqual(normalize_target(" 52.1.3 "), "52")
        self.assertEqual(normalize_target("GNOME Shell 52.0"), "52")

    def test_legacy_three_series_keeps_minor(self) -> None:
        self.assertEqual(normalize_target("3.38"), "3.38")
        self.assertEqual(normalize_target("3.38.1"), "3.38")
        self.assertEqual(normalize_target("3.6"), "3.6")

    def test_invalid_targets_have_clear_errors(self) -> None:
        for value in ("", "abc", "52beta", "39", "4.0", "3", "2.28", "51.2.3.4"):
            with self.subTest(value=value), self.assertRaises(VersionError):
                normalize_target(value)


class RunningVersionTests(unittest.TestCase):
    def test_parses_gnome_shell_output(self) -> None:
        result = family_from_running_version("GNOME Shell 51.2\n")
        self.assertEqual(result.display, "51.2")
        self.assertEqual(result.family, "51")

    def test_parses_bare_legacy_version(self) -> None:
        result = family_from_running_version("3.38.1")
        self.assertEqual(result.display, "3.38.1")
        self.assertEqual(result.family, "3.38")

    def test_rejects_output_without_version(self) -> None:
        with self.assertRaises(VersionError):
            family_from_running_version("GNOME Shell unavailable")


class PackageVersionTests(unittest.TestCase):
    def test_epoch_and_pkgrel_are_stripped(self) -> None:
        cases = {
            "1:51.2-1.1": "51",
            "1:52.0-1": "52",
            "40.5-2": "40",
            "3.38.1-1": "3.38",
            "3.36-2": "3.36",
            "1:52.0+r12-1": "52",
        }
        for package_version, expected in cases.items():
            with self.subTest(package_version=package_version):
                self.assertEqual(family_from_package_version(package_version), expected)

    def test_rejects_non_numeric_package_versions(self) -> None:
        for value in ("git", "1:unknown-1", "3-1"):
            with self.subTest(value=value), self.assertRaises(VersionError):
                family_from_package_version(value)


class PacmanParsingTests(unittest.TestCase):
    def test_parses_updates_and_ignores_other_lines(self) -> None:
        output = (
            "gnome-shell 1:51.2-1.1 -> 1:52.0-1\n"
            "linux 6.18.1-1 -> 6.18.2-1\n"
            "not an update line\n"
            "weird 1:unknown-1 -> 1:unknown-2\n"
        )
        updates = parse_pacman_updates(output)
        self.assertEqual(
            updates,
            (
                PackageUpdate("gnome-shell", "1:51.2-1.1", "1:52.0-1", "52"),
                PackageUpdate("linux", "6.18.1-1", "6.18.2-1", None),
                PackageUpdate("weird", "1:unknown-1", "1:unknown-2", None),
            ),
        )

    def test_empty_output(self) -> None:
        self.assertEqual(parse_pacman_updates(""), ())


if __name__ == "__main__":
    unittest.main()
