from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from gnome_ext_guard import __version__

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build-zipapp.sh"


class ZipappBuildTests(unittest.TestCase):
    @unittest.skipIf(shutil.which("bash") is None, "bash is required to run the build script")
    def test_build_is_reproducible_executable_and_stdlib_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            temp = Path(temporary)
            first = temp / "gnome-ext-guard-a"
            second = temp / "gnome-ext-guard-b"
            for output in (first, second):
                result = subprocess.run(
                    ["bash", str(SCRIPT), str(output)],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Verified --version and --help", result.stdout)
            self.assertTrue(first.is_file())
            self.assertTrue(os.access(first, os.X_OK))
            self.assertEqual(first.read_bytes(), second.read_bytes(), "zipapp must be reproducible")
            self.assertTrue(first.read_bytes().startswith(b"#!/usr/bin/env python3\n"))

            with zipfile.ZipFile(first) as archive:
                names = archive.namelist()
                self.assertIn("__main__.py", names)
                self.assertIn("gnome_ext_guard/cli.py", names)
                self.assertTrue(
                    all(
                        name == "__main__.py" or name.startswith("gnome_ext_guard/")
                        for name in names
                    )
                )
                self.assertFalse(
                    any(part in name for name in names for part in ("contrib/", "tests/", "docs/"))
                )
                self.assertFalse(
                    any(name.endswith((".hook", "PKGBUILD", ".pyc")) for name in names)
                )
                self.assertTrue(
                    all(info.date_time == (1980, 1, 1, 0, 0, 0) for info in archive.infolist())
                )

            version = subprocess.run(
                [str(first), "--version"], capture_output=True, text=True, check=False, timeout=10
            )
            self.assertEqual(version.returncode, 0, version.stderr)
            self.assertEqual(version.stdout.strip(), f"gnome-ext-guard {__version__}")
            help_result = subprocess.run(
                [str(first), "--help"], capture_output=True, text=True, check=False, timeout=10
            )
            self.assertEqual(help_result.returncode, 0, help_result.stderr)
            self.assertIn("COMMAND", help_result.stdout)
            self.assertIn("snapshots", help_result.stdout)


if __name__ == "__main__":
    unittest.main()
