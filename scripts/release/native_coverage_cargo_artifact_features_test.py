from __future__ import annotations

import json

from native_coverage_cargo_artifact import CargoCoverageArtifactError, verify_resolved_dependency_closure
from native_coverage_cargo_artifact_dependency_support import CargoCoverageDependencyFixture
from native_coverage_target_cfg import CargoTargetCfg


class CargoCoverageArtifactFeaturesTest(CargoCoverageDependencyFixture):
    def test_owner_only_test_target_does_not_change_production_closure(self) -> None:
        metadata, events, lock = self._resolved_fixture(self.root / "owner-tests")
        arguments = {
            "metadata": metadata, "lockfile": lock, "package": self.package,
            "version": self.version, "manifest": self.manifest,
        }
        expected = verify_resolved_dependency_closure(events=events, **arguments)
        root_event = json.loads(events.path.read_text().splitlines()[0])
        root_event["target"] = {"name": "svg_integration_test", "kind": ["test"]}
        with events.path.open("a", encoding="utf-8") as stream:
            stream.write("\n" + json.dumps(root_event) + "\n")
        self.assertEqual(verify_resolved_dependency_closure(events=self.binding_at(events.path), **arguments),
                         expected)

    def test_rejects_missing_dependency_artifact(self) -> None:
        metadata, events, lock = self._resolved_fixture(
            self.root / "missing-artifact", include_dependency_artifact=False
        )
        with self.assertRaisesRegex(CargoCoverageArtifactError, "lacks a compiler artifact"):
            verify_resolved_dependency_closure(
                metadata=metadata, events=events, lockfile=lock, package=self.package,
                version=self.version, manifest=self.manifest,
            )

    def test_inactive_optional_features_do_not_reach_unresolved_dependencies(self) -> None:
        metadata, events, lock = self._optional_dependency_fixture(self.root / "inactive")
        result = verify_resolved_dependency_closure(
            metadata=metadata, events=events, lockfile=lock,
            package=self.package, version=self.version, manifest=self.manifest,
        )
        self.assertEqual(tuple(row[0:2] for row in result), ((self.package, self.version),))

    def test_active_optional_features_require_their_compiler_artifact(self) -> None:
        for index, feature in enumerate(("dep:dep-alias", "dep-alias/feature")):
            metadata, events, lock = self._optional_dependency_fixture(
                self.root / f"active-{index}", feature_definition=feature,
            )
            with self.subTest(feature=feature):
                with self.assertRaisesRegex(CargoCoverageArtifactError,
                                             "resolved dependency lacks a compiler artifact"):
                    verify_resolved_dependency_closure(
                        metadata=metadata, events=events, lockfile=lock,
                        package=self.package, version=self.version, manifest=self.manifest,
                    )

    def test_mandatory_renamed_hyphenated_dependency_requires_its_artifact(self) -> None:
        metadata, events, lock = self._optional_dependency_fixture(
            self.root / "mandatory-renamed", optional=False,
        )
        with self.assertRaisesRegex(CargoCoverageArtifactError,
                                     "resolved dependency lacks a compiler artifact"):
            verify_resolved_dependency_closure(
                metadata=metadata, events=events, lockfile=lock,
                package=self.package, version=self.version, manifest=self.manifest,
            )

    def test_unknown_parent_feature_does_not_exempt_a_missing_dependency(self) -> None:
        metadata, events, lock = self._optional_dependency_fixture(self.root / "unknown-feature")
        event = json.loads(events.path.read_text())
        event["features"].append("undeclared")
        events.path.write_text(json.dumps(event))
        with self.assertRaisesRegex(CargoCoverageArtifactError, "lacks a compiler artifact"):
            verify_resolved_dependency_closure(
                metadata=metadata, events=self.binding_at(events.path), lockfile=lock,
                package=self.package, version=self.version, manifest=self.manifest,
            )

    def test_only_mandatory_declarations_for_the_compiled_platform_require_an_artifact(self) -> None:
        metadata, events, lock = self._optional_dependency_fixture(self.root / "target-variants")
        graph = json.loads(metadata.path.read_text())
        package = next(row for row in graph["packages"] if row["name"] == self.package)
        dependency = package["dependencies"][0]
        raw_linux = 'cfg(all(target_os = "linux", not(use_libc)))'
        libc_or_windows = 'cfg(any(windows, use_libc))'
        package["dependencies"] = [
            {**dependency, "target": raw_linux},
            {**dependency, "target": libc_or_windows, "optional": False},
        ]
        owner = next(row for row in graph["resolve"]["nodes"] if row["id"] == package["id"])
        owner["deps"][0]["dep_kinds"] = [
            {"kind": None, "target": raw_linux},
            {"kind": None, "target": libc_or_windows},
        ]
        metadata.path.write_text(json.dumps(graph))
        inputs = dict(metadata=self.binding_at(metadata.path), events=events, lockfile=lock,
                      package=self.package, version=self.version, manifest=self.manifest)
        linux = CargoTargetCfg.from_rustc(
            "x86_64-unknown-linux-gnu", 'target_arch="x86_64"\ntarget_os="linux"\nunix\n',
        )
        self.assertEqual(tuple(row[0] for row in verify_resolved_dependency_closure(**inputs, target_cfg=linux)),
                         (self.package,))
        for triple, cfg in (
            ("x86_64-unknown-linux-gnu", 'target_arch="x86_64"\ntarget_os="linux"\nunix\nuse_libc\n'),
            ("x86_64-pc-windows-msvc", 'target_arch="x86_64"\ntarget_os="windows"\nwindows\n'),
        ):
            with self.subTest(triple=triple):
                with self.assertRaisesRegex(CargoCoverageArtifactError, "lacks a compiler artifact"):
                    verify_resolved_dependency_closure(**inputs, target_cfg=CargoTargetCfg.from_rustc(triple, cfg))
