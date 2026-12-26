"""公開された依存と計測に使うソースを特定する。"""

from __future__ import annotations

import json
from pathlib import Path
import re
import stat
import tomllib

from native_coverage_dependency_source import CRATES_IO_SOURCE, HEX40, VERSION
from native_nextest_coverage_commands import OWNER_PACKAGES
from native_nextest_dependency_inputs import _canonical_directory
from native_nextest_dependency_tools import _run


SVG_PACKAGE = OWNER_PACKAGES["svg"]
BRIDGE_PACKAGE = OWNER_PACKAGES["bridge"]


def _registry_source(metadata: Path, html_repo: Path, version: str, *, package: str = SVG_PACKAGE) -> Path:
    parsed = json.loads(metadata.read_bytes())
    if not isinstance(parsed, dict) or parsed.get("workspace_root") != str(html_repo):
        raise ValueError("Cargo metadata is outside the HTML workspace")
    packages = parsed.get("packages")
    if not isinstance(packages, list) or any(not isinstance(entry, dict) for entry in packages):
        raise ValueError("Cargo metadata has an invalid package list")
    selected = [entry for entry in packages if entry.get("name") == package]
    if len(selected) != 1:
        raise ValueError(f"HTML must select a single {package} package")
    crate = selected[0]
    if crate.get("source") != CRATES_IO_SOURCE:
        raise ValueError(f"HTML {package} package source is not crates.io")
    if crate.get("version") != version:
        raise ValueError(f"HTML selected a different {package} package version")
    manifest_path = crate.get("manifest_path")
    if not isinstance(manifest_path, str):
        raise ValueError(f"Cargo metadata is missing the {package} manifest path")
    manifest = Path(manifest_path)
    source = _canonical_directory(manifest.parent, "Cargo registry SVG source")
    if manifest.name != "Cargo.toml" or not stat.S_ISREG(manifest.lstat().st_mode):
        raise ValueError(f"Cargo selected a noncanonical {package} manifest")
    return source


def _registry_directory(registry_source: Path, cargo_home: Path, package: str = SVG_PACKAGE) -> tuple[Path, Path]:
    source = _canonical_directory(registry_source, "Cargo registry SVG source")
    home = _canonical_directory(cargo_home, "Cargo home")
    try:
        relative = source.relative_to(home / "registry/src")
    except ValueError as error:
        raise ValueError("SVG source is outside Cargo's registry source directory") from error
    matches = re.fullmatch(rf"{re.escape(package)}-([0-9]+\.[0-9]+\.[0-9]+)", relative.name)
    if len(relative.parts) != 2 or matches is None:
        raise ValueError("SVG source is outside the selected Cargo registry index")
    return home, relative


def _cache_archive(registry_source: Path, cargo_home: Path, package: str = SVG_PACKAGE) -> Path:
    home, relative = _registry_directory(registry_source, cargo_home, package)
    archive = home / "registry/cache" / relative.parent / f"{relative.name}.crate"
    if not archive.is_file() or archive.resolve(strict=True) != archive:
        raise ValueError("SVG archive is missing from the selected Cargo cache or is noncanonical")
    return archive


def _clean_revision(output: Path, stage: str, repo: Path, environment: dict[str, str]) -> str:
    status = _run(output, f"{stage}-status", ["git", "status", "--porcelain=v1", "--untracked-files=normal"],
                  repo, environment)
    if status.stat().st_size:
        raise ValueError(f"{stage} must use a clean checkout")
    revision = _run(output, f"{stage}-revision", ["git", "rev-parse", "--verify", "HEAD"], repo, environment)
    actual = revision.read_text().strip()
    if HEX40.fullmatch(actual) is None:
        raise ValueError(f"{stage} requires a full Git revision")
    return actual


def _owner_version(repo: Path, package_name: str) -> str:
    with (repo / "Cargo.toml").open("rb") as manifest:
        package = tomllib.load(manifest).get("package")
    if not isinstance(package, dict) or package.get("name") != package_name:
        raise ValueError(f"coverage owner does not declare the {package_name} package")
    version = package.get("version")
    if not isinstance(version, str) or VERSION.fullmatch(version) is None:
        raise ValueError(f"{package_name} manifest must declare the exact release version")
    return version


def _host_and_llvm_bin(output: Path, repo: Path, environment: dict[str, str]) -> tuple[str, Path]:
    facts = _run(output, "host-rustc", ["rustc", "-vV"], repo, environment)
    hosts = [line[6:] for line in facts.read_text().splitlines() if line.startswith("host: ")]
    if len(hosts) != 1 or re.fullmatch(r"[A-Za-z0-9_]+(?:-[A-Za-z0-9_]+)+", hosts[0]) is None:
        raise ValueError("Rust compiler did not declare a single host")
    libdir = _run(output, "host-target-libdir", ["rustc", "--print", "target-libdir"], repo, environment)
    path = _canonical_directory(Path(libdir.read_text().strip()), "Rust target library directory")
    if path.parent.name != hosts[0]:
        raise ValueError("LLVM tool directory differs from the Rust host")
    return hosts[0], _canonical_directory(path.parent / "bin", "Rust LLVM tools")
