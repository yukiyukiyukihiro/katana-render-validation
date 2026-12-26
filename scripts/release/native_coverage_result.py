#!/usr/bin/env python3
"""Create and validate a privacy-safe KRR coverage-result summary."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from native_coverage_result_context import (
    SCHEMA as SCHEMA,
    AUTHENTICITY,
    COVERAGE_CONTEXT_SCHEMA as COVERAGE_CONTEXT_SCHEMA,
    COVERAGE_CACHE_KEY_SCHEMA as COVERAGE_CACHE_KEY_SCHEMA,
    DOMAINS as DOMAINS,
    SOURCE_INPUTS as SOURCE_INPUTS,
    REPORT_DIRECTORY as REPORT_DIRECTORY,
    COMMIT_RE as COMMIT_RE,
    SAFE_TOOL_VALUE_RE,
    PROFILE_KEYS as PROFILE_KEYS,
    TOOL_KEYS as TOOL_KEYS,
    JsonObject as JsonObject,
    CoverageResultError as CoverageResultError,
    CoveragePolicyError as CoveragePolicyError,
    _object as _object,
    _array as _array,
    _sha256,
    _read_repo_file,
    _verify_tested_source as _verify_tested_source,
    _safe_values,
    _safe_profile_values,
    _validate_coverage_policy,
    parse_coverage_context as parse_coverage_context,
    _source_pins,
)
from native_coverage_result_mappings import (
    _validate_root_source_mappings,
    _tracked_rust_source_paths as _tracked_rust_source_paths,
    authenticated_root_diagnostic as authenticated_root_diagnostic,
)
from native_coverage_result_lines import (
    _summary_line_counts as _summary_line_counts,
    _collected_line_totals as _collected_line_totals,
    _line_totals as _line_totals,
    _require_complete_line_totals as _require_complete_line_totals,
    validate_collection_policy as validate_collection_policy,
)
from native_coverage_result_domains import (
    _coverage_test_only_ignore_regex as _coverage_test_only_ignore_regex,
    _domain_command as _domain_command,
    _validate_manifest_domains,
    coverage_cache_key as coverage_cache_key,
)


def _report_record(root: Path, domain: str, threads: str, *, collection: bool = False) -> JsonObject:
    name = "root.json" if domain == "root" else f"{domain.removeprefix('performance-')}.json"
    relative = f"{REPORT_DIRECTORY}/{name}"
    raw = _read_repo_file(root, relative)
    try:
        report = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CoverageResultError(f"{domain} report is not valid JSON") from error
    if domain == "root":
        _validate_root_source_mappings(root, report)
    return {
        "reportName": name,
        "sha256": _sha256(raw),
        "bytes": len(raw),
        "command": _domain_command(root, domain, name, threads),
        "lines": (_collected_line_totals(report, domain) if collection
                  else _line_totals(report, domain, root)),
    }


def _collection_report_record(root: Path, domain: str, threads: str) -> JsonObject:
    return _report_record(root, domain, threads, collection=True)


def create_coverage_result_manifest(
    root: Path,
    tested_sha: str,
    workflow_sha: str,
    profile: Mapping[str, str],
    tools: Mapping[str, str],
) -> JsonObject:
    """Summarize the three standard reports without copying report paths or contents."""
    repo = root.resolve(strict=True)
    if COMMIT_RE.fullmatch(tested_sha) is None or COMMIT_RE.fullmatch(workflow_sha) is None:
        raise CoverageResultError("tested and workflow SHA values must remain separate full commit IDs")
    _verify_tested_source(repo, tested_sha)
    if not isinstance(profile, Mapping) or not isinstance(tools, Mapping):
        raise CoverageResultError("profile and tools must be mappings")
    normalized_profile = _safe_profile_values(profile, "profile")
    threads = normalized_profile["testThreads"]
    if threads != "default" and (not threads.isdecimal() or int(threads) < 1):
        raise CoverageResultError("test thread count must be positive or default")
    source_pins = _source_pins(repo)
    manifest: JsonObject = {
        "schema": SCHEMA,
        "authenticity": AUTHENTICITY,
        "testedSha": tested_sha,
        "workflowSha": workflow_sha,
        "coveragePolicy": {"linePercent": 100, "unmeasuredLines": 0},
        "sourceInputs": source_pins,
        "profile": normalized_profile,
        "tools": _safe_values(tools, TOOL_KEYS, SAFE_TOOL_VALUE_RE, "tools"),
        "domains": [{"domain": domain, **_report_record(repo, domain, threads)} for domain in DOMAINS],
    }
    _verify_tested_source(repo, tested_sha)
    if source_pins != _source_pins(repo):
        raise CoverageResultError("pinned source inputs changed while reading coverage reports")
    return manifest


def verify_coverage_result_manifest(
    value: object,
    root: Path,
    expected_tested_sha: str,
    expected_workflow_sha: str,
    expected_profile: Mapping[str, str],
    expected_tools: Mapping[str, str],
) -> None:
    """Validate a sanitized result without requiring the raw coverage reports."""
    repo = root.resolve(strict=True)
    manifest = _object(value, "coverage result manifest")
    if set(manifest) != {"schema", "authenticity", "testedSha", "workflowSha", "coveragePolicy",
                         "sourceInputs", "profile", "tools", "domains"}:
        raise CoverageResultError("manifest fields differ from the privacy allowlist")
    tested_sha = manifest.get("testedSha")
    workflow_sha = manifest.get("workflowSha")
    if (COMMIT_RE.fullmatch(expected_tested_sha) is None
            or COMMIT_RE.fullmatch(expected_workflow_sha) is None):
        raise CoverageResultError("expected tested and workflow SHA values must be full commit IDs")
    if not isinstance(tested_sha, str) or not isinstance(workflow_sha, str):
        raise CoverageResultError("tested and workflow SHA values must remain separate full commit IDs")
    if tested_sha != expected_tested_sha or workflow_sha != expected_workflow_sha:
        raise CoverageResultError("manifest tested or workflow SHA differs from expected identity")
    if manifest.get("schema") != SCHEMA or manifest.get("authenticity") != AUTHENTICITY:
        raise CoverageResultError("coverage result schema or authenticity marker is invalid")
    _validate_coverage_policy(manifest.get("coveragePolicy"))
    expected_profile_values = _safe_profile_values(expected_profile, "expected profile")
    expected_tool_values = _safe_values(expected_tools, TOOL_KEYS, SAFE_TOOL_VALUE_RE, "expected tools")
    received_profile = _safe_profile_values(manifest.get("profile"), "profile")
    received_tools = _safe_values(manifest.get("tools"), TOOL_KEYS, SAFE_TOOL_VALUE_RE, "tools")
    if received_profile != expected_profile_values or received_tools != expected_tool_values:
        raise CoverageResultError("manifest profile or tools differ from independently expected values")
    threads = expected_profile_values["testThreads"]
    if threads != "default" and (not threads.isdecimal() or int(threads) < 1):
        raise CoverageResultError("test thread count must be positive or default")
    _verify_tested_source(repo, expected_tested_sha)
    if manifest.get("sourceInputs") != _source_pins(repo):
        raise CoverageResultError("manifest source inputs differ from current pinned source files")
    _validate_manifest_domains(repo, manifest.get("domains"), threads)
    _verify_tested_source(repo, expected_tested_sha)


def verify_local_coverage_result_manifest(
    value: object,
    root: Path,
    expected_tested_sha: str,
    expected_workflow_sha: str,
    expected_profile: Mapping[str, str],
    expected_tools: Mapping[str, str],
) -> None:
    """Additionally compare the manifest with the three local llvm-cov reports."""
    repo = root.resolve(strict=True)
    verify_coverage_result_manifest(
        value, repo, expected_tested_sha, expected_workflow_sha, expected_profile, expected_tools,
    )
    manifest = _object(value, "coverage result manifest")
    threads = expected_profile["testThreads"]
    expected_domains = [
        {"domain": domain, **_report_record(repo, domain, threads)} for domain in DOMAINS
    ]
    if manifest.get("domains") != expected_domains:
        raise CoverageResultError("coverage result manifest differs from current reports")
    _verify_tested_source(repo, expected_tested_sha)
