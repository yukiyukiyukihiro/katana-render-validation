from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import native_coverage_result as coverage_result
import native_coverage_result_fixture as fixture_helpers

CLI = Path(__file__).with_name("native_coverage_result_cli.py").resolve()


class CoverageCliFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.tested_sha, self.profile, self.tools = fixture_helpers.initialize_fixture_repository(self.root)
        self.output_dir = self.root / "tmp" / "quality" / "native-coverage-cli"
        self.output_dir.mkdir(parents=True)
        self.context_path = self.output_dir / "context.json"
        self.context = self.make_context()
        self.write_context()

    def make_context(self) -> dict[str, object]:
        return {
            "schema": coverage_result.COVERAGE_CONTEXT_SCHEMA,
            "testedSha": self.tested_sha,
            "workflowSha": "b" * 40,
            "profile": dict(self.profile),
            "tools": dict(self.tools),
        }

    def write_context(self) -> None:
        self.context_path.write_text(json.dumps(self.context), encoding="utf-8")

    def invoke(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(CLI), "--repo", str(self.root), *arguments],
            cwd=self.root, text=True, capture_output=True, check=False,
        )

    def cache_key(self) -> subprocess.CompletedProcess[str]:
        return self.invoke("cache-key", "--context", str(self.context_path))

    def create(self, output: Path) -> subprocess.CompletedProcess[str]:
        return self.invoke("create", "--context", str(self.context_path), "--output", str(output))
