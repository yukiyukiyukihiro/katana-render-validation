"""計測ごとのツール情報と Nextest の出力を収集する。"""

from __future__ import annotations

import os
from pathlib import Path
import shlex

import native_nextest_retry_artifacts as artifacts
import native_nextest_root_coverage as root_coverage
from native_coverage_dependency_llvm import FileBinding
from native_nextest_dependency_inputs import PROFILE_PREFIX, DependencyCollectionError, _binding


def _new_run_id(repo: Path, before: set[str]) -> str:
    try:
        added = artifacts.recorded_run_ids(repo) - before
    except (OSError, ValueError) as error:
        raise DependencyCollectionError("Nextest run records could not be enumerated") from error
    if len(added) != 1:
        raise DependencyCollectionError("paired Nextest collection must create exactly one run UUID")
    return next(iter(added))


def _profiles(target: Path, attempt: str) -> tuple[FileBinding, ...]:
    found = sorted(target.glob(f"{PROFILE_PREFIX}{attempt}-*.profraw"))
    if not found:
        raise DependencyCollectionError("paired collection produced no attempt-bound LLVM profiles")
    bindings = tuple(_binding(path, "LLVM profile") for path in found)
    if len({entry.path for entry in bindings}) != len(bindings):
        raise DependencyCollectionError("paired collection contains duplicate LLVM profiles")
    return bindings


def _cargo_command() -> list[str]:
    command = shlex.split(os.environ.get("CARGO", "cargo"))
    if not command:
        raise DependencyCollectionError("CARGO must name the existing Cargo command")
    return command


def _run(attempt: Path, stage: str, argv: list[str], repo: Path, environment: dict[str, str]) -> Path:
    if root_coverage._execute(attempt, stage, argv, repo, environment) != 0:
        raise DependencyCollectionError(f"paired coverage {stage} failed")
    return attempt / stage / "stdout.raw"


def _record_toolchain(attempt: Path, repo: Path, cargo: list[str],
                      environment: dict[str, str]) -> tuple[str, FileBinding]:
    wrapper = _run(attempt, "llvm-cov-version", [*cargo, "llvm-cov", "--version"], repo, environment)
    if wrapper.read_text().strip() != "cargo-llvm-cov 0.9.4":
        raise DependencyCollectionError("paired coverage requires cargo-llvm-cov 0.9.4")
    nextest = _run(attempt, "nextest-version", [*cargo, "nextest", "--version"], repo, environment)
    if nextest.read_text().split()[:2] != ["cargo-nextest", "0.9.148"]:
        raise DependencyCollectionError("paired coverage requires Nextest 0.9.148")
    rustc = _run(attempt, "rustc-version", ["rustc", "-vV"], repo, environment)
    hosts = [line.removeprefix("host: ") for line in rustc.read_text().splitlines() if line.startswith("host: ")]
    if len(hosts) != 1:
        raise DependencyCollectionError("paired coverage cannot determine the Rust host target")
    return hosts[0], _binding(rustc, "Rust compiler facts")


def _record_target_cfg(attempt: Path, repo: Path, host: str,
                       environment: dict[str, str], stage: str) -> FileBinding:
    flags = environment["CARGO_ENCODED_RUSTFLAGS"].split("\x1f")
    # llvm-cov 0.9.4 のwrapperはCargoのtarget照会に計測用のflagを加えない。
    output = _run(attempt, stage, ["rustc", "--print", "cfg", "--target", host, *flags], repo, environment)
    return _binding(output, "Rust target cfg")
