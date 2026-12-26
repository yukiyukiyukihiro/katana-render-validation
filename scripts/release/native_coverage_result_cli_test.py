from __future__ import annotations

import json
import unittest
from typing import cast

import native_coverage_result as coverage_result
import native_coverage_result_fixture as fixture_helpers
from native_coverage_result_cli_fixture import CoverageCliFixture


class NativeCoverageResultCliTests(CoverageCliFixture):
    def test_cache_key_is_deterministic_and_does_not_need_reports(self) -> None:
        for domain in coverage_result.DOMAINS:
            report_domain = domain.removeprefix("performance-") if domain != "root" else "root"
            fixture_helpers._fixture_report_path(self.root, report_domain).unlink()
        first = self.cache_key()
        second = self.cache_key()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        key_result = json.loads(first.stdout)
        self.assertEqual(key_result, json.loads(second.stdout))
        self.assertEqual(set(key_result), {"schema", "key"})
        self.assertEqual(key_result["schema"], coverage_result.COVERAGE_CACHE_KEY_SCHEMA)
        self.assertRegex(cast(str, key_result["key"]), r"^[0-9a-f]{64}$")
        self.context["tools"] = {**self.tools, "python": "python drift"}
        self.write_context()
        changed = self.cache_key()
        self.assertEqual(changed.returncode, 0, changed.stderr)
        self.assertNotEqual(key_result["key"], json.loads(changed.stdout)["key"])

    def test_create_requires_reports_and_never_overwrites(self) -> None:
        output = self.output_dir / "result.json"
        created = self.create(output)
        self.assertEqual(created.returncode, 0, created.stderr)
        self.assertEqual(json.loads(created.stdout), {"created": True, "schema": coverage_result.SCHEMA})
        original = output.read_bytes()
        duplicate = self.create(output)
        self.assertEqual(duplicate.returncode, 1)
        self.assertEqual(output.read_bytes(), original)
        candidate_report = fixture_helpers._fixture_report_path(self.root, "candidate")
        candidate_report.unlink()
        missing_output = self.output_dir / "missing-reports.json"
        rejected = self.create(missing_output)
        self.assertEqual(rejected.returncode, 1)
        self.assertFalse(missing_output.exists())

    def test_validate_without_reports_is_not_authentication_or_reuse(self) -> None:
        output = self.output_dir / "result.json"
        created = self.create(output)
        self.assertEqual(created.returncode, 0, created.stderr)
        for domain in coverage_result.DOMAINS:
            report_domain = domain.removeprefix("performance-") if domain != "root" else "root"
            fixture_helpers._fixture_report_path(self.root, report_domain).unlink()
        validated = self.invoke("validate", "--context", str(self.context_path), "--manifest", str(output))
        self.assertEqual(validated.returncode, 0, validated.stderr)
        result = json.loads(validated.stdout)
        self.assertEqual(result, {
            "authentication": "not-performed", "schema": coverage_result.SCHEMA, "valid": True,
        })
        self.assertNotIn("reuse", result)
        self.context["profile"] = {**self.profile, "imageVersion": "drifted-image"}
        self.write_context()
        rejected = self.invoke("validate", "--context", str(self.context_path), "--manifest", str(output))
        self.assertEqual(rejected.returncode, 1)

    def test_context_unknown_fields_and_unknown_cli_arguments_reject(self) -> None:
        self.context["unexpectedPath"] = "/private/input"
        self.write_context()
        invalid_context = self.cache_key()
        self.assertEqual(invalid_context.returncode, 1)
        self.context = self.make_context()
        self.write_context()
        unknown_arg = self.invoke("cache-key", "--context", str(self.context_path), "--extra")
        self.assertEqual(unknown_arg.returncode, 2)
        unknown_command = self.invoke("cache-all", "--context", str(self.context_path))
        self.assertEqual(unknown_command.returncode, 2)


if __name__ == "__main__":
    from native_coverage_result_cli_local_test import LocalCoverageCommandTests as LocalCoverageCommandTests

    unittest.main()
