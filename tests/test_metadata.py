from __future__ import annotations

import re
import unittest
from pathlib import Path

from gnome_ext_guard import __version__

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/0xdain/gnome-ext-guard"


class ReleaseMetadataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")

    def test_version_is_consistent_across_release_artifacts(self) -> None:
        self.assertEqual(__version__, "1.0.0")
        self.assertIn('version = "1.0.0"', self.pyproject)
        pkgbuild = (ROOT / "contrib" / "PKGBUILD").read_text(encoding="utf-8")
        self.assertIn("pkgver=1.0.0", pkgbuild)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(REPOSITORY, readme)

    def test_license_credits_author(self) -> None:
        license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(license_text.startswith("MIT License\n"))
        self.assertIn("Copyright (c) 2026 Abdallah Ibrahim (0xdain)", license_text)
        self.assertIn('license = "MIT"', self.pyproject)
        self.assertIn('license-files = ["LICENSE"]', self.pyproject)

    def test_pyproject_public_metadata_and_zero_runtime_dependencies(self) -> None:
        self.assertIn('requires-python = ">=3.10"', self.pyproject)
        self.assertIn("dependencies = []", self.pyproject)
        self.assertIn(f'Homepage = "{REPOSITORY}"', self.pyproject)
        self.assertIn(f'Repository = "{REPOSITORY}"', self.pyproject)
        self.assertIn(f'Issues = "{REPOSITORY}/issues"', self.pyproject)
        self.assertIn('{ name = "Abdallah Ibrahim (0xdain)" }', self.pyproject)
        self.assertIn('gnome-ext-guard = "gnome_ext_guard.cli:entrypoint"', self.pyproject)
        self.assertNotIn("License :: OSI Approved", self.pyproject)

    def test_readme_is_user_friendly_and_links_advanced_docs(self) -> None:
        readme_path = ROOT / "README.md"
        readme = readme_path.read_text(encoding="utf-8")
        self.assertGreaterEqual(len(readme.splitlines()), 80)
        self.assertLessEqual(len(readme.splitlines()), 100)
        self.assertIn("actions/workflows/ci.yml/badge.svg", readme)
        self.assertIn("License: MIT", readme)
        self.assertIn("img.shields.io/github/v/release/0xdain/gnome-ext-guard", readme)
        self.assertIn("![gnome-ext-guard check --target 52](docs/demo.png)", readme)
        self.assertIn("pipx install git+https://github.com/0xdain/gnome-ext-guard.git", readme)
        self.assertIn("uv tool install git+https://github.com/0xdain/gnome-ext-guard.git", readme)
        self.assertIn("## 3-Command workflow", readme)
        self.assertIn("gnome-ext-guard snapshots", readme)
        self.assertIn("gnome-ext-guard restore", readme)
        self.assertIn("## Uninstall", readme)
        self.assertIn("docs/advanced.md", readme)

        advanced = (ROOT / "docs" / "advanced.md").read_text(encoding="utf-8")
        for topic in (
            "Safety model",
            "State and backup format",
            "Exit codes",
            "JSON output schema",
            "Optional pacman hook (example only)",
            "Residual risk",
        ):
            with self.subTest(topic=topic):
                self.assertIn(topic, advanced)

    def test_demo_screenshot_exists_and_is_embedded(self) -> None:
        demo = ROOT / "docs" / "demo.png"
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertTrue(demo.is_file())
        self.assertGreater(demo.stat().st_size, 10_000)
        self.assertEqual(demo.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.assertIn("![gnome-ext-guard check --target 52](docs/demo.png)", readme)
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertNotIn("docs/", ignore)
        self.assertNotIn("*.png", ignore)

    def test_release_workflow_builds_and_publishes_all_artifacts(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        for expected in (
            '      - "v*"',
            "contents: write",
            "python -m unittest discover",
            "python -m build",
            "scripts/build-zipapp.sh",
            "SHA256SUMS",
            "gh release create",
            "gnome-ext-guard",
            "gnome_ext_guard-*.whl",
            "gnome_ext_guard-*.tar.gz",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, workflow)

    def test_gitignore_excludes_build_outputs_backups_and_secrets(self) -> None:
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        for pattern in (
            ".venv/",
            "dist/",
            "build/",
            "*.egg-info/",
            "__pycache__/",
            ".ruff_cache/",
            "*.bak",
            ".env",
            ".env.*",
            "*.pem",
            "*.key",
            "*.token",
            "*.tokens",
            ".netrc",
            ".pypirc",
            "secrets/",
        ):
            with self.subTest(pattern=pattern):
                self.assertIn(pattern, ignore)

    def test_no_personal_absolute_paths_in_public_files(self) -> None:
        public_files = [
            ROOT / "README.md",
            ROOT / "pyproject.toml",
            ROOT / "MANIFEST.in",
            ROOT / "docs" / "advanced.md",
            ROOT / "docs" / "check-output.schema.json",
            ROOT / "contrib" / "PKGBUILD",
            ROOT / "contrib" / "gnome-ext-guard.hook",
            ROOT / "contrib" / "gnome-ext-guard-pacman",
            ROOT / "scripts" / "build-zipapp.sh",
            ROOT / ".github" / "workflows" / "ci.yml",
            ROOT / ".github" / "workflows" / "release.yml",
            *sorted((ROOT / "src").rglob("*.py")),
        ]
        forbidden = re.compile(r"/home/|/Users/|0xdain@|BEGIN [A-Z ]*PRIVATE KEY")
        for path in public_files:
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=path.relative_to(ROOT)):
                self.assertIsNone(forbidden.search(text))


if __name__ == "__main__":
    unittest.main()
