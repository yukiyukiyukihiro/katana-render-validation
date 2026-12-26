from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import uuid

import native_nextest_coverage_commands as commands
import native_nextest_root_coverage as root_coverage


class RootCoverageCommandTests(unittest.TestCase):
    def test_installed_runner_uses_its_own_pinned_nextest_config(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory).resolve()
            installed = repo / "node_modules/katana-render-validation/scripts/release"
            (repo / "Cargo.toml").write_text('[package]\nname = "katana-svg-engine"\n', encoding="utf8")
            with patch.object(commands, "__file__", str(installed / "native_nextest_coverage_commands.py")):
                argv = commands.nextest_arguments(repo, "2", None)
                self.assertEqual(commands.root_coverage_ignore_regex(repo), "^$")
            self.assertEqual(argv[argv.index("--user-config-file") + 1], str(installed / "nextest-local-user.toml"))

    def test_installed_js_owner_retains_only_its_own_private_v8_exclusion(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory).resolve()
            installed = repo / "node_modules/katana-render-validation/scripts/release"
            (repo / "Cargo.toml").write_text('[package]\nname = "katana-js-runtime"\n', encoding="utf8")
            with patch.object(commands, "__file__", str(installed / "native_nextest_coverage_commands.py")):
                pattern = re.compile(commands.root_coverage_ignore_regex(repo))
                portable = commands.root_coverage_ignore_regex(repo, manifest_root=Path("<REPO>"))
            self.assertRegex(str(repo / "vendor/private-v8/src/lib.rs"), pattern)
            self.assertRegex(str(repo / "src/../vendor/private-v8/src/lib.rs"), pattern)
            self.assertNotRegex(str(repo / "src/v8_script.rs"), pattern)
            self.assertNotRegex(str(repo / "vendor/private-v8/src/lib.txt"), pattern)
            self.assertIn("<REPO>", portable)
            self.assertNotIn(str(repo), portable)

    def test_installed_runner_requires_the_matching_owner(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory).resolve()
            installed = repo / "node_modules/katana-render-validation/scripts/release"
            installed.mkdir(parents=True)
            runner = installed / "native_nextest_root_coverage.py"
            runner.touch()
            (repo / "Cargo.toml").write_text('[package]\nname = "katana-svg-engine"\n', encoding="utf8")
            argv = [str(runner), "--repo", str(repo), "--owner"]
            with patch.object(root_coverage, "__file__", str(runner)), \
                    patch.object(root_coverage, "run_root", return_value=0) as run, \
                    patch.object(sys, "argv", [*argv, "svg"]):
                self.assertEqual(root_coverage.main(), 0)
                run.assert_called_once_with(repo)
            with patch.object(root_coverage, "__file__", str(runner)), \
                    patch.object(root_coverage, "run_root") as run, \
                    patch.object(sys, "argv", [*argv, "plantuml"]), \
                    self.assertRaises(SystemExit) as rejected:
                root_coverage.main()
            self.assertEqual(rejected.exception.code, 2)
            run.assert_not_called()

    def test_full_and_retry_keep_the_same_complete_scope(self) -> None:
        repo = Path("/krr")
        parent = str(uuid.uuid4())
        full = commands.nextest_arguments(repo, "2", None)
        retry = commands.nextest_arguments(repo, "2", parent)
        self.assertEqual(retry, [*full, "-R", parent])
        for required in (
            "--workspace", "--all-targets", "--all-features", "--locked",
            "--no-report", "--no-fail-fast",
        ):
            self.assertIn(required, full)
        self.assertEqual(full[full.index("--cargo-profile") + 1], "krr-coverage")
        self.assertEqual(full[full.index("--retries") + 1], "0")
        self.assertEqual(full[-1], "--test-threads=2")
        self.assertNotIn("--no-clean", full)
        self.assertFalse(any(
            argument.startswith("--test-threads=")
            for argument in commands.nextest_arguments(repo, "", None)
        ))

    def test_retry_never_resolves_a_mutable_latest_or_prefix(self) -> None:
        for parent in ("latest", "12345678", "../record", str(uuid.uuid4()).upper()):
            with self.subTest(parent=parent), self.assertRaises(ValueError):
                commands.nextest_arguments(Path("/krr"), "2", parent)
        for threads in ("0", "-1", "2.5", "two"):
            with self.subTest(threads=threads), self.assertRaises(ValueError):
                commands.nextest_arguments(Path("/krr"), threads, None)

    def test_report_is_bound_to_the_fixed_target_output(self) -> None:
        self.assertEqual(commands.clean_arguments(), [
            "llvm-cov", "clean", "--workspace", "--profraw-only",
        ])
        arguments = commands.report_arguments(Path("/krr"))
        self.assertEqual(arguments, [
            "llvm-cov", "report", "--workspace", "--profile", "krr-coverage", "--locked", "--json",
            "--show-missing-lines", "--ignore-filename-regex",
            commands.root_coverage_ignore_regex(Path("/krr")), "--output-path",
            "/krr/tmp/quality/standalone-performance-coverage/root.json",
        ])

    def test_contract_owner_includes_executable_integration_sources(self) -> None:
        repo = Path("/owned")
        with (patch.object(commands, "standalone_owner_coverage", return_value=True),
              patch.object(commands, "owner_package_name", return_value="katana-render-contract")):
            arguments = commands.report_arguments(repo)
        self.assertEqual(arguments, [
            "llvm-cov", "report", "--workspace", "--profile", "krr-coverage", "--locked", "--json",
            "--show-missing-lines", "--ignore-filename-regex", "^$",
            "--no-default-ignore-filename-regex", "--output-path",
            "/owned/tmp/quality/standalone-performance-coverage/root.json",
        ])

        with (patch.object(commands, "standalone_owner_coverage", return_value=True),
              patch.object(commands, "owner_package_name", return_value="katana-render-support")):
            self.assertNotIn("--no-default-ignore-filename-regex", commands.report_arguments(repo))
