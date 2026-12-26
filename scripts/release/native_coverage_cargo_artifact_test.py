from __future__ import annotations

import unittest

from dataclasses import replace
import json

from native_coverage_cargo_artifact import (
    CargoCoverageArtifactError,
    read_library_compilation,
    require_same_library_compilation,
)
from native_coverage_cargo_artifact_test_support import CargoCoverageArtifactFixture


class CargoCoverageArtifactTest(CargoCoverageArtifactFixture):
    def test_uses_the_real_library_artifact_instead_of_the_declarations_or_test_artifact(self) -> None:
        test_artifact = {**self.artifact, "features": ["different-test-features"],
                         "profile": {**self.artifact["profile"], "test": True}}
        result = self.read([test_artifact, self.artifact, self.terminal])
        self.assertEqual(result.features, ("default", "test-support"))
        self.assertEqual(result.debuginfo, 0)
        with self.assertRaisesRegex(CargoCoverageArtifactError, "effective features differ"):
            require_same_library_compilation(result, replace(result, features=("default",)))
        with self.assertRaisesRegex(CargoCoverageArtifactError, "profile"):
            require_same_library_compilation(result, replace(result, debuginfo=2))

    def test_rejects_duplicate_library_or_incomplete_build(self) -> None:
        with self.assertRaisesRegex(CargoCoverageArtifactError, "artifact is ambiguous"):
            self.read([self.artifact, self.artifact, self.terminal])
        with self.assertRaisesRegex(CargoCoverageArtifactError, "terminal build event is absent"):
            self.read([self.artifact])
        with self.assertRaisesRegex(CargoCoverageArtifactError, "continues after"):
            self.read([self.artifact, self.terminal, self.artifact])

    def test_rejects_a_different_registry_or_target_profile_path(self) -> None:
        with self.assertRaisesRegex(CargoCoverageArtifactError, "package origin differs"):
            self.read(registry=False)
        self.artifact["filenames"] = [str(self.root / "debug/deps/engine.rlib")]
        with self.assertRaisesRegex(CargoCoverageArtifactError, "fixed target/profile"):
            self.read()

    def test_identity_selection_admits_same_name_and_version_from_distinct_sources(self) -> None:
        local_root = self.root / "local"
        local_manifest = local_root / "Cargo.toml"
        local_manifest.parent.mkdir()
        local_manifest.write_text("[package]\n")
        local_library = {"name": "katana_svg_engine", "kind": ["lib"],
                         "src_path": str(local_root / "src/lib.rs")}
        local_id = "path+file:///owner#katana-svg-engine@0.4.26"
        local_row = {**self.package_row, "id": local_id, "source": None,
                     "manifest_path": str(local_manifest), "targets": [local_library]}
        local_artifact = {**self.artifact, "package_id": local_id,
                          "manifest_path": str(local_manifest), "target": local_library}
        metadata = self.binding(
            "metadata-duplicate.json",
            json.dumps({"packages": [self.package_row, local_row]}).encode(),
        )
        events = self.binding(
            "events-duplicate.jsonl",
            "\n".join(json.dumps(row) for row in [self.artifact, local_artifact, self.terminal]).encode(),
        )
        result = read_library_compilation(
            metadata=metadata, events=events, manifest=local_manifest,
            package=self.package, version=self.version, target=self.target,
            output_root=self.root, registry_dependency=False, select_by_identity=True,
        )
        self.assertEqual(result.features, ("default", "test-support"))


if __name__ == "__main__":
    from native_coverage_cargo_artifact_closure_test import CargoCoverageArtifactClosureTest as CargoCoverageArtifactClosureTest
    from native_coverage_cargo_artifact_features_test import CargoCoverageArtifactFeaturesTest as CargoCoverageArtifactFeaturesTest

    unittest.main()
