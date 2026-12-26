"""Match the instrumented library units reported by two real Cargo builds."""

from __future__ import annotations

import re
from pathlib import Path
from typing import cast

from native_coverage_cargo_graph import (
    _activated_optional_dependencies, _compiler_unit, _inactive_optional_edge,
    _lock_rows as _lock_rows, _package_identity, _package_rows as _package_rows,
    _production_edges as _production_edges, _resolve_nodes as _resolve_nodes,
)
from native_coverage_cargo_inputs import (
    CargoCoverageArtifactError as CargoCoverageArtifactError,
    _load_object as _load_object,
)
from native_coverage_cargo_library import (
    LibraryCompilation as LibraryCompilation,
    read_library_compilation as read_library_compilation,
    require_same_library_compilation as require_same_library_compilation,
)
from native_coverage_dependency_llvm import FileBinding, _verify_stable
from native_coverage_result import JsonObject
from native_coverage_target_cfg import CargoTargetCfg


def verify_resolved_dependency_closure(
    *, metadata: FileBinding, events: FileBinding, lockfile: Path,
    package: str, version: str, manifest: Path, lock_sha256: str | None = None,
    target_cfg: CargoTargetCfg | None = None,
) -> tuple[tuple[object, ...], ...]:
    """Bind normal/build resolved edges to lock rows and real compiler artifacts."""
    _verify_stable((metadata, events))
    document = _load_object(metadata.path.read_text(encoding="utf-8"), "Cargo metadata")
    packages, nodes = _package_rows(document), _resolve_nodes(document)
    selected = [row for row in packages.values() if row.get("name") == package
                and row.get("version") == version and row.get("manifest_path") == str(manifest)]
    if len(selected) != 1:
        raise CargoCoverageArtifactError("resolved owner package is not unique")
    root_id = cast(str, selected[0]["id"])
    artifacts: dict[str, list[JsonObject]] = {}
    with events.path.open(encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            row = _load_object(line, "Cargo build event")
            if row.get("reason") != "compiler-artifact":
                continue
            artifact_id = row.get("package_id")
            if not isinstance(artifact_id, str):
                raise CargoCoverageArtifactError("compiler artifact package identity is invalid")
            artifacts.setdefault(artifact_id, []).append(row)
    reachable: set[str] = set()
    edge_map: dict[str, list[tuple[str, str, tuple[tuple[str, str], ...]]]] = {}
    compiler_features: dict[str, set[tuple[str, tuple[str, ...], tuple[str, ...]]]] = {}
    pending = [root_id]
    while pending:
        node_id = pending.pop()
        if node_id in reachable:
            continue
        if node_id not in nodes or node_id not in packages:
            raise CargoCoverageArtifactError("Cargo resolve references an unknown package")
        reachable.add(node_id)
        rows = artifacts.get(node_id, [])
        if node_id == root_id:
            # 本体のテストtargetの機能を通常ライブラリの依存選択へ混ぜない。
            rows = [row for row in rows if isinstance(row.get("target"), dict)
                    and cast(JsonObject, row["target"]).get("kind") in (["lib"], ["rlib"])
                    and isinstance(row.get("profile"), dict) and cast(JsonObject, row["profile"]).get("test") is False]
        units = {_compiler_unit(row) for row in rows}
        if node_id != root_id and units:
            compiler_features[node_id] = units
        # Cargoの解決一覧には、実効featureが要求しない任意依存も残ることがある。
        active_features = {feature for _, _, features in units for feature in features}
        activated = _activated_optional_dependencies(packages[node_id], active_features) if units else None
        edges = [(alias, destination, kinds)
                 for alias, destination, kinds in _production_edges(nodes[node_id], nodes, target_cfg)
                 if destination not in packages
                 or not _inactive_optional_edge(packages[node_id], packages[destination], alias, kinds, activated)]
        edge_map[node_id] = edges
        pending.extend(target for _, target, _ in edges)

    lock_rows = _lock_rows(lockfile, lock_sha256)
    checksums: dict[str, str] = {}
    identities: dict[str, tuple[str, str, str]] = {}
    for node_id in reachable:
        identity = _package_identity(packages[node_id], node_id == root_id)
        name, node_version, source = identity
        raw_source = packages[node_id].get("source")
        expected_source = None if raw_source is None or (isinstance(raw_source, str) and raw_source.startswith("path+")) else raw_source
        matches = [row for row in lock_rows if row.get("name") == name
                   and row.get("version") == node_version and row.get("source") == expected_source]
        if len(matches) != 1:
            raise CargoCoverageArtifactError("Cargo.lock does not bind the resolved dependency source")
        checksum = matches[0].get("checksum")
        if source != "root":
            if not isinstance(checksum, str) or re.fullmatch(r"[0-9a-f]{64}", checksum) is None:
                raise CargoCoverageArtifactError("Cargo.lock registry checksum is invalid")
            checksums[node_id] = checksum
        else:
            checksums[node_id] = "root"
        identities[node_id] = identity

    if compiler_features.keys() != reachable - {root_id}:
        raise CargoCoverageArtifactError("resolved dependency lacks a compiler artifact")
    records: list[tuple[object, ...]] = []
    for node_id in reachable:
        name, node_version, source = identities[node_id]
        edges = []
        for alias, target_id, kinds in edge_map[node_id]:
            target_name, target_version, target_source = identities[target_id]
            edges.append((alias, target_name, target_version, target_source, kinds))
        records.append((name, node_version, source, checksums[node_id],
                        tuple(sorted(compiler_features.get(node_id, ()))), tuple(sorted(edges))))
    _verify_stable((metadata, events))
    return tuple(sorted(records, key=lambda row: (str(row[0]), str(row[1]), str(row[2]), str(row[3]), str(row[5]))))
