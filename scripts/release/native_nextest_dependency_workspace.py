"""複数の描画モジュールを同じワークスペースで計測する。"""

from __future__ import annotations

import os
from pathlib import Path

import native_nextest_retry_artifacts as artifacts
import native_nextest_root_coverage as root_coverage
from native_coverage_dependency_llvm import _verify_stable
from native_coverage_dependency_pair import Collection
from native_coverage_nextest_recording import read_recording
from native_nextest_coverage_commands import (
    REPORT_DIRECTORY, nextest_user_config, paired_metadata_arguments, shared_nextest_arguments,
)
from native_nextest_dependency_inputs import (
    PROFILE_PREFIX, DependencyCollectionError, _canonical_directory, _remap_flags,
    _reject_shared_target_overrides, _binding, _shared_compiler_configs, _verify_shared_workspace_metadata,
)
from native_nextest_dependency_tools import (
    _new_run_id, _profiles, _cargo_command, _run, _record_toolchain, _record_target_cfg,
)


def collect_shared_coverage(
    repo: Path,
    svg_source: Path,
    *,
    threads: str | None = None,
    include_bridge: bool = False,
) -> Collection:
    """Collect one normal Nextest run from the admitted two-member workspace."""
    repo = _canonical_directory(repo, "shared coverage repository")
    svg_source = _canonical_directory(svg_source, "shared SVG source")
    _canonical_directory(repo / "html", "shared HTML member")
    if include_bridge:
        _canonical_directory(repo / "bridge", "shared Bridge member")
    package = root_coverage._installed_validation(repo)
    if package is None:
        raise DependencyCollectionError("shared coverage requires the installed validation package")
    root_coverage._initialize_owner_capacity(repo, package)
    root_coverage.local._ensure_report_directory(repo)
    with root_coverage._root_lock(repo / REPORT_DIRECTORY / "root-nextest-producer.lock"):
        target = repo / "target/llvm-cov-target"
        environment = _remap_flags(root_coverage._child_environment(repo), svg_source)
        cargo = _cargo_command()
        _reject_shared_target_overrides(environment, cargo)
        compiler_configs = _shared_compiler_configs(repo, environment)
        environment["NEXTEST_EXPERIMENTAL_RECORD"] = "1"
        state = repo / "target/nextest-root-state"
        before = artifacts.recorded_run_ids(repo) if state.is_dir() else set()
        attempt = root_coverage._attempt_directory(repo)
        host, toolchain = _record_toolchain(attempt, repo, cargo, environment)
        target_cfg = _record_target_cfg(attempt, repo, host, environment, "rustc-target-cfg")
        metadata_command = paired_metadata_arguments(cargo, host)
        metadata_path = _run(attempt, "metadata-before", metadata_command, repo, environment)
        _verify_shared_workspace_metadata(metadata_path, repo, svg_source, include_bridge=include_bridge)
        metadata = _binding(metadata_path, "Cargo metadata")

        environment["LLVM_PROFILE_FILE_NAME"] = f"{PROFILE_PREFIX}{attempt.name}-%4m.profraw"
        arguments = shared_nextest_arguments(
            repo, threads if threads is not None else os.environ.get("TEST_THREADS", "1")
        )
        tests_command = root_coverage._guarded(repo, "--coverage-collection-domain", cargo, arguments)
        events_path = _run(attempt, "tests", tests_command, repo, environment)
        run_id = _new_run_id(repo, before)
        archive = attempt / "nextest-recording.zip"
        export_command = [
            *cargo, "nextest", "store", "export", run_id,
            "--archive-file", str(archive), "--no-pager",
            "--manifest-path", str(repo / "Cargo.toml"),
            "--user-config-file", str(nextest_user_config(repo)),
        ]
        _run(attempt, "nextest-export", export_command, repo, environment)
        target = _canonical_directory(target, "coverage target")
        archive_binding = _binding(archive, "Nextest archive")
        read_recording(archive, archive_binding.digest, run_id, target)
        after = _run(attempt, "metadata-after", metadata_command, repo, environment)
        if _binding(after, "Cargo metadata after collection").digest != metadata.digest:
            raise DependencyCollectionError("Cargo metadata changed during shared coverage")
        events = _binding(events_path, "Cargo machine events")
        profiles = _profiles(target, attempt.name)
        target_cfg_after = _record_target_cfg(attempt, repo, host, environment, "rustc-target-cfg-after")
        if target_cfg_after.digest != target_cfg.digest:
            raise DependencyCollectionError("Rust target cfg changed during shared coverage")
        if _shared_compiler_configs(repo, environment) != compiler_configs:
            raise DependencyCollectionError("Cargo configuration changed during shared coverage")
        files = (metadata, events, archive_binding, toolchain, target_cfg, target_cfg_after,
                 *compiler_configs, *profiles)
        _verify_stable(files)
        return Collection(
            cargo_metadata=metadata,
            cargo_events=events,
            nextest_archive=archive_binding,
            nextest_run_id=run_id,
            target_directory=target,
            profiles=profiles,
            explicit_target=False,
            rustc_facts=toolchain,
            rustc_target_cfg=target_cfg,
        )
