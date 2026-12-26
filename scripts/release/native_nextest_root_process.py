"""Process and output handling for root Nextest coverage runs."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

from native_nextest_coverage_commands import REPORT_DIRECTORY
from native_nextest_root_diagnostics import (
    _print_compile_error_locations,
    _print_failed_nextest_results,
)


@contextmanager
def _root_lock(path: Path) -> Iterator[None]:
    hooks = str(Path(__file__).resolve().parents[1] / "hooks")
    sys.path.insert(0, hooks)
    try:
        from local_review_lock import review_lock
        from local_review_state import ReviewError
    finally:
        sys.path.remove(hooks)

    try:
        with review_lock(path):
            yield
    except ReviewError as error:
        raise ValueError(str(error)) from error


def _child_environment(repo: Path) -> dict[str, str]:
    environment = dict(os.environ)
    environment.pop("LLVM_PROFILE_FILE", None)
    environment.pop("LLVM_PROFILE_FILE_NAME", None)
    environment.update({
        "CARGO_TARGET_DIR": str(repo / "target"),
        "CARGO_LLVM_COV_TARGET_DIR": str(repo / "target/llvm-cov-target"),
        "NEXTEST_STATE_DIR": str(repo / "target/nextest-root-state"),
    })
    return environment


def _attempt_directory(repo: Path) -> Path:
    parent = repo / REPORT_DIRECTORY / "root-nextest-attempts"
    parent.mkdir(exist_ok=True)
    if parent.is_symlink() or parent.resolve() != parent or not parent.is_dir():
        raise ValueError("Nextest attempt parent must be a physical directory")
    directory = parent / str(uuid.uuid4())
    directory.mkdir()
    return directory


def _execute(directory: Path, name: str, argv: list[str], repo: Path,
             environment: dict[str, str]) -> int:
    logs = directory / name
    logs.mkdir()
    with (logs / "argv.json").open("x") as output:
        json.dump(argv, output)
        output.write("\n")
    started = time.monotonic()
    with (logs / "stdout.raw").open("xb") as stdout, (logs / "stderr.raw").open("xb") as stderr:
        child = subprocess.Popen(argv, cwd=repo, env=environment, stdout=stdout, stderr=stderr)
        with (logs / "pid.json").open("x") as output:
            json.dump({"pid": child.pid}, output)
        print(json.dumps({"rootCoverageStage": name, "pid": child.pid, "logs": str(logs)}), flush=True)
        code = child.wait()
    with (logs / "result.json").open("x") as output:
        json.dump({"exit": code, "seconds": time.monotonic() - started}, output)
    print(json.dumps({"rootCoverageStage": name, "exit": code, "logs": str(logs)}), flush=True)
    if name == "tests" and code != 0:
        _print_failed_nextest_results(logs)
    if name == "tests" and code == 101:
        try:
            _print_compile_error_locations(logs, repo)
        except (OSError, ValueError):
            print("root coverage compiler diagnostics unavailable", flush=True)
    return code
