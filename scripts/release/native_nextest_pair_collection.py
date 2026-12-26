"""所有元の計測を実行し、結果を比較するための入力を準備する。"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys

from native_coverage_dependency_llvm import FileBinding, _bound_file
from native_coverage_dependency_pair import Collection
from native_coverage_shared_dependency import verify_shared_lock
from native_coverage_shared_workspace import prepare_shared_workspace, verify_shared_workspace
from native_nextest_coverage_commands import REPORT_DIRECTORY
from native_nextest_dependency_inputs import _canonical_directory
from native_nextest_dependency_tools import _cargo_command, _run


def _receipt_binding(row: object, parent: Path, label: str) -> FileBinding:
    if not isinstance(row, dict) or set(row) != {"path", "digest", "stamp"}:
        raise ValueError(f"{label} has an invalid collection binding")
    path, digest, stamp = row["path"], row["digest"], row["stamp"]
    if not isinstance(path, str) or not isinstance(digest, str) or not isinstance(stamp, list):
        raise ValueError(f"{label} has invalid collection fields")
    if not Path(path).is_relative_to(parent):
        raise ValueError(f"{label} is outside the admitted collection directory")
    binding = _bound_file(f"{path}={digest}", label)
    if list(binding.stamp) != stamp:
        raise ValueError(f"{label} physical identity changed after collection")
    return binding


def _collect(output: Path, repo: Path, owner: str, environment: dict[str, str],
             *, source: Path | None = None, include_bridge: bool = False) -> Collection:
    if include_bridge and owner != "shared":
        raise ValueError("Bridge coverage is only valid for the shared collection")
    script = repo / "node_modules/katana-render-validation/scripts/release/native_nextest_dependency_collect.py"
    receipt = output / f"{owner}-collection.json"
    command = [sys.executable, "-B", str(script), "--repo", str(repo), "--owner", owner,
               "--receipt-file", str(receipt)]
    if source is not None:
        source_option = "--shared-svg-source" if owner == "shared" else "--html-source-root"
        command.extend((source_option, str(source)))
    if include_bridge:
        command.append("--include-bridge")
    _run(output, f"collect-{owner}", command, repo, environment)
    row = json.loads(receipt.read_bytes())
    target = repo / "target/llvm-cov-target"
    if (not isinstance(row, dict) or row.get("schema") != "krr-native-dependency-collection-v1"
            or row.get("target_directory") != str(target) or row.get("explicit_target") is not False
            or not isinstance(row.get("profiles"), list) or not isinstance(row.get("nextest_run_id"), str)):
        raise ValueError(f"{owner} collection receipt is invalid")
    reports = repo / REPORT_DIRECTORY / "root-nextest-attempts"
    events = _receipt_binding(row.get("cargo_events"), reports, "Cargo machine events")
    attempt = events.path.parent.parent
    if attempt.parent != reports:
        raise ValueError(f"{owner} collection must use a single admitted attempt")
    target_cfg = (_receipt_binding(row.get("rustc_target_cfg"), attempt, "Rust target cfg")
                  if owner == "shared" else None)
    if target_cfg is not None and target_cfg.path != attempt / "rustc-target-cfg/stdout.raw":
        raise ValueError("Rust target cfg does not come from the admitted compiler probe")
    return Collection(
        cargo_metadata=_receipt_binding(row.get("cargo_metadata"), attempt, "Cargo metadata"),
        cargo_events=events,
        nextest_archive=_receipt_binding(row.get("nextest_archive"), attempt, "Nextest archive"),
        nextest_run_id=row["nextest_run_id"],
        target_directory=target,
        profiles=tuple(_receipt_binding(profile, target, "LLVM profile") for profile in row["profiles"]),
        explicit_target=False,
        rustc_facts=_receipt_binding(row.get("rustc_facts"), attempt, "Rust compiler facts"),
        rustc_target_cfg=target_cfg,
    )


def _prepare_collection_workspace(
    workspace: Path, svg: Path, html: Path, host: str, output: Path, environment: dict[str, str],
    *, bridge: Path | None = None,
) -> tuple[Path, str]:
    prepared = prepare_shared_workspace(workspace, svg, html, bridge=bridge)
    svg_source = prepared[0]
    capacity_reference = Path("scripts/build/capacity-reference.json")
    policy = (html / capacity_reference).read_bytes()
    if not policy or policy != (svg / capacity_reference).read_bytes():
        raise ValueError("coverage owners have different capacity references")
    (workspace / capacity_reference).parent.mkdir(parents=True)
    with (workspace / capacity_reference).open("xb") as capacity:
        capacity.write(policy)

    # 元HTMLの固定lockを解決開始点にし、両所有repoのlockにない取得元・版・checksumを拒否する。
    lock = workspace / "Cargo.lock"
    with lock.open("xb") as dest:
        dest.write((html / "Cargo.lock").read_bytes())
    resolve = [*_cargo_command(), "metadata", "--offline", "--all-features", "--format-version", "1",
               "--filter-platform", host]
    _run(output, "resolve-shared-workspace", resolve, workspace, environment)
    lock_sha256 = verify_shared_lock(lock, svg / "Cargo.lock", html / "Cargo.lock",
                                     bridge / "Cargo.lock" if bridge is not None else None)
    _run(output, "admit-shared-workspace-lock", [*resolve, "--locked"], workspace, environment)

    validation = Path("node_modules/katana-render-validation")
    installed = _canonical_directory(html / validation, "installed validation package")
    (workspace / validation).parent.mkdir()
    shutil.copytree(installed, workspace / validation, symlinks=True)
    verify_shared_workspace(workspace, svg, html, bridge=bridge)
    return svg_source, lock_sha256
