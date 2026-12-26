"""計測対象ごとに実行するコマンドと対象範囲を照合する。"""

from __future__ import annotations

import importlib
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import cast

from native_nextest_coverage_commands import (
    nextest_arguments, nextest_user_config, report_arguments, root_coverage_ignore_regex,
)

from native_coverage_result_context import (
    COVERAGE_CACHE_KEY_SCHEMA, DOMAINS, REPORT_DIRECTORY, JsonObject, CoverageResultError, _object, _array,
    _sha256, _verify_tested_source, parse_coverage_context, _source_pins,
)


def _capacity_guard_module() -> ModuleType:
    build_path = str(Path(__file__).resolve().parents[1] / "build")
    imported = sys.modules.get("cargo_capacity_guard")
    if imported is not None:
        module_path = getattr(imported, "__file__", None)
        if module_path is None or Path(module_path).resolve() != Path(build_path, "cargo_capacity_guard.py"):
            raise CoverageResultError("existing coverage command parser has an unexpected origin")
    else:
        sys.path.insert(0, build_path)
        try:
            imported = importlib.import_module("cargo_capacity_guard")
        except ImportError as error:
            raise CoverageResultError("existing coverage command parser is unavailable") from error
        finally:
            sys.path.remove(build_path)
    return imported


def _coverage_test_only_ignore_regex() -> str:
    value = getattr(_capacity_guard_module(), "COVERAGE_TEST_ONLY_IGNORE_FILENAME_REGEX", None)
    if not isinstance(value, str):
        raise CoverageResultError("existing coverage source exclusion is unavailable")
    return value


def _coverage_selection() -> Callable[..., tuple[str, Path]]:
    imported = _capacity_guard_module()
    selector = getattr(imported, "coverage_selection", None)
    if not callable(selector):
        raise CoverageResultError("existing coverage command parser is unavailable")
    return cast(Callable[..., tuple[str, Path]], selector)


def _domain_command(root: Path, domain: str, report_name: str, threads: str) -> JsonObject:
    argv = ["cargo", "llvm-cov"]
    if domain == "root":
        argv = ["cargo", *report_arguments(root)]
        just_target = "root-test-and-coverage"
    else:
        feature = domain.removeprefix("performance-")
        argv.extend(["--manifest-path", "scripts/html/performance-harness/Cargo.toml", "--workspace",
                     "--all-targets", "--no-default-features", "--features", feature, "--locked",
                     "--profile", "krr-coverage", "--ignore-filename-regex",
                     _coverage_test_only_ignore_regex(), "--json"])
        just_target = "performance-harness-coverage"
        argv.extend(["--output-path", f"{REPORT_DIRECTORY}/{report_name}"])
        if threads != "default":
            argv.extend(["--", f"--test-threads={threads}"])
    selected = root / "target" / ("llvm-cov-target" if domain == "root" else f"llvm-cov-{domain}")
    environment = {"CARGO_TARGET_DIR": str(root / "target"), "CARGO_LLVM_COV_TARGET_DIR": str(selected),
                   "CARGO_HOME": str(root / "tmp/cargo-home")}
    try:
        # collection と strict の記録は同じcollector argvに束縛し、strict性は行数検証で判定する。
        action, actual_target = _coverage_selection()(root, root / "target", domain, argv, environment,
                                                      collection=True)
    except (OSError, RuntimeError) as error:
        raise CoverageResultError(f"{domain} command fails the existing coverage contract") from error
    if action != ("report" if domain == "root" else "test") or actual_target != selected:
        raise CoverageResultError(f"{domain} command does not select its fixed coverage target")
    manifest_argv = list(argv)
    if domain == "root":
        manifest_argv[manifest_argv.index("--output-path") + 1] = f"{REPORT_DIRECTORY}/{report_name}"
        manifest_argv[manifest_argv.index("--ignore-filename-regex") + 1] = root_coverage_ignore_regex(
            root, manifest_root=Path("<REPO>"),
        )
    record: JsonObject = {
        "guardDomain": domain, "justTarget": just_target, "argv": manifest_argv,
        "selectedTarget": str(selected.relative_to(root)),
    }
    if domain == "root":
        test_argv = ["cargo", *nextest_arguments(root, "" if threads == "default" else threads, None)]
        test_argv[test_argv.index("--user-config-file") + 1] = nextest_user_config(root).relative_to(root).as_posix()
        record["testScope"] = {
            "initialArgv": test_argv,
            "retry": "authenticated-full-run-uuid",
            "artifacts": "complete-nextest-state-and-llvm-cov-target-trees",
        }
    return record


def _validate_manifest_domains(root: Path, rows: object, threads: str) -> None:
    domains = _array(rows, "coverage result domains")
    if len(domains) != len(DOMAINS):
        raise CoverageResultError("coverage result must contain exactly three domains")
    for domain, raw_row in zip(DOMAINS, domains, strict=True):
        row = _object(raw_row, f"{domain} result")
        report_name = "root.json" if domain == "root" else f"{domain.removeprefix('performance-')}.json"
        if set(row) != {"domain", "reportName", "sha256", "bytes", "command", "lines"}:
            raise CoverageResultError(f"{domain} result fields differ from the privacy allowlist")
        if row.get("domain") != domain or row.get("reportName") != report_name:
            raise CoverageResultError(f"{domain} result does not use its fixed report identity")
        digest = row.get("sha256")
        size = row.get("bytes")
        if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            raise CoverageResultError(f"{domain} output digest is invalid")
        if type(size) is not int or size <= 0:
            raise CoverageResultError(f"{domain} output size is invalid")
        lines = _object(row.get("lines"), f"{domain} line totals")
        if set(lines) != {"count", "covered", "unmeasured", "percent"}:
            raise CoverageResultError(f"{domain} line totals differ from the privacy allowlist")
        count = lines["count"]
        covered = lines["covered"]
        unmeasured = lines["unmeasured"]
        percent = lines["percent"]
        if (type(count) is not int or count <= 0 or covered != count or type(covered) is not int
                or unmeasured != 0 or type(unmeasured) is not int or percent != 100.0):
            raise CoverageResultError(f"{domain} coverage does not satisfy 100/0")
        expected_command = _domain_command(root, domain, report_name, threads)
        if row.get("command") != expected_command:
            raise CoverageResultError(f"{domain} command differs from the fixed coverage contract")


def coverage_cache_key(root: Path, context_value: object) -> JsonObject:
    """Derive a deterministic key from exact context, commands, policy, and current source pins."""
    repo = root.resolve(strict=True)
    context = parse_coverage_context(context_value)
    tested_sha = cast(str, context["testedSha"])
    _verify_tested_source(repo, tested_sha)
    source_pins = _source_pins(repo)
    profile = cast(dict[str, str], context["profile"])
    commands = []
    for domain in DOMAINS:
        report_name = "root.json" if domain == "root" else f"{domain.removeprefix('performance-')}.json"
        commands.append({"domain": domain, **_domain_command(repo, domain, report_name, profile["testThreads"])})
    payload = {"schema": COVERAGE_CACHE_KEY_SCHEMA, "context": context,
               "coveragePolicy": {"linePercent": 100, "unmeasuredLines": 0},
               "sourceInputs": source_pins, "commands": commands}
    _verify_tested_source(repo, tested_sha)
    if source_pins != _source_pins(repo):
        raise CoverageResultError("pinned source inputs changed while deriving the cache key")
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return {"schema": COVERAGE_CACHE_KEY_SCHEMA, "key": _sha256(encoded)}
