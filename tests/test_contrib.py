from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRIB = ROOT / "contrib"


class ContribHookTests(unittest.TestCase):
    def test_example_hook_targets_gnome_shell_before_transaction(self) -> None:
        hook = (CONTRIB / "gnome-ext-guard.hook").read_text(encoding="utf-8")
        self.assertIn("Operation = Upgrade", hook)
        self.assertIn("Type = Package", hook)
        self.assertIn("Target = gnome-shell", hook)
        self.assertIn("When = PreTransaction", hook)
        self.assertIn("Exec = /usr/local/libexec/gnome-ext-guard-pacman", hook)
        self.assertIn("AbortOnFail = No", hook)
        self.assertIn("EXAMPLE ONLY", hook)
        self.assertIn("root:root", hook)
        self.assertIn("root-owned", hook)

    def test_wrapper_has_hardened_privilege_drop_and_fail_open_controls(self) -> None:
        wrapper = CONTRIB / "gnome-ext-guard-pacman"
        self.assertTrue(os.access(wrapper, os.X_OK), "wrapper must be executable")
        text = wrapper.read_text(encoding="utf-8")
        # Configuration must not be overridable from the caller's environment.
        self.assertIn('GUARD_USER="your-username"', text)
        self.assertIn('GUARD_TARGET="52"', text)
        self.assertIn('GUARD_BIN="/usr/bin/gnome-ext-guard"', text)
        self.assertNotIn("${GUARD_USER:-", text)
        self.assertNotIn("${GUARD_TARGET:-", text)
        self.assertNotIn("${GUARD_BIN:-", text)
        # Fixed root-side path and clean child environment.
        self.assertIn("PATH=/usr/bin:/bin", text)
        self.assertIn('PATH="/usr/bin:/bin"', text)
        self.assertIn("env", text)
        self.assertIn("-i", text)
        self.assertNotIn("/usr/local/bin", text.split("export PATH LC_ALL", 1)[0])
        # Explicit checks for binary ownership/permissions and user resolution.
        self.assertIn("readlink -f --", text)
        self.assertIn("stat -c '%u'", text)
        self.assertIn("-perm /022", text)
        self.assertIn("refusing non-root-owned binary", text)
        self.assertIn("refusing group/world-writable binary", text)
        self.assertIn("getent passwd", text)
        self.assertIn("runuser", text)
        self.assertIn("guard --target", text)
        self.assertIn("--kill-after=5s 20s", text)
        self.assertIn("trap 'exit 0' 0 1 2 15", text)
        self.assertTrue(text.rstrip().endswith("exit 0"), "final statement must force fail-open")

    def test_wrapper_syntax_and_default_fail_open_exit(self) -> None:
        wrapper = CONTRIB / "gnome-ext-guard-pacman"
        for shell in ("sh", "bash"):
            executable = shutil.which(shell)
            if executable is None:
                continue
            with self.subTest(shell=shell):
                completed = subprocess.run(
                    [executable, "-n", str(wrapper)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
        # Default configuration exits 0 without doing anything, whether root or not.
        result = subprocess.run(
            [str(wrapper)], capture_output=True, text=True, check=False, timeout=10
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipIf(os.geteuid() == 0, "needs a non-root test runner")
    def test_wrapper_refuses_non_root_owned_or_missing_binary(self) -> None:
        # Simulate the root-only path just enough to exercise the preflight checks;
        # no runuser/guard invocation is reachable when GUARD_BIN is rejected.
        base = (CONTRIB / "gnome-ext-guard-pacman").read_text(encoding="utf-8")
        base = base.replace('[ "$(id -u)" -eq 0 ] || exit 0', ":", 1)
        base = base.replace('GUARD_USER="your-username"', 'GUARD_USER="testuser"', 1)
        with tempfile.TemporaryDirectory() as temporary:
            temp = Path(temporary)
            fake_binary = temp / "gnome-ext-guard"
            fake_binary.write_text("#!/bin/sh\nexit 99\n", encoding="utf-8")
            fake_binary.chmod(0o755)
            script = temp / "wrapper-under-test"
            script.write_text(
                base.replace(
                    'GUARD_BIN="/usr/bin/gnome-ext-guard"', f'GUARD_BIN="{fake_binary}"', 1
                ),
                encoding="utf-8",
            )
            result = subprocess.run(
                ["bash", str(script)], capture_output=True, text=True, check=False, timeout=10
            )
            self.assertEqual(result.returncode, 0)
            self.assertIn("refusing non-root-owned binary", result.stderr)
            self.assertEqual(result.stdout, "")

            missing = temp / "wrapper-missing-binary"
            missing.write_text(
                base.replace(
                    'GUARD_BIN="/usr/bin/gnome-ext-guard"',
                    f'GUARD_BIN="{temp / "does-not-exist"}"',
                    1,
                ),
                encoding="utf-8",
            )
            result = subprocess.run(
                ["bash", str(missing)], capture_output=True, text=True, check=False, timeout=10
            )
            self.assertEqual(result.returncode, 0)
            self.assertIn("not an executable regular file", result.stderr)

    def test_hook_is_not_installed_by_the_python_package(self) -> None:
        package_files = [
            path
            for path in (ROOT / "src" / "gnome_ext_guard").rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        ]
        self.assertTrue(package_files)
        self.assertFalse(any(path.suffix == ".hook" for path in package_files))
        self.assertFalse(any(path.name == "PKGBUILD" for path in package_files))
        for path in package_files:
            if path.suffix == ".py":
                source = path.read_text(encoding="utf-8")
                self.assertNotIn("/etc/pacman.d/hooks", source)
                self.assertNotIn("gnome-ext-guard.hook", source)


class PkgbuildTemplateTests(unittest.TestCase):
    def test_arch_template_uses_modern_python_packaging_and_check(self) -> None:
        pkgbuild = (CONTRIB / "PKGBUILD").read_text(encoding="utf-8")
        for expected in (
            "pkgname=gnome-ext-guard",
            "pkgver=1.0.0",
            'url="https://github.com/0xdain/gnome-ext-guard"',
            "license=('MIT')",
            "depends=('python')",
            "'python-build'",
            "'python-installer'",
            "'python-wheel'",
            "'python-setuptools'",
            "sha256sums=('SKIP')",
            "TODO",
            "python -m build --wheel --no-isolation",
            'python -m installer --destdir="$pkgdir" dist/*.whl',
            "python -m unittest discover -s tests -v",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, pkgbuild)
        # Packaging examples must never install the opt-in hook automatically.
        package_function = pkgbuild.split("package() {", 1)[1]
        self.assertNotIn("gnome-ext-guard.hook", package_function)
        self.assertNotIn("pacman.d/hooks", package_function)


if __name__ == "__main__":
    unittest.main()
