from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from typing import cast

from native_coverage_dependency_llvm import FileBinding, _file_stamp
from native_nextest_coverage_commands import OWNER_PACKAGES

CRATES_IO = "registry+https://github.com/rust-lang/crates.io-index"


def binding(path: Path) -> FileBinding:
    return FileBinding(
        path=path,
        digest=hashlib.sha256(path.read_bytes()).hexdigest(),
        stamp=_file_stamp(path, "fixture"),
    )


def lock_file(path: Path, rows: list[dict[str, str | None]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["version = 3", ""]
    for row in rows:
        lines.extend(["[[package]]"])
        for key in ("name", "version", "source", "checksum"):
            value = row.get(key)
            if value is not None:
                lines.append(f'{key} = {json.dumps(value)}')
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def nextest_archive(root: Path, target: Path, run_id: str, binaries: list[tuple[str, Path]]) -> Path:
    manifest = {
        "format-version": {"major": 1, "minor": 0},
        "run": {
            "run-id": run_id,
            "store-format-version": 2,
            "store-format-minor-version": 1,
            "nextest-version": "0.9.148",
            "started-at": "",
            "last-written-at": "",
            "duration-secs": 0,
            "cli-args": [],
            "build-scope-args": [],
            "env-vars": {},
            "parent-run-id": None,
            "sizes": {},
            "status": {
                "status": "completed",
                "initial-run-count": len(binaries),
                "passed": len(binaries),
                "failed": 0,
                "exit-code": 0,
            },
        },
    }
    suites = {
        suite_id: {
            "binary-id": suite_id,
            "binary-path": str(binary),
            "testcases": {"case": {"filter-match": {"status": "matches"}}},
        }
        for suite_id, binary in binaries
    }
    store = io.BytesIO()
    with zipfile.ZipFile(store, "w") as archive:
        archive.writestr(
            "meta/test-list.json",
            json.dumps({"rust-build-meta": {"target-directory": str(target)}, "rust-suites": suites}),
        )
    archive_path = root / "nextest-recording.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("store.zip", store.getvalue())
    return archive_path


def metadata_for(workspace: Path, svg_manifest: Path, html_manifest: Path, svg_id: str, html_id: str,
                 bridge_id: str, bridge_source: str, svg_binary: Path, html_binary: Path,
                 *, local_bridge_manifest: Path | None = None, local_bridge_id: str | None = None,
                 bridge_binary: Path | None = None) -> dict[str, object]:
    document: dict[str, object] = {
        "workspace_root": str(workspace),
        "packages": [
            {"id": svg_id, "name": OWNER_PACKAGES["svg"], "version": "0.4.26", "source": None,
             "manifest_path": str(svg_manifest)},
            {"id": html_id, "name": OWNER_PACKAGES["html"], "version": "0.4.26", "source": None,
             "manifest_path": str(html_manifest)},
            {"id": bridge_id, "name": OWNER_PACKAGES["bridge"], "version": "0.1.0", "source": bridge_source,
             "manifest_path": str(workspace / "registry" / "Cargo.toml")},
        ],
        "resolve": {
            "nodes": [
                {"id": html_id, "deps": [
                    {"name": "katana-svg-engine", "pkg": svg_id,
                     "dep_kinds": [{"kind": None, "target": None}]},
                    {"name": "katana-diagram-bridge", "pkg": bridge_id,
                     "dep_kinds": [{"kind": None, "target": None}]},
                ]},
                {"id": bridge_id, "deps": [
                    {"name": "katana-svg-engine", "pkg": svg_id,
                     "dep_kinds": [{"kind": None, "target": None}]},
                ]},
                {"id": svg_id, "deps": []},
            ]
        },
        "target": {"svg": str(svg_binary), "html": str(html_binary)},
    }
    if local_bridge_manifest is not None or local_bridge_id is not None or bridge_binary is not None:
        if local_bridge_manifest is None or local_bridge_id is None or bridge_binary is None:
            raise AssertionError("local Bridge fixture is incomplete")
        cast(list[dict[str, object]], document["packages"]).append(
            {"id": local_bridge_id, "name": OWNER_PACKAGES["bridge"], "version": "0.1.0", "source": None,
             "manifest_path": str(local_bridge_manifest)},
        )
        cast(dict[str, object], document["resolve"])["nodes"].append(
            {"id": local_bridge_id, "deps": [
                {"name": "katana-svg-engine", "pkg": svg_id,
                 "dep_kinds": [{"kind": None, "target": None}]},
            ]},
        )
        cast(dict[str, object], document["target"])["bridge"] = str(bridge_binary)
    return document
