"""LLVM の出力を追跡対象の Rust ソースに対応付ける。"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from native_coverage_result_context import (
    REPORT_DIRECTORY, CoverageResultError, _object, _array, _sha256, _read_repo_file,
)


def _validate_source_segments(segments: object, source: bytes, relative: Path) -> None:
    ends_with_newline = source.endswith(b"\n")
    last_line = source.count(b"\n") + int(bool(source) and not ends_with_newline)
    for item in _array(segments, "root coverage source segments"):
        segment = _array(item, "root coverage segment")
        if len(segment) != 6:
            raise CoverageResultError("invalid root coverage segment shape")
        line, column, count, has_count, is_entry, is_gap = segment
        if (type(line) is not int or line < 1 or type(column) is not int or column < 1
                or type(count) is not int or count < 0
                or any(type(flag) is not bool for flag in (has_count, is_entry, is_gap))):
            raise CoverageResultError("invalid root coverage segment values")
        # LLVM can end a region at column 1 of the empty line after a trailing newline.
        eof_end = (ends_with_newline and line == last_line + 1 and column == 1 and count == 0
                   and not has_count and not is_entry and not is_gap)
        if line > last_line and not eof_end:
            raise CoverageResultError(f"root coverage mapping exceeds current source: {relative}")


def _validate_root_source_mappings(root: Path, report: object) -> None:
    export = _object(report, "root llvm-cov report")
    for item in _array(export.get("data"), "root report data"):
        data = _object(item, "root report mapping")
        files = _array(data.get("files"), "root coverage source files")
        if not files:
            raise CoverageResultError("root report has no source files")
        for value in files:
            file = _object(value, "root coverage source file")
            filename = file.get("filename")
            if not isinstance(filename, str) or not filename or "\0" in filename:
                raise CoverageResultError("invalid root coverage source filename")
            path = Path(os.path.normpath(root / filename))
            if path == root or not path.is_relative_to(root):
                raise CoverageResultError("root coverage source file is outside the checkout")
            relative = path.relative_to(root)
            _validate_source_segments(file.get("segments"), _read_repo_file(root, str(relative)), relative)


def _tracked_rust_source_paths(root: Path) -> frozenset[Path]:
    try:
        result = subprocess.run(
            ["git", "ls-files", "-z", "--", "*.rs"],
            cwd=root,
            capture_output=True,
            check=False,
        )
    except OSError:
        return frozenset()
    if result.returncode != 0:
        return frozenset()
    return frozenset(
        Path(name.decode("utf-8", "surrogateescape"))
        for name in result.stdout.split(b"\0")
        if name
    )


def _root_uncovered_source_summary(root: Path, report: object, *, include_regions: bool = False) -> str | None:
    tracked = _tracked_rust_source_paths(root)
    uncovered: dict[Path, tuple[int, int, tuple[int, ...]]] = {}
    export = _object(report, "root llvm-cov report")
    for item in _array(export.get("data"), "root report data"):
        data = _object(item, "root report mapping")
        for value in _array(data.get("files"), "root coverage source files"):
            file = _object(value, "root coverage source file")
            filename = file.get("filename")
            if not isinstance(filename, str) or not filename or "\0" in filename:
                continue
            path = Path(os.path.normpath(root / filename))
            if path.suffix != ".rs" or not path.is_relative_to(root):
                continue
            relative = path.relative_to(root)
            if relative not in tracked:
                continue
            summary = file.get("summary")
            if not isinstance(summary, dict):
                continue
            lines = summary.get("lines")
            if not isinstance(lines, dict):
                continue
            count = lines.get("count")
            covered = lines.get("covered")
            if type(count) is not int or type(covered) is not int or count <= covered or covered < 0:
                continue
            starts: tuple[int, ...] = ()
            if include_regions:
                segments = _array(file.get("segments"), "root coverage source segments")
                starts = tuple(sorted({
                    item[0]
                    for item in segments
                    if isinstance(item, list) and len(item) == 6 and type(item[0]) is int
                    and item[2] == 0 and item[3] is True and item[4] is True and item[5] is False
                }))
            uncovered[relative] = (count, covered, starts)
    if not uncovered:
        return None
    entries = []
    for path, (count, covered, starts) in sorted(uncovered.items()):
        entry = f"{path.as_posix()} {covered}/{count} ({count - covered} uncovered)"
        if starts:
            shown = ", ".join(str(line) for line in starts[:20])
            remaining = f", +{len(starts) - 20} more" if len(starts) > 20 else ""
            entry += f"; zero-count regions starting on lines {shown}{remaining}"
        entries.append(entry)
    return "uncovered tracked Rust sources: " + ", ".join(entries)


def authenticated_root_diagnostic(root: Path, rows: object) -> str | None:
    row = _object(_array(rows, "collection domains")[0], "root collection result")
    try:
        raw = _read_repo_file(root, f"{REPORT_DIRECTORY}/root.json")
    except (OSError, CoverageResultError):
        return None
    if row.get("reportName") != "root.json" or row.get("bytes") != len(raw) or row.get("sha256") != _sha256(raw):
        return None
    return _root_uncovered_source_summary(root, json.loads(raw), include_regions=True)
