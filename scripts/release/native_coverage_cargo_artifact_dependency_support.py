from __future__ import annotations

import json
from pathlib import Path

from native_coverage_cargo_artifact_test_support import CargoCoverageArtifactFixture
from native_coverage_dependency_llvm import FileBinding
from native_coverage_dependency_source import CRATES_IO_SOURCE


class CargoCoverageDependencyFixture(CargoCoverageArtifactFixture):
    def _resolved_fixture(self, directory: Path, *, registry: bool = False,
                          dependency_features: list[str] | None = None,
                          artifact_dependency_features: list[str] | None = None,
                          artifact_dependency_kind: str = "lib",
                          dev_only: bool = False,
                          include_dependency_artifact: bool = True) -> tuple[FileBinding, FileBinding, Path]:
        directory.mkdir(parents=True)
        root_id = ("registry+https://github.com/rust-lang/crates.io-index#"
                   if registry else "path+file:///owner#") + f"{self.package}@{self.version}"
        dependency_id = "registry+https://github.com/rust-lang/crates.io-index#dep@1.0.0"
        package = {**self.package_row, "id": root_id, "source": CRATES_IO_SOURCE if registry else None,
                   "dependencies": [{"name": "dep", "source": CRATES_IO_SOURCE, "req": "^1.0.0",
                                     "kind": None, "optional": False, "uses_default_features": True,
                                     "features": [], "target": None}]}
        dependency = {"name": "dep", "version": "1.0.0", "id": dependency_id,
                      "source": CRATES_IO_SOURCE, "manifest_path": str(directory / "dep-Cargo.toml"),
                      "targets": []}
        node = {"id": root_id, "features": ["default", "test-support"],
                "deps": [{"name": "dep", "pkg": dependency_id,
                          "dep_kinds": [{"kind": "dev" if dev_only else None, "target": None}]}]}
        dependency_node = {"id": dependency_id, "features": dependency_features or [], "deps": []}
        metadata = {"packages": [package, dependency], "resolve": {"nodes": [node, dependency_node]}}
        metadata_path = directory / "metadata.json"
        metadata_path.write_text(json.dumps(metadata), encoding="utf8")
        event_rows = [{"reason": "compiler-artifact", "package_id": root_id,
                       "target": {"name": "katana_svg_engine", "kind": ["lib"]},
                       "features": ["default", "test-support"]}]
        if include_dependency_artifact:
            event_rows.append({"reason": "compiler-artifact", "package_id": dependency_id,
                               "target": {"name": "dep", "kind": [artifact_dependency_kind]},
                               "features": (artifact_dependency_features if artifact_dependency_features is not None
                                             else dependency_features or [])})
        event_path = directory / "events.jsonl"
        event_path.write_text("\n".join(json.dumps(row) for row in event_rows), encoding="utf8")
        lock = directory / "Cargo.lock"
        checksum = "a" * 64
        root_lock = (
            f'[[package]]\nname = "{self.package}"\nversion = "{self.version}"\n'
            + (f'source = "{CRATES_IO_SOURCE}"\nchecksum = "{checksum}"\n' if registry else "")
        )
        lock.write_text(
            'version = 3\n\n' + root_lock + '\n[[package]]\nname = "dep"\nversion = "1.0.0"\n'
            f'source = "{CRATES_IO_SOURCE}"\nchecksum = "{checksum}"\n', encoding="utf8",
        )
        return self.binding_at(metadata_path), self.binding_at(event_path), lock

    def _optional_dependency_fixture(
        self, directory: Path, *, optional: bool = True,
        feature_definition: str = "dep-alias?/feature",
    ) -> tuple[FileBinding, FileBinding, Path]:
        directory.mkdir(parents=True)
        root_id = "path+file:///owner#" + f"{self.package}@{self.version}"
        dependency_id = "registry+https://github.com/rust-lang/crates.io-index#dep-name@1.0.0"
        downstream_id = "registry+https://github.com/rust-lang/crates.io-index#downstream@1.0.0"
        alias = "dep_alias"
        package = {**self.package_row, "id": root_id, "source": None,
                   "dependencies": [{"name": "dep-name", "rename": "dep-alias", "source": CRATES_IO_SOURCE,
                                     "req": "^1.0.0",
                                     "kind": None, "optional": optional, "uses_default_features": True,
                                     "features": [], "target": None}],
                   "features": {"default": [feature_definition]}}
        dependency = {"name": "dep-name", "version": "1.0.0", "id": dependency_id,
                      "source": CRATES_IO_SOURCE, "manifest_path": str(directory / "dep-Cargo.toml"),
                      "targets": [], "dependencies": [{"name": "downstream", "source": CRATES_IO_SOURCE,
                                                         "req": "^1.0.0", "kind": None, "optional": False,
                                                         "uses_default_features": True, "features": [],
                                                         "target": None}]}
        downstream = {"name": "downstream", "version": "1.0.0", "id": downstream_id,
                      "source": CRATES_IO_SOURCE, "manifest_path": str(directory / "downstream-Cargo.toml"),
                      "targets": [], "dependencies": []}
        root_dependencies = [{"name": alias, "pkg": dependency_id,
                              "dep_kinds": [{"kind": None, "target": None}]}]
        root_node = {"id": root_id, "features": ["default"], "deps": root_dependencies}
        dependency_node = {"id": dependency_id, "features": ["feature"],
                           "deps": [{"name": "downstream", "pkg": downstream_id,
                                     "dep_kinds": [{"kind": None, "target": None}]}]}
        downstream_node = {"id": downstream_id, "features": [], "deps": []}
        metadata_path = directory / "metadata.json"
        metadata_path.write_text(json.dumps({"packages": [package, dependency, downstream],
                                             "resolve": {"nodes": [root_node, dependency_node,
                                                                      downstream_node]}}),
                                 encoding="utf8")
        events_path = directory / "events.jsonl"
        events_path.write_text(json.dumps({"reason": "compiler-artifact", "package_id": root_id,
                                           "target": {"name": "katana_svg_engine", "kind": ["lib"]},
                                           "profile": {"test": False},
                                           "features": ["default"]}), encoding="utf8")
        lock = directory / "Cargo.lock"
        checksum = "a" * 64
        lock.write_text(
            'version = 3\n\n[[package]]\nname = "katana-svg-engine"\nversion = "0.4.26"\n'
            '\n[[package]]\nname = "dep-name"\nversion = "1.0.0"\n'
            f'source = "{CRATES_IO_SOURCE}"\nchecksum = "{checksum}"\n'
            '\n[[package]]\nname = "downstream"\nversion = "1.0.0"\n'
            f'source = "{CRATES_IO_SOURCE}"\nchecksum = "{checksum}"\n', encoding="utf8",
        )
        return self.binding_at(metadata_path), self.binding_at(events_path), lock
