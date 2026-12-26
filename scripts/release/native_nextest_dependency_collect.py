#!/usr/bin/env python3
"""Collect one source-bound side of the SVG/HTML dependency coverage pair."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys

import native_nextest_retry_artifacts as artifacts
import native_nextest_root_coverage as root_coverage
from native_coverage_dependency_llvm import _verify_stable
from native_coverage_dependency_pair import Collection
from native_coverage_nextest_recording import read_recording
from native_nextest_coverage_commands import (
    OWNER_PACKAGES, REPORT_DIRECTORY, nextest_user_config, owner_package_name, paired_metadata_arguments,
    paired_nextest_arguments,
)
from native_nextest_dependency_inputs import (
    PROFILE_PREFIX, DependencyCollectionError as DependencyCollectionError,
    _canonical_directory as _canonical_directory, _remap_flags as _remap_flags,
    _reject_shared_target_overrides as _reject_shared_target_overrides, _binding as _binding,
    _shared_compiler_configs as _shared_compiler_configs, _verify_cargo_source as _verify_cargo_source,
    _verify_shared_workspace_metadata as _verify_shared_workspace_metadata,
)
from native_nextest_dependency_tools import (
    _new_run_id, _profiles, _cargo_command as _cargo_command, _run as _run, _record_toolchain,
)
from native_nextest_dependency_workspace import collect_shared_coverage as collect_shared_coverage


def collect_dependency_coverage(
    repo: Path,
    owner: str,
    *,
    html_source_root: Path | None = None,
    threads: str | None = None,
) -> Collection:
    """Run one authenticated SVG/HTML collection and return bound artifacts."""
    if owner not in {"svg", "html"}:
        raise DependencyCollectionError("paired coverage owner must be svg or html")
    repo = _canonical_directory(repo, "coverage repository")
    if owner == "svg":
        source = repo
    else:
        if html_source_root is None:
            raise DependencyCollectionError("HTML Cargo registry source root is required")
        source = _canonical_directory(html_source_root, "HTML Cargo registry source root")

    package = root_coverage._installed_validation(repo)
    if package is None or owner_package_name(repo) != OWNER_PACKAGES[owner]:
        raise DependencyCollectionError("paired coverage requires the installed validation and matching owner")
    root_coverage._initialize_owner_capacity(repo, package)
    root_coverage.local._ensure_report_directory(repo)
    with root_coverage._root_lock(repo / REPORT_DIRECTORY / "root-nextest-producer.lock"):
        target = repo / "target/llvm-cov-target"
        environment = _remap_flags(root_coverage._child_environment(repo), source)
        environment["NEXTEST_EXPERIMENTAL_RECORD"] = "1"
        state = repo / "target/nextest-root-state"
        before = artifacts.recorded_run_ids(repo) if state.is_dir() else set()
        attempt = root_coverage._attempt_directory(repo)
        cargo = _cargo_command()
        host, toolchain = _record_toolchain(attempt, repo, cargo, environment)
        metadata_command = paired_metadata_arguments(cargo, host)
        metadata_path = _run(attempt, "metadata-before", metadata_command, repo, environment)
        _verify_cargo_source(metadata_path, repo, owner, source)
        metadata = _binding(metadata_path, "Cargo metadata")

        environment["LLVM_PROFILE_FILE_NAME"] = f"{PROFILE_PREFIX}{attempt.name}-%4m.profraw"
        arguments = paired_nextest_arguments(
            repo, owner, threads if threads is not None else os.environ.get("TEST_THREADS", "1")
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
            raise DependencyCollectionError("Cargo metadata changed during paired coverage")
        events = _binding(events_path, "Cargo machine events")
        profiles = _profiles(target, attempt.name)
        files = (metadata, events, archive_binding, toolchain, *profiles)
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
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--owner", choices=("svg", "html", "shared"), required=True)
    parser.add_argument("--html-source-root", type=Path)
    parser.add_argument("--shared-svg-source", type=Path)
    parser.add_argument("--include-bridge", action="store_true")
    parser.add_argument("--receipt-file", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.owner == "shared":
            if args.shared_svg_source is None:
                raise DependencyCollectionError("shared coverage requires --shared-svg-source")
            collection = collect_shared_coverage(
                args.repo, args.shared_svg_source, include_bridge=args.include_bridge,
            )
        else:
            if args.include_bridge:
                raise DependencyCollectionError("--include-bridge requires --owner shared")
            collection = collect_dependency_coverage(
                args.repo, args.owner, html_source_root=args.html_source_root,
            )
        bindings = asdict(collection)
        if collection.rustc_target_cfg is None:
            bindings.pop("rustc_target_cfg")
        receipt = json.dumps({"schema": "krr-native-dependency-collection-v1", **bindings},
                             default=str, sort_keys=True)
        if args.receipt_file is None:
            print(receipt)
        else:
            with args.receipt_file.open("x", encoding="utf-8") as stream:
                stream.write(receipt + "\n")
        return 0
    except (DependencyCollectionError, OSError, ValueError) as error:
        print(f"dependency coverage collection failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
