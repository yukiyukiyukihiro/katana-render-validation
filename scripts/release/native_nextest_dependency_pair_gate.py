#!/usr/bin/env python3
"""Collect and verify the complete SVG/HTML dependency coverage pair in one runner."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys

from native_coverage_dependency_pair import PackageInputs, verify_dependency_pair
from native_coverage_dependency_source import verify_dependency_source
from native_coverage_result import JsonObject
from native_coverage_shared_dependency import verify_shared_dependency
from native_coverage_shared_workspace import verify_shared_workspace
from native_nextest_coverage_commands import paired_metadata_arguments
from native_nextest_dependency_inputs import _binding, _canonical_directory
from native_nextest_dependency_tools import _cargo_command, _run
from native_nextest_pair_inputs import (
    SVG_PACKAGE, BRIDGE_PACKAGE, _registry_source as _registry_source, _registry_directory,
    _cache_archive as _cache_archive, _clean_revision as _clean_revision, _owner_version,
    _host_and_llvm_bin,
)
from native_nextest_pair_collection import (
    _receipt_binding as _receipt_binding, _collect, _prepare_collection_workspace,
)


def run_pair(*, svg_repo: Path, html_repo: Path, output: Path, svg_archive: Path | None,
             shared_workspace: bool = False, bridge_repo: Path | None = None,
             bridge_archive: Path | None = None, include_bridge: bool = False) -> JsonObject:
    svg_repo = _canonical_directory(svg_repo, "SVG checkout")
    html_repo = _canonical_directory(html_repo, "HTML checkout")
    if include_bridge and not shared_workspace:
        raise ValueError("Bridge coverage requires the shared workspace")
    if include_bridge and bridge_repo is None:
        raise ValueError("shared Bridge coverage requires a Bridge checkout")
    if not include_bridge and (bridge_repo is not None or bridge_archive is not None):
        raise ValueError("Bridge inputs require --include-bridge")
    if bridge_repo is not None:
        bridge_repo = _canonical_directory(bridge_repo, "Bridge checkout")
    repos = tuple(repo for repo in (svg_repo, html_repo, bridge_repo) if repo is not None)
    if any(left.is_relative_to(right) or right.is_relative_to(left)
           for index, left in enumerate(repos) for right in repos[index + 1:]):
        raise ValueError("coverage requires two independent owner checkouts")
    if (not output.is_absolute() or output.resolve() != output
            or any(output.is_relative_to(repo) for repo in repos)):
        raise ValueError("pair evidence requires a canonical path outside both checkouts")
    output.mkdir(mode=0o700)
    environment = dict(os.environ)
    cargo_home = Path(environment.get("CARGO_HOME", str(Path.home() / ".cargo")))
    owner_commit = _clean_revision(output, "svg-before", svg_repo, environment)
    html_commit = _clean_revision(output, "html-before", html_repo, environment)
    version = _owner_version(svg_repo, SVG_PACKAGE)
    bridge_version = _owner_version(bridge_repo, BRIDGE_PACKAGE) if bridge_repo is not None else None
    host, llvm_bin = _host_and_llvm_bin(output, html_repo, environment)
    suffix = ".exe" if os.name == "nt" else ""
    profdata = _binding(llvm_bin / f"llvm-profdata{suffix}", "Rust llvm-profdata")
    cov = _binding(llvm_bin / f"llvm-cov{suffix}", "Rust llvm-cov")
    argv = paired_metadata_arguments(_cargo_command(), host)
    metadata = _run(output, "html-locked-metadata", argv, html_repo, environment)
    source = _registry_source(metadata, html_repo, version)
    bridge_source = (_registry_source(metadata, html_repo, bridge_version, package=BRIDGE_PACKAGE)
                     if bridge_version is not None else None)
    if svg_archive is None:
        svg_archive = _cache_archive(source, cargo_home)
    else:
        _registry_directory(source, cargo_home)
    package = PackageInputs(SVG_PACKAGE, version, owner_commit, html_repo / "Cargo.lock",
                            svg_archive, svg_repo, source)
    verified = verify_dependency_source(**asdict(package))
    bridge_commit = _clean_revision(output, "bridge-before", bridge_repo, environment) if bridge_repo else None
    bridge_verified = None
    if include_bridge:
        assert (bridge_repo is not None and bridge_version is not None
                and bridge_source is not None and bridge_commit is not None)
        if bridge_archive is None:
            bridge_archive = _cache_archive(bridge_source, cargo_home, BRIDGE_PACKAGE)
        else:
            _registry_directory(bridge_source, cargo_home, BRIDGE_PACKAGE)
        bridge_verified = verify_dependency_source(
            package=BRIDGE_PACKAGE, version=bridge_version, owner_commit=bridge_commit,
            lockfile=html_repo / "Cargo.lock", archive=bridge_archive,
            owner_root=bridge_repo, dependency_root=bridge_source,
        )

    verification = output / "verification"
    verification.mkdir()
    if shared_workspace:
        workspace = output / "workspace"
        svg_source, lock_sha256 = _prepare_collection_workspace(
            workspace, svg_repo, html_repo, host, output, environment,
            bridge=bridge_repo if include_bridge else None,
        )
        shared = _collect(output, workspace, "shared", environment, source=svg_source,
                          include_bridge=include_bridge)
        verify_shared_workspace(workspace, svg_repo, html_repo,
                               bridge=bridge_repo if include_bridge else None)
        result = verify_shared_dependency(package=package, collection=shared, workspace=workspace,
                                          lock_sha256=lock_sha256, target=host,
                                          llvm_profdata=profdata, llvm_cov=cov, output=verification,
                                          include_bridge=include_bridge,
                                          bridge_lock=bridge_repo / "Cargo.lock" if bridge_repo is not None else None)
        verify_shared_workspace(workspace, svg_repo, html_repo,
                               bridge=bridge_repo if include_bridge else None)
    else:
        owner = _collect(output, svg_repo, "svg", environment)
        consumer = _collect(output, html_repo, "html", environment, source=source)
        result = verify_dependency_pair(package=package, owner=owner, dependency=consumer, target=host,
                                        llvm_profdata=profdata, llvm_cov=cov, output=verification)
    if (_clean_revision(output, "svg-after", svg_repo, environment) != owner_commit
            or _clean_revision(output, "html-after", html_repo, environment) != html_commit
            or (bridge_repo is not None
                and _clean_revision(output, "bridge-after", bridge_repo, environment) != bridge_commit)):
        raise ValueError("an owner revision changed during paired collection")
    if result["sourceSha256"] != verified.source_sha256 or result["lockSha256"] != verified.lock_sha256:
        raise ValueError("locked package inputs changed during paired collection")
    result["htmlCommit"] = html_commit
    if bridge_verified is not None:
        result["bridgeCommit"] = bridge_commit
        result["bridgeArchiveSha256"] = bridge_verified.archive_sha256
        result["bridgeSourceSha256"] = bridge_verified.source_sha256
    receipt = output / "result.json"
    with receipt.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, sort_keys=True)
        stream.write("\n")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--svg-repo", required=True, type=Path)
    parser.add_argument("--html-repo", required=True, type=Path)
    parser.add_argument("--svg-archive", type=Path, help="override the Cargo cache with the exact candidate archive")
    parser.add_argument("--bridge-repo", type=Path)
    parser.add_argument("--bridge-archive", type=Path)
    parser.add_argument("--include-bridge", action="store_true")
    parser.add_argument("--shared-workspace", action="store_true", help="measure both suites in one Cargo context")
    parser.add_argument("--output", required=True, type=Path, help="new evidence directory")
    args = parser.parse_args(argv)
    try:
        result = run_pair(svg_repo=args.svg_repo, html_repo=args.html_repo, output=args.output,
                          svg_archive=args.svg_archive, shared_workspace=args.shared_workspace,
                          bridge_repo=args.bridge_repo, bridge_archive=args.bridge_archive,
                          include_bridge=args.include_bridge)
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, ValueError) as error:
        print(f"paired coverage gate failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
