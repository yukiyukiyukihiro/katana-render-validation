"""収集した行数の整合性と受け入れ条件を別々に判定する。"""

from __future__ import annotations

import math
from pathlib import Path

from native_coverage_result_context import (
    LLVM_VERSION_RE, JsonObject, CoverageResultError, CoveragePolicyError, _object, _array,
)
from native_coverage_result_mappings import _root_uncovered_source_summary


def _summary_line_counts(summary: object, label: str) -> tuple[int, int]:
    lines = _object(_object(summary, f"{label} totals").get("lines"), f"{label} lines")
    if set(lines) != {"count", "covered", "percent"}:
        raise CoverageResultError(f"{label} line summary fields differ from llvm-cov schema")
    count = lines["count"]
    covered = lines["covered"]
    percent = lines["percent"]
    if (type(count) is not int or count < 0 or type(covered) is not int
            or covered < 0 or covered > count or isinstance(percent, bool)
            or not isinstance(percent, (int, float)) or not math.isfinite(percent)):
        raise CoverageResultError(f"{label} line summary contains invalid values")
    expected_percent = 100.0 if count == covered and count > 0 else 0.0 if count == 0 else covered * 100.0 / count
    if not math.isclose(float(percent), expected_percent, rel_tol=0.0, abs_tol=0.005):
        raise CoverageResultError(f"{label} line percentage disagrees with its counts")
    return count, covered


def _collected_line_totals(report: object, domain: str) -> JsonObject:
    root = _object(report, f"{domain} llvm-cov report")
    version = root.get("version")
    if (root.get("type") != "llvm.coverage.json.export"
            or not isinstance(version, str)
            or LLVM_VERSION_RE.fullmatch(version) is None):
        raise CoverageResultError(f"{domain} report does not use the llvm-cov export schema")
    data = _array(root.get("data"), f"{domain} report data")
    if not data:
        raise CoverageResultError(f"{domain} report has no coverage mappings")
    total_count = 0
    total_covered = 0
    for index, raw_item in enumerate(data):
        item = _object(raw_item, f"{domain} data[{index}]")
        count, covered = _summary_line_counts(item.get("totals"), domain)
        total_count += count
        total_covered += covered
    if total_count <= 0:
        raise CoverageResultError(f"{domain} coverage does not satisfy 100/0: no measured lines")
    unmeasured = total_count - total_covered
    percent = total_covered * 100.0 / total_count
    return {"count": total_count, "covered": total_covered, "unmeasured": unmeasured,
            "percent": percent}


def _line_totals(report: object, domain: str, root: Path | None = None) -> JsonObject:
    totals = _collected_line_totals(report, domain)
    try:
        _require_complete_line_totals(totals, domain)
    except CoveragePolicyError as error:
        summary = _root_uncovered_source_summary(root, report) if domain == "root" and root else None
        if summary is not None:
            raise CoveragePolicyError(f"{error}; {summary}") from error
        raise
    totals["percent"] = 100.0
    return totals


def _require_complete_line_totals(totals: JsonObject, domain: str) -> None:
    if totals["covered"] != totals["count"] or totals["unmeasured"] != 0:
        raise CoveragePolicyError(f"{domain} coverage does not satisfy 100/0")


def validate_collection_policy(value: object, domains: tuple[str, ...]) -> None:
    """Apply strict 100/0 policy to already authenticated collection rows."""
    rows = _array(value, "collection domains")
    if len(rows) != len(domains):
        raise CoverageResultError("collection domains differ from the fixed producer")
    for domain, raw_row in zip(domains, rows, strict=True):
        row = _object(raw_row, f"{domain} collection result")
        lines = _object(row.get("lines"), f"{domain} collection line totals")
        if set(lines) != {"count", "covered", "unmeasured", "percent"}:
            raise CoverageResultError(f"{domain} collection line totals are malformed")
        _require_complete_line_totals(lines, domain)
