"""計測環境とソースの入力値を検査する。"""

from __future__ import annotations

import hashlib
import re
import stat
import subprocess
from pathlib import Path
from typing import cast

from native_nextest_coverage_commands import ROOT_TEST_ONLY_SHA256


SCHEMA = "krr-native-test-coverage-result-v1"
AUTHENTICITY = "unsigned-local-result"
COVERAGE_CONTEXT_SCHEMA = "krr-native-test-coverage-context-v1"
COVERAGE_CACHE_KEY_SCHEMA = "krr-native-test-coverage-cache-key-v1"
DOMAINS = ("root", "performance-baseline", "performance-candidate")
SOURCE_INPUTS = (
    "Cargo.toml",
    "Cargo.lock",
    "scripts/html/performance-harness/Cargo.toml",
    "scripts/html/performance-harness/Cargo.lock",
    "Justfile",
    "moon.yml",
    ".github/workflows/test-and-build.yml",
    "scripts/build/cargo_capacity_guard.py",
    "scripts/release/nextest-local-user.toml",
    "scripts/release/native_nextest_coverage_commands.py",
    *ROOT_TEST_ONLY_SHA256,
)
REPORT_DIRECTORY = "tmp/quality/standalone-performance-coverage"
COMMIT_RE = re.compile(r"[0-9a-f]{40}\Z")
LLVM_VERSION_RE = re.compile(r"[0-9]+(?:\.[0-9]+){1,2}(?:[-+][A-Za-z0-9._-]+)?\Z")
SAFE_PROFILE_VALUE_RE = re.compile(r"[A-Za-z0-9_.+-]{1,80}\Z")
SAFE_TOOL_VALUE_RE = re.compile(r"[A-Za-z0-9 .()+_-]{1,120}\Z")
ENVIRONMENT_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
PROFILE_KEYS = ("runnerOs", "runnerArch", "imageOS", "imageVersion", "environmentSha256", "testThreads")
TOOL_KEYS = ("rustc", "cargo", "cargoLlvmCov", "cargoNextest", "llvm", "java", "bun", "node", "python")

JsonObject = dict[str, object]


class CoverageResultError(ValueError):
    """Raised when a coverage report or its result manifest is invalid."""


class CoveragePolicyError(CoverageResultError):
    """Raised when authenticated coverage is below the fixed acceptance policy."""


def _object(value: object, label: str) -> JsonObject:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise CoverageResultError(f"{label} must be an object with string keys")
    return cast(JsonObject, value)


def _array(value: object, label: str) -> list[object]:
    if not isinstance(value, list):
        raise CoverageResultError(f"{label} must be an array")
    return value


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_repo_file(root: Path, relative: str) -> bytes:
    path = root / relative
    cursor = root
    for part in Path(relative).parts:
        cursor /= part
        try:
            mode = cursor.lstat().st_mode
        except OSError as error:
            raise CoverageResultError(f"required input is unavailable: {relative}") from error
        if stat.S_ISLNK(mode):
            raise CoverageResultError(f"input path contains a symlink: {relative}")
    if not stat.S_ISREG(path.lstat().st_mode):
        raise CoverageResultError(f"required input is not a regular file: {relative}")
    try:
        return path.read_bytes()
    except OSError as error:
        raise CoverageResultError(f"required input cannot be read: {relative}") from error


def _verify_tested_source(root: Path, tested_sha: str) -> None:
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, text=True, capture_output=True,
                              check=False)
        status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=root,
                                text=True, capture_output=True, check=False)
        tracked = subprocess.run(["git", "ls-files", "--error-unmatch", *SOURCE_INPUTS], cwd=root,
                                 text=True, capture_output=True, check=False)
    except OSError as error:
        raise CoverageResultError("tested source Git identity is unavailable") from error
    if (head.returncode != 0 or head.stdout.strip() != tested_sha or status.returncode != 0
            or status.stdout.strip() or tracked.returncode != 0):
        raise CoverageResultError("tested SHA does not identify the clean, pinned source tree")


def _safe_values(value: object, keys: tuple[str, ...], pattern: re.Pattern[str], label: str) -> dict[str, str]:
    fields = _object(value, label)
    if set(fields) != set(keys):
        raise CoverageResultError(f"{label} fields differ from the privacy allowlist")
    result: dict[str, str] = {}
    for key in keys:
        item = fields[key]
        if not isinstance(item, str) or pattern.fullmatch(item) is None:
            raise CoverageResultError(f"{label} contains a value outside the privacy allowlist")
        result[key] = item
    return result


def _safe_profile_values(value: object, label: str) -> dict[str, str]:
    profile = _safe_values(value, PROFILE_KEYS, SAFE_PROFILE_VALUE_RE, label)
    if ENVIRONMENT_SHA256_RE.fullmatch(profile["environmentSha256"]) is None:
        raise CoverageResultError(f"{label} environment digest must be lowercase SHA-256")
    return profile


def _validate_coverage_policy(value: object) -> None:
    policy = _object(value, "coverage policy")
    if (set(policy) != {"linePercent", "unmeasuredLines"}
            or type(policy["linePercent"]) is not int or policy["linePercent"] != 100
            or type(policy["unmeasuredLines"]) is not int or policy["unmeasuredLines"] != 0):
        raise CoverageResultError("coverage policy differs from the fixed 100/0 requirement")


def parse_coverage_context(value: object) -> JsonObject:
    context = _object(value, "coverage context")
    if set(context) != {"schema", "testedSha", "workflowSha", "profile", "tools"}:
        raise CoverageResultError("coverage context fields differ from the fixed schema")
    tested_sha = context.get("testedSha")
    workflow_sha = context.get("workflowSha")
    if (context.get("schema") != COVERAGE_CONTEXT_SCHEMA
            or not isinstance(tested_sha, str) or COMMIT_RE.fullmatch(tested_sha) is None
            or not isinstance(workflow_sha, str) or COMMIT_RE.fullmatch(workflow_sha) is None):
        raise CoverageResultError("coverage context schema or commit identity is invalid")
    profile = _safe_profile_values(context.get("profile"), "profile")
    threads = profile["testThreads"]
    if threads != "default" and (not threads.isdecimal() or int(threads) < 1):
        raise CoverageResultError("test thread count must be positive or default")
    tools = _safe_values(context.get("tools"), TOOL_KEYS, SAFE_TOOL_VALUE_RE, "tools")
    return {"schema": COVERAGE_CONTEXT_SCHEMA, "testedSha": tested_sha, "workflowSha": workflow_sha,
            "profile": profile, "tools": tools}


def _source_pins(root: Path) -> list[JsonObject]:
    return [{"path": name, "sha256": _sha256(_read_repo_file(root, name))} for name in SOURCE_INPUTS]
