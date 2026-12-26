"""Suite binary and consumer compilation identity checks."""

from __future__ import annotations

from pathlib import Path
from typing import cast

from native_coverage_cargo_artifact import (
    _load_object,
    _package_rows,
    _production_edges,
    _resolve_nodes,
    LibraryCompilation,
    read_library_compilation,
)
from native_coverage_dependency_pair import Collection
from native_coverage_dependency_source import CRATES_IO_SOURCE
from native_coverage_nextest_recording import read_recording
from native_coverage_result import JsonObject
from native_coverage_target_cfg import CargoTargetCfg
from native_nextest_coverage_commands import OWNER_PACKAGES


def _suite_binaries(collection: Collection, workspace: Path,
                    target_cfg: CargoTargetCfg | None = None,
                    include_bridge: bool = False) -> tuple[dict[str, list[str]], dict[str, int]]:
    metadata = _load_object(collection.cargo_metadata.path.read_text(encoding="utf-8"), "Cargo metadata")
    if metadata.get("workspace_root") != str(workspace):
        raise ValueError("shared coverage metadata belongs to another workspace")
    packages = _package_rows(metadata)
    lanes = ("svg", "html", "bridge") if include_bridge else ("svg", "html")
    expected = {OWNER_PACKAGES[lane]: str(workspace / lane / "Cargo.toml") for lane in lanes}
    owners = {pkg_id: str(row["name"]) for pkg_id, row in packages.items()
              if row.get("source") is None and expected.get(str(row.get("name"))) == row.get("manifest_path")}
    if set(owners.values()) != expected.keys() or len(owners) != len(expected):
        raise ValueError("shared coverage metadata lacks the original owner roles")
    roles = {name: pkg_id for pkg_id, name in owners.items()}
    svg = roles[OWNER_PACKAGES["svg"]]
    html = roles[OWNER_PACKAGES["html"]]
    bridge_registry = [pkg_id for pkg_id, row in packages.items()
              if row.get("name") == OWNER_PACKAGES["bridge"] and row.get("source") == CRATES_IO_SOURCE]
    if len(bridge_registry) != 1:
        raise ValueError("shared coverage requires exactly one registry Bridge package")
    bridge_registry_id = bridge_registry[0]
    nodes = _resolve_nodes(metadata)
    edges = [(html, svg), (html, bridge_registry_id), (bridge_registry_id, svg)]
    if include_bridge:
        edges.append((roles[OWNER_PACKAGES["bridge"]], svg))
    for origin, destination in edges:
        if origin not in nodes or not any(
            selected == destination and any(kind == "normal" for kind, _ in kinds)
            for _, selected, kinds in _production_edges(nodes[origin], nodes, target_cfg)
        ):
            raise ValueError("HTML and Bridge must resolve the same compiled SVG owner")

    binary_owners = {}
    with collection.cargo_events.path.open(encoding="utf-8") as events:
        for line in events:
            if not line.strip():
                continue
            row = _load_object(line, "Cargo build event")
            if row.get("reason") != "compiler-artifact":
                continue
            binary, pkg_id = row.get("executable"), row.get("package_id")
            if isinstance(binary, str) and isinstance(pkg_id, str) and pkg_id in owners:
                if binary in binary_owners:
                    raise ValueError("multiple owner compiler artifacts for one test executable")
                binary_owners[binary] = owners[pkg_id]

    recording = read_recording(collection.nextest_archive.path, collection.nextest_archive.digest,
                               collection.nextest_run_id, collection.target_directory)
    bins: dict[str, list[str]] = {name: [] for name in expected}
    counts = dict.fromkeys(expected, 0)
    for row in cast(list[JsonObject], recording["binaries"]):
        binary = str(row["binaryPath"])
        owner = binary_owners.get(binary)
        if owner is None:
            raise ValueError("recorded test executable was not built from either owner package")
        bins[owner].append(f"{binary}={row['binarySha256']}")
        counts[owner] += cast(int, row["matchedTests"])
    if any(count <= 0 for count in counts.values()):
        raise ValueError("shared coverage must execute tests from both owner packages")
    return bins, counts


def _consumer_compilations(collection: Collection, workspace: Path, target: str,
                           include_bridge: bool = False) -> dict[str, LibraryCompilation]:
    metadata = _load_object(collection.cargo_metadata.path.read_text(encoding="utf-8"), "Cargo metadata")
    packages = _package_rows(metadata)
    compiled = {}
    for lane, registry in (("html", False), ("bridge", True)):
        name = OWNER_PACKAGES[lane]
        if lane == "bridge" and include_bridge:
            matches = [row for row in packages.values()
                       if row.get("name") == name and row.get("source") is None
                       and row.get("manifest_path") == str(workspace / "bridge/Cargo.toml")]
            if len(matches) != 1:
                raise ValueError("shared coverage has no unique compiled local Bridge package")
            row = matches[0]
            manifest, version = row.get("manifest_path"), row.get("version")
            if not isinstance(manifest, str) or not isinstance(version, str):
                raise ValueError("shared coverage has an invalid compiled local Bridge identity")
            compiled["bridge-local"] = read_library_compilation(
                metadata=collection.cargo_metadata, events=collection.cargo_events,
                manifest=Path(manifest), package=name, version=version, target=target,
                output_root=collection.target_directory, registry_dependency=False,
                explicit_target=collection.explicit_target, select_by_identity=True,
            )
            matches = [row for row in packages.values()
                       if row.get("name") == name and row.get("source") == CRATES_IO_SOURCE]
        else:
            matches = [row for row in packages.values() if row.get("name") == name]
        if len(matches) != 1:
            raise ValueError(f"shared coverage has no unique compiled {lane} package")
        row = matches[0]
        manifest, version = row.get("manifest_path"), row.get("version")
        if not isinstance(manifest, str) or not isinstance(version, str):
            raise ValueError(f"shared coverage has an invalid compiled {lane} identity")
        compiled["bridge-registry" if lane == "bridge" and include_bridge else name] = read_library_compilation(
            metadata=collection.cargo_metadata, events=collection.cargo_events,
            manifest=Path(manifest), package=name, version=version, target=target,
            output_root=collection.target_directory, registry_dependency=registry,
            explicit_target=collection.explicit_target,
            select_by_identity=include_bridge and lane == "bridge",
        )
    return compiled
