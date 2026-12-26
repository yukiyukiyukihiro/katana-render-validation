from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import native_coverage_result as coverage_result
from native_coverage_result_fixture import NativeCoverageFixture, write_fixture_report


class CoverageResultPolicyTests(NativeCoverageFixture):
    def test_root_report_rejects_stale_source_segments_in_both_paths(self) -> None:
        positions: tuple[list[object], ...] = (
            [3, 1, 0, False, False, False],
            [2, 1, 0, True, True, False],
        )
        for position in positions:
            write_fixture_report(self.root, "root", segments=[[1, 1, 1, True, True, False], position])
            for collection in (True, False):
                with self.subTest(position=position, collection=collection), self.assertRaisesRegex(
                    coverage_result.CoverageResultError, "coverage mapping exceeds current source",
                ):
                    coverage_result._report_record(self.root, "root", "2", collection=collection)


    def test_source_change_during_production_is_rejected(self) -> None:
        original = coverage_result._report_record
        changed = False

        def mutate_source_after_read(root: Path, domain: str, threads: str) -> coverage_result.JsonObject:
            nonlocal changed
            record = original(root, domain, threads)
            if not changed:
                (root / "Cargo.toml").write_text("changed during report read\n", encoding="utf-8")
                changed = True
            return record

        with patch.object(coverage_result, "_report_record", side_effect=mutate_source_after_read):
            with self.assertRaisesRegex(coverage_result.CoverageResultError, "clean, pinned source tree"):
                self.manifest()


    def test_collected_line_totals_accept_partial_but_strict_totals_reject(self) -> None:
        self.write_report("root", 12, 11, 91.666666)
        report = json.loads(self.report_path("root").read_text())
        collected = coverage_result._collected_line_totals(report, "root")
        self.assertEqual(collected["count"], 12)
        self.assertEqual(collected["covered"], 11)
        self.assertEqual(collected["unmeasured"], 1)
        with self.assertRaisesRegex(coverage_result.CoverageResultError, "100/0"):
            coverage_result._line_totals(report, "root")


    def test_root_policy_failure_reports_only_tracked_rust_source_counts(self) -> None:
        tracked = self.root / "crates/katana-render-runtime/src/coverage_fixture.rs"
        tracked.parent.mkdir(parents=True)
        tracked.write_text("fn covered_fixture() {}\n", encoding="utf-8")
        self.git("add", str(tracked.relative_to(self.root)))
        report = {
            "type": "llvm.coverage.json.export",
            "version": "2.0.1",
            "data": [{
                "files": [
                    {"filename": str(tracked),
                     "summary": {"lines": {"count": 7, "covered": 5}}},
                    {"filename": "private/untracked.rs", "summary": {"lines": {"count": 9, "covered": 1}}},
                    {"filename": "/private/unapproved.rs", "summary": {"lines": {"count": 8, "covered": 1}}},
                ],
                "totals": {"lines": {"count": 7, "covered": 5, "percent": 71.428571}},
            }],
        }
        with self.assertRaisesRegex(
            coverage_result.CoveragePolicyError,
            r"root coverage does not satisfy 100/0; uncovered tracked Rust sources: "
            r"crates/katana-render-runtime/src/coverage_fixture\.rs 5/7 \(2 uncovered\)",
        ) as raised:
            coverage_result._line_totals(report, "root", self.root)
        message = str(raised.exception)
        self.assertNotIn(str(self.root), message)
        self.assertNotIn("private/untracked.rs", message)
        self.assertNotIn("/private/unapproved.rs", message)


    def test_collected_root_lines_accept_full_export_with_function_details(self) -> None:
        report = {
            "type": "llvm.coverage.json.export",
            "version": "2.0.1",
            "data": [{
                "files": [{"filename": "source.rs", "summary": {}}],
                "functions": [{
                    "name": "f",
                    "count": 1,
                    "filenames": ["source.rs"],
                    "regions": [[1, 1, 1, 2, 1, 0, 0, 0]],
                }],
                "totals": {"lines": {"count": 12, "covered": 12, "percent": 100.0}},
            }],
        }
        self.assertEqual(coverage_result._collected_line_totals(report, "root"), {
            "count": 12, "covered": 12, "unmeasured": 0, "percent": 100.0,
        })


    def test_authenticated_collection_rows_raise_typed_policy_error(self) -> None:
        partial = {"domain": "root", "lines": {
            "count": 10, "covered": 9, "unmeasured": 1, "percent": 90.0,
        }}
        with self.assertRaises(coverage_result.CoveragePolicyError):
            coverage_result.validate_collection_policy([partial], ("root",))
        full = {"domain": "root", "lines": {
            "count": 10, "covered": 10, "unmeasured": 0, "percent": 100.0,
        }}
        coverage_result.validate_collection_policy([full], ("root",))


    def test_zero_denominator_and_inconsistent_percent_reject(self) -> None:
        self.write_report("root", 0, 0, 0.0)
        with self.assertRaisesRegex(coverage_result.CoverageResultError, "100/0"):
            self.manifest()
        self.write_report("root", 12, 12, 99.0)
        with self.assertRaisesRegex(coverage_result.CoverageResultError, "disagrees"):
            self.manifest()


    def test_stale_output_hash_missing_domain_and_unknown_fields_reject(self) -> None:
        manifest = self.manifest()
        self.report_path("candidate").write_text("{}", encoding="utf-8")
        with self.assertRaises(coverage_result.CoverageResultError):
            self.verify(manifest)
        self.write_report("candidate", 12, 12, 100.0)
        with self.assertRaises(coverage_result.CoverageResultError):
            self.report_path("baseline").unlink()
            self.manifest()
        self.write_report("baseline", 12, 12, 100.0)
        malformed = self.manifest()
        malformed["privatePath"] = str(self.root)
        with self.assertRaisesRegex(coverage_result.CoverageResultError, "privacy allowlist"):
            self.verify(malformed)


    def test_profile_paths_and_unapproved_metadata_are_rejected(self) -> None:
        profile = dict(self.profile)
        profile["imageVersion"] = str(self.root)
        with self.assertRaisesRegex(coverage_result.CoverageResultError, "privacy allowlist"):
            coverage_result.create_coverage_result_manifest(self.root, self.tested_sha, "b" * 40, profile, self.tools)
        tools = dict(self.tools)
        tools["hostPath"] = "/private/toolchain"
        with self.assertRaisesRegex(coverage_result.CoverageResultError, "privacy allowlist"):
            coverage_result.create_coverage_result_manifest(self.root, self.tested_sha, "b" * 40, self.profile, tools)
        for digest in ("A" * 64, "a" * 63, "g" * 64):
            profile = dict(self.profile)
            profile["environmentSha256"] = digest
            with self.subTest(environment_sha256=digest), self.assertRaisesRegex(
                coverage_result.CoverageResultError, "lowercase SHA-256",
            ):
                coverage_result.create_coverage_result_manifest(
                    self.root, self.tested_sha, "b" * 40, profile, self.tools,
                )
