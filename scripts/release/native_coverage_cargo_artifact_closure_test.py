from __future__ import annotations

import hashlib

from native_coverage_cargo_artifact import (
    CargoCoverageArtifactError,
    verify_resolved_dependency_closure,
)
from native_coverage_cargo_artifact_dependency_support import CargoCoverageDependencyFixture


class CargoCoverageArtifactClosureTest(CargoCoverageDependencyFixture):
    def test_resolved_closure_binds_lock_edges_and_compiler_artifacts(self) -> None:
        metadata, events, lock = self._resolved_fixture(self.root / "positive")
        result = verify_resolved_dependency_closure(
            metadata=metadata, events=events, lockfile=lock, package=self.package,
            version=self.version, manifest=self.manifest,
        )
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0][0:2], ("dep", "1.0.0"))

    def test_resolved_closure_uses_artifact_features_and_rejects_missing_artifact(self) -> None:
        metadata, events, lock = self._resolved_fixture(
            self.root / "feature-drift", dependency_features=["declared"],
            artifact_dependency_features=["changed"],
        )
        changed = verify_resolved_dependency_closure(
            metadata=metadata, events=events, lockfile=lock, package=self.package,
            version=self.version, manifest=self.manifest,
        )
        metadata, events, lock = self._resolved_fixture(
            self.root / "feature-baseline", dependency_features=["declared"],
            artifact_dependency_features=["declared"],
        )
        baseline = verify_resolved_dependency_closure(
            metadata=metadata, events=events, lockfile=lock, package=self.package,
            version=self.version, manifest=self.manifest,
        )
        self.assertNotEqual(changed, baseline)

    def test_resolved_closure_fingerprint_rejects_dependency_checksum_drift(self) -> None:
        owner_metadata, owner_events, owner_lock = self._resolved_fixture(self.root / "checksum-owner")
        external_metadata, external_events, external_lock = self._resolved_fixture(self.root / "checksum-external")
        external_lock.write_text(external_lock.read_text().replace('checksum = "' + "a" * 64,
                                                                    'checksum = "' + "b" * 64),
                                 encoding="utf8")
        owner = verify_resolved_dependency_closure(
            metadata=owner_metadata, events=owner_events, lockfile=owner_lock,
            package=self.package, version=self.version, manifest=self.manifest,
        )
        external = verify_resolved_dependency_closure(
            metadata=external_metadata, events=external_events, lockfile=external_lock,
            package=self.package, version=self.version, manifest=self.manifest,
        )
        self.assertNotEqual(owner, external)

    def test_dev_only_edges_are_not_part_of_production_closure(self) -> None:
        metadata, events, lock = self._resolved_fixture(self.root / "dev-only", dev_only=True)
        result = verify_resolved_dependency_closure(
            metadata=metadata, events=events, lockfile=lock, package=self.package,
            version=self.version, manifest=self.manifest,
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0][0:2], (self.package, self.version))

    def test_compiler_target_kind_changes_the_closure_fingerprint(self) -> None:
        metadata, events, lock = self._resolved_fixture(self.root / "library-target")
        library = verify_resolved_dependency_closure(
            metadata=metadata, events=events, lockfile=lock, package=self.package,
            version=self.version, manifest=self.manifest,
        )
        metadata, events, lock = self._resolved_fixture(
            self.root / "proc-macro-target", artifact_dependency_kind="proc-macro"
        )
        proc_macro = verify_resolved_dependency_closure(
            metadata=metadata, events=events, lockfile=lock, package=self.package,
            version=self.version, manifest=self.manifest,
        )
        self.assertNotEqual(library, proc_macro)

    def test_lockfile_digest_binds_exact_consumer_bytes(self) -> None:
        metadata, events, lock = self._resolved_fixture(self.root / "consumer", registry=True)
        digest = hashlib.sha256(lock.read_bytes()).hexdigest()
        arguments = {
            "metadata": metadata, "events": events, "lockfile": lock, "package": self.package,
            "version": self.version, "manifest": self.manifest, "lock_sha256": digest,
        }
        verify_resolved_dependency_closure(**arguments)
        with lock.open("a", encoding="utf-8") as stream:
            stream.write("\n# changed after source verification\n")
        with self.assertRaisesRegex(CargoCoverageArtifactError, "differs from the verified source lock"):
            verify_resolved_dependency_closure(**arguments)
