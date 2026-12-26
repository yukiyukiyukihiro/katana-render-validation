"""Display-only diagnostics for root Nextest coverage runs."""

from __future__ import annotations

from collections.abc import Iterator
import json
import os
from pathlib import Path
import re

from native_coverage_result import _tracked_rust_source_paths

_ANSI_SEQUENCE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_FAILED_NEXT_TEST = re.compile(
    r"(?:FAIL|TIMEOUT|ABORT)\s+\[\s*[\d.]+s\]\s+\(\s*\d+/\d+\)\s+"
    r"[\w:./+-]+\s+[\w:./^+-]+"
)
_NEXT_TEST_SUMMARY = re.compile(
    r"Summary\s+\[\s*[\d.]+s\]\s+\d+ tests run: \d+ passed"
    r"(?: \(\d+ slow\))?, \d+ failed, \d+ skipped"
)
_RUSTC_ERROR = re.compile(r"error(?:\[(E\d{4})\])?: .+")
_RUSTC_LOCATION = re.compile(r"--> (.+\.rs):([1-9]\d*):[1-9]\d*")


def _print_failed_nextest_results(logs: Path) -> None:
    seen: set[str] = set()
    for name in ("stderr.raw", "stdout.raw"):
        with (logs / name).open(encoding="utf-8", errors="replace") as output:
            for line in output:
                result = _ANSI_SEQUENCE.sub("", line).strip()
                if result in seen:
                    continue
                if _FAILED_NEXT_TEST.fullmatch(result) or _NEXT_TEST_SUMMARY.fullmatch(result):
                    seen.add(result)
                    print(result, flush=True)


def _rustc_error_locations(
    lines: Iterator[str], repo: Path, tracked: frozenset[Path]
) -> Iterator[tuple[str, Path, int]]:
    code = ""
    for line in lines:
        value = _ANSI_SEQUENCE.sub("", line).strip()
        error = _RUSTC_ERROR.fullmatch(value)
        if error is not None:
            code = error.group(1) or "rustc"
            continue
        if not code:
            continue
        location = _RUSTC_LOCATION.fullmatch(value)
        if location is not None:
            source = Path(os.path.normpath(repo / location.group(1)))
            if source.is_relative_to(repo):
                relative = source.relative_to(repo)
                if relative in tracked:
                    yield code, relative, int(location.group(2))
        code = ""


def _print_compile_error_locations(logs: Path, repo: Path) -> None:
    tracked = _tracked_rust_source_paths(repo)
    found: set[tuple[str, Path, int]] = set()
    for name in ("stderr.raw", "stdout.raw"):
        with (logs / name).open(encoding="utf-8", errors="replace") as output:
            found.update(_rustc_error_locations(output, repo, tracked))
    for code, source, line in sorted(found):
        print(json.dumps({"rootCoverageCompileError": {
            "code": code, "path": source.as_posix(), "line": line,
        }}), flush=True)
