from __future__ import annotations

import hashlib
from pathlib import Path
import tomllib
from typing import cast

from native_coverage_cargo_inputs import CargoCoverageArtifactError, _object
from native_coverage_dependency_llvm import _file_stamp
from native_coverage_dependency_source import CRATES_IO_SOURCE
from native_coverage_result import JsonObject
from native_coverage_target_cfg import CargoTargetCfg


def _package_rows(document: JsonObject) -> dict[str, JsonObject]:
    rows = document.get("packages")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise CargoCoverageArtifactError("Cargo metadata package list is invalid")
    result = {row.get("id"): row for row in rows if isinstance(row.get("id"), str)}
    if len(result) != len(rows):
        raise CargoCoverageArtifactError("Cargo package identities are missing or duplicated")
    return cast(dict[str, JsonObject], result)


def _resolve_nodes(document: JsonObject) -> dict[str, JsonObject]:
    resolve = _object(document.get("resolve"), "Cargo resolve")
    rows = resolve.get("nodes")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise CargoCoverageArtifactError("Cargo resolve node list is invalid")
    result = {row.get("id"): row for row in rows if isinstance(row.get("id"), str)}
    if len(result) != len(rows):
        raise CargoCoverageArtifactError("Cargo resolve node identities are missing or duplicated")
    return cast(dict[str, JsonObject], result)


def _activated_optional_dependencies(package: JsonObject, active_features: set[str]) -> set[str] | None:
    features = package.get("features")
    if not isinstance(features, dict):
        return None
    activated: set[str] = set()
    for feature in active_features:
        entries = features.get(feature)
        if not isinstance(entries, list) or any(not isinstance(entry, str) for entry in entries):
            return None
        for entry in entries:
            dependency, separator, _ = entry.partition("/")
            if entry.startswith("dep:"):
                activated.add(entry[4:])
            elif separator and not dependency.endswith("?"):
                activated.add(dependency)
    return activated


def _inactive_optional_edge(package: JsonObject, target: JsonObject, alias: str,
                            kinds: tuple[tuple[str, str], ...], activated: set[str] | None) -> bool:
    declarations = package.get("dependencies")
    if activated is None or not isinstance(declarations, list):
        return False
    matched: set[tuple[str, str]] = set()
    for dependency in declarations:
        if not isinstance(dependency, dict):
            return False
        name = dependency.get("name")
        key = dependency.get("rename") or name
        if name != target.get("name") or not isinstance(key, str) or key.replace("-", "_") != alias:
            continue
        kind = dependency.get("kind") or "normal"
        platform = dependency.get("target") or ""
        if not isinstance(kind, str) or not isinstance(platform, str):
            return False
        if (kind, platform) not in kinds:
            continue
        if dependency.get("optional") is not True or key in activated:
            return False
        matched.add((kind, platform))
    return matched == set(kinds)


def _production_edges(node: JsonObject, nodes: dict[str, JsonObject],
                      target_cfg: CargoTargetCfg | None = None) -> list[tuple[str, str, tuple[tuple[str, str], ...]]]:
    dependencies = node.get("deps")
    if not isinstance(dependencies, list):
        raise CargoCoverageArtifactError("Cargo resolve dependency edges are invalid")
    edges: list[tuple[str, str, tuple[tuple[str, str], ...]]] = []
    for dependency in dependencies:
        if not isinstance(dependency, dict) or set(dependency) != {"name", "pkg", "dep_kinds"}:
            raise CargoCoverageArtifactError("Cargo resolve dependency edge shape is invalid")
        alias, target_id, kinds = dependency["name"], dependency["pkg"], dependency["dep_kinds"]
        if (not isinstance(alias, str) or not alias or not isinstance(target_id, str)
                or target_id not in nodes or not isinstance(kinds, list) or not kinds):
            raise CargoCoverageArtifactError("Cargo resolve dependency edge is invalid")
        selected: list[tuple[str, str]] = []
        for kind in kinds:
            if (not isinstance(kind, dict) or set(kind) != {"kind", "target"}
                    or kind["kind"] not in (None, "normal", "build", "dev")
                    or (kind["target"] is not None and not isinstance(kind["target"], str))):
                raise CargoCoverageArtifactError("Cargo resolve dependency kind or target is invalid")
            platform = kind["target"] or ""
            if (kind["kind"] in (None, "normal", "build")
                    and (target_cfg is None or target_cfg.includes(platform))):
                selected.append((kind["kind"] or "normal", platform))
        if selected:
            edges.append((alias, target_id, tuple(sorted(selected))))
    return edges


def _lock_rows(lockfile: Path, expected_sha256: str | None) -> list[JsonObject]:
    if (not lockfile.is_absolute() or lockfile.resolve(strict=True) != lockfile
            or not lockfile.is_file() or lockfile.name != "Cargo.lock"):
        raise CargoCoverageArtifactError("Cargo.lock path is not canonical")
    try:
        stamp = _file_stamp(lockfile, "Cargo.lock")
        raw = lockfile.read_bytes()
        if _file_stamp(lockfile, "Cargo.lock") != stamp:
            raise CargoCoverageArtifactError("Cargo.lock changed during verification")
        if expected_sha256 is not None and hashlib.sha256(raw).hexdigest() != expected_sha256:
            raise CargoCoverageArtifactError("coverage lock differs from the verified source lock")
        lock = tomllib.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise CargoCoverageArtifactError("Cargo.lock cannot be read") from error
    rows = lock.get("package")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise CargoCoverageArtifactError("Cargo.lock package list is invalid")
    return cast(list[JsonObject], rows)


def _package_identity(row: JsonObject, is_root: bool) -> tuple[str, str, str]:
    name, version = row.get("name"), row.get("version")
    source = row.get("source")
    if (not isinstance(name, str) or not isinstance(version, str)
            or (source is not None and not isinstance(source, str))):
        raise CargoCoverageArtifactError("Cargo package identity is invalid")
    if is_root:
        return name, version, "root"
    if source != CRATES_IO_SOURCE:
        raise CargoCoverageArtifactError("coverage dependency source is not the published registry")
    return name, version, source


def _compiler_unit(row: JsonObject) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    target = row.get("target")
    if not isinstance(target, dict) or not isinstance(target.get("name"), str):
        raise CargoCoverageArtifactError("compiler artifact target identity is invalid")
    kinds = target.get("kind")
    if (not isinstance(kinds, list) or not kinds or any(not isinstance(kind, str) or not kind for kind in kinds)
            or len(kinds) != len(set(kinds))):
        raise CargoCoverageArtifactError("compiler artifact target kind is invalid")
    features = row.get("features")
    if (not isinstance(features, list) or any(not isinstance(name, str) or not name for name in features)
            or len(features) != len(set(features))):
        raise CargoCoverageArtifactError("compiler artifact effective features are invalid")
    return target["name"], tuple(sorted(kinds)), tuple(sorted(features))
