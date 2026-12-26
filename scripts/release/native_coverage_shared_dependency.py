"""Verify both test suites from one source-bound SVG compilation."""

from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
from pathlib import Path
from typing import cast

from native_coverage_cargo_artifact import (
    _lock_rows,
    read_library_compilation,
    verify_resolved_dependency_closure,
)
from native_coverage_dependency_llvm import FileBinding, _verify_stable, merge_and_export
from native_coverage_dependency_pair import Collection, PackageInputs, _record
from native_coverage_dependency_report import validate_dependency_union_report
from native_coverage_dependency_source import CRATES_IO_SOURCE, verify_dependency_source
from native_coverage_result import JsonObject
from native_coverage_target_cfg import CargoTargetCfg
from native_nextest_coverage_commands import OWNER_PACKAGES
from native_coverage_shared_suites import (
    _consumer_compilations as _consumer_compilations,
    _suite_binaries as _suite_binaries,
)


def verify_shared_lock(lock: Path, svg_lock: Path, html_lock: Path, bridge_lock: Path | None = None) -> str:
    """Admit only published inputs held by at least one of the two original locks."""
    def registry_row(row: JsonObject) -> tuple[object, ...]:
        return tuple(row.get(key) for key in ("name", "version", "source", "checksum"))

    original = {
        registry_row(row)
        for source in ((svg_lock, html_lock, bridge_lock)
                       if bridge_lock is not None else (svg_lock, html_lock))
        for row in _lock_rows(source, None)
        if row.get("source") == CRATES_IO_SOURCE
    }
    digest = hashlib.sha256(lock.read_bytes()).hexdigest()
    local = []
    for row in _lock_rows(lock, digest):
        if row.get("source") is None:
            local.append(row.get("name"))
        elif registry_row(row) not in original:
            raise ValueError(f"shared coverage selected an unbound version or checksum: {row.get('name')}")
    required = [OWNER_PACKAGES["svg"], OWNER_PACKAGES["html"]]
    if bridge_lock is not None:
        required.append(OWNER_PACKAGES["bridge"])
    if any(local.count(name) != 1 for name in required) or len(local) != len(required):
        raise ValueError("shared coverage requires exactly the admitted local owner packages")
    return digest


def verify_shared_dependency(
    *, package: PackageInputs, collection: Collection, workspace: Path, lock_sha256: str, target: str,
    llvm_profdata: FileBinding, llvm_cov: FileBinding, output: Path,
    include_bridge: bool = False, bridge_lock: Path | None = None,
) -> JsonObject:
    """Apply the existing line policy after one build and one unfiltered test run."""
    if (not output.is_absolute() or output.resolve(strict=True) != output or not output.is_dir()
            or any(output.iterdir())):
        raise ValueError("shared verification output must be an empty canonical directory")
    rustc_facts = collection.rustc_facts
    rustc_target_cfg = collection.rustc_target_cfg
    if rustc_facts is None or rustc_target_cfg is None or not collection.profiles:
        raise ValueError("shared coverage requires recorded compiler facts and physical profiles")
    files = (collection.cargo_metadata, collection.cargo_events, collection.nextest_archive,
             rustc_facts, rustc_target_cfg, *collection.profiles, llvm_profdata, llvm_cov)
    _verify_stable(files)
    if [line for line in rustc_facts.path.read_text().splitlines() if line.startswith("host:")] != [f"host: {target}"]:
        raise ValueError("shared coverage target differs from the recorded Rust host")
    target_cfg = CargoTargetCfg.from_rustc(target, rustc_target_cfg.path.read_text(encoding="utf-8"))

    source = verify_dependency_source(**asdict(package))
    lock = workspace / "Cargo.lock"
    if include_bridge and bridge_lock is None:
        raise ValueError("shared coverage requires the Bridge owner lock")
    if not include_bridge and bridge_lock is not None:
        raise ValueError("Bridge owner lock requires include_bridge")
    if verify_shared_lock(lock, package.owner_root / "Cargo.lock", package.lockfile, bridge_lock) != lock_sha256:
        raise ValueError("shared coverage lock differs from the admitted lock")
    manifest = workspace / "svg/Cargo.toml"
    compilation = read_library_compilation(
        metadata=collection.cargo_metadata, events=collection.cargo_events,
        manifest=manifest, package=package.package, version=package.version, target=target,
        output_root=collection.target_directory, registry_dependency=False,
        explicit_target=collection.explicit_target,
    )
    closure = verify_resolved_dependency_closure(
        metadata=collection.cargo_metadata, events=collection.cargo_events, lockfile=lock,
        package=package.package, version=package.version, manifest=manifest, lock_sha256=lock_sha256,
        target_cfg=target_cfg,
    )
    compiled = _consumer_compilations(collection, workspace, target, include_bridge)
    bins, counts = _suite_binaries(collection, workspace, target_cfg, include_bridge)

    def export(name: str, binaries: list[str]) -> object:
        destination = output / name
        destination.mkdir()
        result = merge_and_export(
            profdata=[_record(profile) for profile in collection.profiles], binary=binaries,
            llvm_profdata=_record(llvm_profdata), llvm_cov=_record(llvm_cov), output_dir=destination,
        )
        with Path(cast(str, result["export"])).open("rb") as stream:
            return json.load(stream)

    owner_objects, html_objects = bins[package.package], bins[OWNER_PACKAGES["html"]]
    consumer_objects = html_objects + (bins[OWNER_PACKAGES["bridge"]] if include_bridge else [])
    # 共有profileを役割ごとの実行ファイルでも読み、合算時の行マッピングが欠けないことを照合する。
    native = export("owner", owner_objects)
    consumer = export("consumer", consumer_objects)
    combined = export("combined", owner_objects + consumer_objects)
    _verify_stable(files)
    if hashlib.sha256(lock.read_bytes()).hexdigest() != lock_sha256:
        raise ValueError("shared coverage lock changed during verification")
    totals = validate_dependency_union_report(
        native, consumer, combined, virtual_root=f"/krr/coverage/{package.package}",
        source_paths=source.rust_sources, owner=package.package,
        physical_roots=(str(workspace / "svg"), str(package.owner_root), str(package.dependency_root)),
    )
    fingerprint = {"metadataSha256": collection.cargo_metadata.digest, "svgClosure": closure,
                   "targetCfgSha256": rustc_target_cfg.digest,
                   "compiledConsumers": {name: asdict(unit) for name, unit in compiled.items()}}
    schema = "krr-native-shared-dependency-coverage-v3" if include_bridge else "krr-native-shared-dependency-coverage-v2"
    return {"schema": schema, "package": source.package,
            "version": source.version, "ownerCommit": source.owner_commit, "sourceSha256": source.source_sha256,
            "archiveSha256": source.archive_sha256, "lockSha256": source.lock_sha256,
            "runId": collection.nextest_run_id, "suiteCounts": counts, "sharedLockSha256": lock_sha256,
            "dependencyGraphSha256": hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest(),
            "rustcFactsSha256": rustc_facts.digest, "compilation": asdict(compilation), "lines": totals}
