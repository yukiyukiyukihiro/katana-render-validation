"""計測元のソースとコンパイラの設定を照合する。"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys

from native_coverage_dependency_llvm import FileBinding, _bound_file
from native_coverage_dependency_source import CRATES_IO_SOURCE
from native_nextest_coverage_commands import OWNER_PACKAGES


PROFILE_PREFIX = "krr-nextest-pair-"
VIRTUAL_SOURCE_ROOT = "/krr/coverage/katana-svg-engine"


class DependencyCollectionError(ValueError):
    """Raised when a paired coverage collection cannot be source-bound."""


def _canonical_directory(path: Path, label: str) -> Path:
    if not path.is_absolute():
        raise DependencyCollectionError(f"{label} must be absolute")
    try:
        metadata = path.lstat()
        resolved = path.resolve(strict=True)
    except OSError as error:
        raise DependencyCollectionError(f"{label} is unavailable") from error
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode) or resolved != path:
        raise DependencyCollectionError(f"{label} must be a canonical physical directory")
    return path


def _remap_flags(environment: dict[str, str], source: Path) -> dict[str, str]:
    """Add exactly one virtual source mapping without changing existing flags."""
    result = dict(environment)
    raw = result.pop("RUSTFLAGS", "")
    encoded = result.get("CARGO_ENCODED_RUSTFLAGS")
    flags = (encoded.split("\x1f") if encoded else []) if encoded is not None else raw.split()
    if any(not flag or flag.startswith("--remap-path-prefix") for flag in flags):
        raise DependencyCollectionError("existing Rust flags conflict with paired coverage remap")
    result["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join((*flags, f"--remap-path-prefix={source}={VIRTUAL_SOURCE_ROOT}"))
    return result


def _reject_shared_target_overrides(environment: dict[str, str], cargo: list[str]) -> None:
    forbidden = {"RUSTC", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "CARGO_BUILD_TARGET"}
    if any(key in environment for key in forbidden) or any(
            key.startswith(("CARGO_BUILD_RUSTC", "CARGO_UNSTABLE_")) for key in environment
    ):
        raise DependencyCollectionError("shared coverage cannot prove the Cargo target compiler")
    if {"CARGO_ALIAS_LLVM_COV", "CARGO_ALIAS_NEXTEST"}.intersection(environment):
        raise DependencyCollectionError("shared coverage cannot prove the Cargo command")
    default_cargo = shutil.which("cargo", path=environment.get("PATH", os.defpath))
    if default_cargo is None or cargo not in (["cargo"], [default_cargo]):
        raise DependencyCollectionError("shared coverage requires the default Cargo command")
    encoded = environment.get("CARGO_ENCODED_RUSTFLAGS", "")
    flags = encoded.split("\x1f") if encoded else []
    if any(flag == "--target" or flag.startswith("--target=") for flag in flags):
        raise DependencyCollectionError("shared coverage cannot prove the Cargo target flags")


def _binding(path: Path, label: str) -> FileBinding:
    try:
        metadata = path.lstat()
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
            raise DependencyCollectionError(f"{label} is not a physical regular file")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        return _bound_file(f"{path}={digest}", label)
    except OSError as error:
        raise DependencyCollectionError(f"{label} cannot be read") from error


def _shared_compiler_configs(repo: Path, environment: dict[str, str]) -> tuple[FileBinding, ...]:
    build_tools = Path(__file__).resolve().parents[1] / "build"
    sys.path.insert(0, str(build_tools))
    try:
        import cargo_capacity_guard as guard
    finally:
        sys.path.remove(str(build_tools))
    if not guard.__file__ or Path(guard.__file__).resolve() != build_tools / "cargo_capacity_guard.py":
        raise DependencyCollectionError("shared Cargo configuration validator origin differs")
    try:
        selection = guard.validate_build_selection(repo, environment, require_default_compiler=True)
    except RuntimeError as error:
        raise DependencyCollectionError(str(error)) from error
    return tuple(_binding(path, "Cargo configuration") for path in selection)


def _verify_cargo_source(metadata: Path, repo: Path, owner: str, source: Path) -> None:
    parsed = json.loads(metadata.read_bytes())
    if not isinstance(parsed, dict) or parsed.get("workspace_root") != str(repo):
        raise DependencyCollectionError("Cargo metadata is outside the admitted workspace")
    packages = parsed.get("packages")
    if not isinstance(packages, list) or any(not isinstance(row, dict) for row in packages):
        raise DependencyCollectionError("Cargo metadata packages are invalid")
    candidates = [row for row in packages if row.get("name") == OWNER_PACKAGES["svg"]]
    expected_source = None if owner == "svg" else CRATES_IO_SOURCE
    if (len(candidates) != 1 or candidates[0].get("source") != expected_source
            or candidates[0].get("manifest_path") != str(source / "Cargo.toml")):
        raise DependencyCollectionError("Cargo selected a different SVG source than the remap")


def _verify_shared_workspace_metadata(
    metadata: Path, repo: Path, svg_source: Path, *, include_bridge: bool = False,
) -> None:
    parsed = json.loads(metadata.read_bytes())
    if not isinstance(parsed, dict) or parsed.get("workspace_root") != str(repo):
        raise DependencyCollectionError("shared Cargo metadata is outside the admitted workspace")
    packages = parsed.get("packages")
    members = parsed.get("workspace_members")
    if (not isinstance(packages, list) or any(not isinstance(row, dict) for row in packages)
            or not isinstance(members, list) or any(not isinstance(item, str) for item in members)):
        raise DependencyCollectionError("shared Cargo workspace metadata is invalid")
    member_ids = set(members)
    rows = [row for row in packages if row.get("id") in member_ids]
    expected = {
        (OWNER_PACKAGES["svg"], str(svg_source / "Cargo.toml")),
        (OWNER_PACKAGES["html"], str(repo / "html" / "Cargo.toml")),
    }
    if include_bridge:
        expected.add((OWNER_PACKAGES["bridge"], str(repo / "bridge" / "Cargo.toml")))
    actual = {(row.get("name"), row.get("manifest_path")) for row in rows}
    expected_count = 3 if include_bridge else 2
    if (len(members) != expected_count or len(member_ids) != expected_count
            or len(rows) != expected_count or actual != expected):
        raise DependencyCollectionError("shared workspace members do not match the admitted owner set")
