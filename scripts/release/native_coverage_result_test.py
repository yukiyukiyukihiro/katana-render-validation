from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import cast
from unittest.mock import patch

import native_coverage_result as coverage_result
import native_coverage_result_domains as coverage_domains
import native_nextest_coverage_commands as nextest_coverage_commands
from native_coverage_result_fixture import (
    NativeCoverageFixture,
    _fixture_report_path,
    baseline_repository,
    initialize_fixture_repository,
    write_fixture_report,
)

__all__ = [
    "NativeCoverageResultTests",
    "_fixture_report_path",
    "baseline_repository",
    "initialize_fixture_repository",
    "write_fixture_report",
]


class NativeCoverageResultTests(NativeCoverageFixture):
    def test_real_reports_bind_three_domains_and_keep_privacy_allowlist(self) -> None:
        manifest = self.manifest()
        self.verify(manifest)
        self.assertEqual(manifest["testedSha"], self.tested_sha)
        self.assertEqual(manifest["workflowSha"], "b" * 40)
        domains = cast(list[dict[str, object]], manifest["domains"])
        self.assertEqual([row["domain"] for row in domains], list(coverage_result.DOMAINS))
        self.assertEqual([cast(dict[str, object], row["lines"])["unmeasured"] for row in domains], [0, 0, 0])
        serialized = json.dumps(manifest)
        self.assertNotIn(str(self.root), serialized)
        self.assertNotIn("files", serialized)
        self.assertEqual(manifest["authenticity"], "unsigned-local-result")


    def test_root_domain_uses_fixed_nextest_report_command_and_maps_threads(self) -> None:
        selected = self.root / "target" / "llvm-cov-target"
        with patch.object(coverage_domains, "_coverage_selection", return_value=lambda *args, **kwargs: ("report", selected)):
            command = coverage_result._domain_command(self.root, "root", "root.json", "3")
        self.assertEqual(command["justTarget"], "root-test-and-coverage")
        self.assertEqual(command["selectedTarget"], "target/llvm-cov-target")
        self.assertEqual(command["argv"], [
            "cargo", "llvm-cov", "report", "--workspace", "--profile", "krr-coverage", "--locked", "--json",
            "--show-missing-lines", "--ignore-filename-regex",
            nextest_coverage_commands.root_coverage_ignore_regex(Path("<REPO>")), "--output-path",
            "tmp/quality/standalone-performance-coverage/root.json",
        ])
        self.assertEqual(command["testScope"], {
            "initialArgv": [
                "cargo", "llvm-cov", "nextest", "--workspace", "--all-targets", "--all-features", "--locked",
                "--cargo-profile", "krr-coverage", "--no-report", "--no-fail-fast", "--retries", "0",
                "--user-config-file", "scripts/release/nextest-local-user.toml", "--test-threads=3",
            ],
            "retry": "authenticated-full-run-uuid",
            "artifacts": "complete-nextest-state-and-llvm-cov-target-trees",
        })


    def test_performance_domains_bind_the_fixed_coverage_profile(self) -> None:
        selected = self.root / "target" / "llvm-cov-performance-baseline"
        with patch.object(coverage_domains, "_coverage_selection", return_value=lambda *args, **kwargs: ("test", selected)):
            command = coverage_result._domain_command(
                self.root, "performance-baseline", "baseline.json", "default"
            )
        self.assertEqual(command["argv"], [
            "cargo", "llvm-cov", "--manifest-path", "scripts/html/performance-harness/Cargo.toml",
            "--workspace", "--all-targets", "--no-default-features", "--features", "baseline",
            "--locked", "--profile", "krr-coverage", "--ignore-filename-regex",
            coverage_result._coverage_test_only_ignore_regex(), "--json", "--output-path",
            "tmp/quality/standalone-performance-coverage/baseline.json",
        ])
        for mutation in ("missing", "wrong"):
            manifest = self.manifest()
            domains = cast(list[dict[str, object]], manifest["domains"])
            performance = next(domain for domain in domains if domain["domain"] == "performance-baseline")
            command = cast(dict[str, object], performance["command"])
            argv = list(cast(list[str], command["argv"]))
            if mutation == "missing":
                profile_index = argv.index("--profile")
                del argv[profile_index : profile_index + 2]
            else:
                argv[argv.index("krr-coverage")] = "wrong-profile"
            command["argv"] = argv
            with self.subTest(mutation=mutation), self.assertRaises(coverage_result.CoverageResultError):
                self.verify(manifest)


    def test_tested_workflow_identity_and_exact_domains_are_bound(self) -> None:
        for key in ("testedSha", "workflowSha"):
            manifest = self.manifest()
            manifest[key] = "c" * 40
            with self.subTest(key=key), self.assertRaisesRegex(coverage_result.CoverageResultError, "expected identity"):
                self.verify(manifest)
        malformed = self.manifest()
        domains = cast(list[dict[str, object]], malformed["domains"])
        domains[1] = dict(domains[0])
        with self.assertRaises(coverage_result.CoverageResultError):
            self.verify(malformed)
        manifest = self.manifest()
        with self.assertRaisesRegex(coverage_result.CoverageResultError, "full commit IDs"):
            coverage_result.verify_coverage_result_manifest(
                manifest, self.root, self.tested_sha, "short", self.profile, self.tools,
            )
        malformed = self.manifest()
        cast(dict[str, object], malformed["coveragePolicy"])["unmeasuredLines"] = False
        with self.assertRaisesRegex(coverage_result.CoverageResultError, "100/0 requirement"):
            self.verify_without_reports(malformed)
        malformed = self.manifest()
        domains = cast(list[dict[str, object]], malformed["domains"])
        command = cast(dict[str, object], domains[0]["command"])
        command["argv"] = ["cargo", "llvm-cov", "--fail-uncovered-lines", "1"]
        with self.assertRaises(coverage_result.CoverageResultError):
            self.verify(malformed)


    def test_allowlisted_profile_and_tool_drift_rejects_expected_context(self) -> None:
        for field in coverage_result.PROFILE_KEYS:
            manifest = self.manifest()
            drift_value = "c" * 64 if field == "environmentSha256" else f"drift-{field}"
            cast(dict[str, object], manifest["profile"])[field] = drift_value
            with self.subTest(category="profile", field=field), self.assertRaisesRegex(
                coverage_result.CoverageResultError, "independently expected",
            ):
                self.verify_without_reports(manifest)
        for field in coverage_result.TOOL_KEYS:
            manifest = self.manifest()
            cast(dict[str, object], manifest["tools"])[field] = f"drift {field}"
            with self.subTest(category="tools", field=field), self.assertRaisesRegex(
                coverage_result.CoverageResultError, "independently expected",
            ):
                self.verify_without_reports(manifest)


    def test_cache_manifest_validation_does_not_require_reports(self) -> None:
        manifest = self.manifest()
        for domain in coverage_result.DOMAINS:
            report_domain = domain.removeprefix("performance-") if domain != "root" else "root"
            self.report_path(report_domain).unlink()
        self.verify_without_reports(manifest)
        with self.assertRaisesRegex(coverage_result.CoverageResultError, "unavailable"):
            self.verify(manifest)


    def test_uncovered_or_unmeasured_lines_reject_each_domain(self) -> None:
        for domain in coverage_result.DOMAINS:
            with self.subTest(domain=domain):
                self.write_report(domain.removeprefix("performance-") if domain != "root" else "root",
                                  12, 11, 91.67)
                with self.assertRaisesRegex(coverage_result.CoverageResultError, "100/0"):
                    self.manifest()
                self.write_report(domain.removeprefix("performance-") if domain != "root" else "root",
                                  12, 12, 100.0)


if __name__ == "__main__":
    from native_coverage_result_policy_test import CoverageResultPolicyTests as CoverageResultPolicyTests

    unittest.main()
