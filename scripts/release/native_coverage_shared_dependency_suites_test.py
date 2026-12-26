from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from native_coverage_dependency_pair import Collection
from native_coverage_shared_dependency import _suite_binaries
from native_coverage_shared_dependency_fixture import CRATES_IO, binding, metadata_for, nextest_archive
from native_nextest_coverage_commands import OWNER_PACKAGES


class SuiteBinaryTests(unittest.TestCase):
    def fixture(self, *, recorded_mode: str = "both", duplicate_events: bool = False,
                include_bridge: bool = False
                ) -> tuple[Collection, Path, dict[str, object]]:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name).resolve()
        workspace = root / "workspace"
        svg_manifest = workspace / "svg" / "Cargo.toml"
        html_manifest = workspace / "html" / "Cargo.toml"
        svg_manifest.parent.mkdir(parents=True)
        html_manifest.parent.mkdir(parents=True)
        bridge_manifest = workspace / "bridge" / "Cargo.toml"
        if include_bridge:
            bridge_manifest.parent.mkdir(parents=True)
        svg_manifest.write_text("[package]\nname='katana-svg-engine'\n", encoding="utf-8")
        html_manifest.write_text("[package]\nname='katana-render-html'\n", encoding="utf-8")
        (workspace / "registry").mkdir()
        target = workspace / "target" / "debug" / "deps"
        target.mkdir(parents=True)
        svg_binary = target / "svg-tests"
        html_binary = target / "html-tests"
        svg_binary.write_bytes(b"svg test binary")
        html_binary.write_bytes(b"html test binary")
        svg_binary.chmod(0o755)
        html_binary.chmod(0o755)
        bridge_binary = target / "bridge-tests"
        if include_bridge:
            bridge_binary.write_bytes(b"bridge test binary")
            bridge_binary.chmod(0o755)
        external_binary = target / "external-tests"
        external_binary.write_bytes(b"external test binary")
        external_binary.chmod(0o755)
        svg_id = "path+file:///workspace/svg#katana-svg-engine@0.4.26"
        html_id = "path+file:///workspace/html#katana-render-html@0.4.26"
        bridge_id = "registry+https://github.com/rust-lang/crates.io-index#katana-diagram-bridge@0.1.0"
        local_bridge_id = "path+file:///workspace/bridge#katana-diagram-bridge@0.1.0"
        metadata = metadata_for(workspace, svg_manifest, html_manifest, svg_id, html_id, bridge_id,
                                CRATES_IO, svg_binary, html_binary,
                                local_bridge_manifest=bridge_manifest if include_bridge else None,
                                local_bridge_id=local_bridge_id if include_bridge else None,
                                bridge_binary=bridge_binary if include_bridge else None)
        metadata_path = root / "cargo-metadata.json"
        metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
        default_events = [(svg_id, str(svg_binary)), (html_id, str(html_binary))]
        if include_bridge:
            default_events.append((local_bridge_id, str(bridge_binary)))
        if duplicate_events:
            default_events.append((html_id, str(svg_binary)))
        event_path = root / "cargo-events.jsonl"
        event_path.write_text("".join(json.dumps({"reason": "compiler-artifact", "package_id": package,
                                                   "executable": executable}) + "\n"
                                         for package, executable in default_events), encoding="utf-8")
        run_id = "11111111-1111-1111-1111-111111111111"
        recorded = {
            "both": [("svg-suite", svg_binary), ("html-suite", html_binary)],
            "svg-only": [("svg-suite", svg_binary)],
            "external": [("svg-suite", svg_binary), ("html-suite", external_binary)],
        }[recorded_mode]
        if include_bridge and recorded_mode == "both":
            recorded.append(("bridge-suite", bridge_binary))
        archive = nextest_archive(root, workspace / "target", run_id, recorded)
        collection = Collection(
            cargo_metadata=binding(metadata_path), cargo_events=binding(event_path),
            nextest_archive=binding(archive), nextest_run_id=run_id,
            target_directory=workspace / "target", profiles=(),
        )
        return collection, workspace, metadata

    def test_binds_both_owner_suites_and_shared_svg_graph(self) -> None:
        collection, workspace, metadata = self.fixture()
        nodes = {row["id"]: row for row in metadata["resolve"]["nodes"]}  # type: ignore[index]
        packages = {row["id"]: row for row in metadata["packages"]}  # type: ignore[index]
        bridge_id = next(key for key, row in packages.items() if row["name"] == OWNER_PACKAGES["bridge"])
        html_id = next(key for key, row in packages.items() if row["name"] == OWNER_PACKAGES["html"])
        svg_id = next(key for key, row in packages.items() if row["name"] == OWNER_PACKAGES["svg"])

        def normal_targets(origin: str) -> set[str]:
            return {edge["pkg"] for edge in nodes[origin]["deps"]
                    if any(kind["kind"] is None and kind["target"] is None
                           for kind in edge["dep_kinds"])}

        self.assertEqual(normal_targets(html_id), {svg_id, bridge_id})
        self.assertEqual(normal_targets(bridge_id), {svg_id})
        bins, counts = _suite_binaries(collection, workspace)
        self.assertEqual(set(bins), {OWNER_PACKAGES["svg"], OWNER_PACKAGES["html"]})
        self.assertEqual(counts, {OWNER_PACKAGES["svg"]: 1, OWNER_PACKAGES["html"]: 1})
        self.assertEqual(len(bins[OWNER_PACKAGES["svg"]]), 1)
        self.assertEqual(len(bins[OWNER_PACKAGES["html"]]), 1)

    def test_binds_three_owner_suites_and_local_bridge_graph(self) -> None:
        collection, workspace, _ = self.fixture(include_bridge=True)
        bins, counts = _suite_binaries(collection, workspace, include_bridge=True)
        self.assertEqual(set(bins), {
            OWNER_PACKAGES["svg"], OWNER_PACKAGES["html"], OWNER_PACKAGES["bridge"],
        })
        self.assertEqual(counts, {
            OWNER_PACKAGES["svg"]: 1, OWNER_PACKAGES["html"]: 1, OWNER_PACKAGES["bridge"]: 1,
        })

    def test_rejects_missing_owner_suite(self) -> None:
        collection, workspace, _ = self.fixture(recorded_mode="svg-only")
        with self.assertRaisesRegex(ValueError, "both owner packages"):
            _suite_binaries(collection, workspace)

    def test_rejects_external_recorded_binary(self) -> None:
        collection, workspace, _ = self.fixture(recorded_mode="external")
        with self.assertRaisesRegex(ValueError, "not built from either owner package"):
            _suite_binaries(collection, workspace)

    def test_rejects_duplicate_owner_artifact(self) -> None:
        collection, workspace, _ = self.fixture(duplicate_events=True)
        with self.assertRaisesRegex(ValueError, "multiple owner compiler artifacts"):
            _suite_binaries(collection, workspace)
