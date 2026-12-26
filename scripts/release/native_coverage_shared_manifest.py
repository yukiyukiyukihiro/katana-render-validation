from __future__ import annotations

import json
from pathlib import Path
import tomllib
from typing import Any


class SharedWorkspaceError(ValueError):
    """Raised when an owner checkout or generated workspace is not admissible."""


_EXPECTED_PACKAGES = {"svg": "katana-svg-engine", "html": "katana-render-html", "bridge": "katana-diagram-bridge"}
_PROFILE_PACKAGE_SETTINGS = ("harfrust", "read-fonts", "font-types")


def _toml(path: Path, data: bytes) -> dict[str, Any]:
    try:
        value = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise SharedWorkspaceError(f"{path} is not valid TOML") from error
    if not isinstance(value, dict):
        raise SharedWorkspaceError(f"{path} TOML root is invalid")
    return value


def _profile_document(manifests: dict[str, tuple[Path, bytes]]) -> bytes:
    parsed = {name: _toml(path, data) for name, (path, data) in manifests.items()}
    for owner, document in parsed.items():
        package = document.get("package")
        if not isinstance(package, dict) or package.get("name") != _EXPECTED_PACKAGES[owner]:
            raise SharedWorkspaceError("owner package identity differs")
        workspace = document.get("workspace")
        if workspace != {"resolver": "2"}:
            raise SharedWorkspaceError("owner workspace stanza differs")

    profiles = {owner: document.get("profile") for owner, document in parsed.items()}
    if any(not isinstance(value, dict) for value in profiles.values()):
        raise SharedWorkspaceError("owner profile stanza is missing")
    svg_profile = profiles["svg"]
    html_profile = profiles["html"]
    assert isinstance(svg_profile, dict) and isinstance(html_profile, dict)
    if set(svg_profile) != {"dev", "krr-coverage"} or set(html_profile) != {"dev", "krr-coverage"}:
        raise SharedWorkspaceError("owner has an unexpected profile")

    svg_dev = dict(svg_profile["dev"])
    html_dev = dict(html_profile["dev"])
    svg_packages = svg_dev.pop("package", None)
    html_packages = html_dev.pop("package", None)
    if not isinstance(svg_packages, dict) or not isinstance(html_packages, dict):
        raise SharedWorkspaceError("owner dev package profile is missing")
    if svg_packages != html_packages or set(svg_packages) != set(_PROFILE_PACKAGE_SETTINGS):
        raise SharedWorkspaceError("owner dev package profiles differ")
    if svg_dev != {} or html_dev != {"debug": 1}:
        raise SharedWorkspaceError("owner dev profiles differ beyond the allowed debug setting")
    if svg_profile["krr-coverage"] != html_profile["krr-coverage"]:
        raise SharedWorkspaceError("owner coverage profiles differ")
    bridge_profile = profiles.get("bridge")
    if bridge_profile is not None:
        if not isinstance(bridge_profile, dict) or set(bridge_profile) != {"dev", "krr-coverage"}:
            raise SharedWorkspaceError("bridge has an unexpected profile")
        bridge_dev = dict(bridge_profile["dev"])
        bridge_packages = bridge_dev.pop("package", None)
        if bridge_dev != {} or bridge_packages != svg_packages:
            raise SharedWorkspaceError("bridge dev profile differs from the owner profile")
        if bridge_profile["krr-coverage"] != svg_profile["krr-coverage"]:
            raise SharedWorkspaceError("bridge coverage profile differs")
    coverage = svg_profile["krr-coverage"]
    if not isinstance(coverage, dict) or coverage != {"inherits": "dev", "debug": 0, "incremental": False}:
        raise SharedWorkspaceError("coverage profile is not the admitted profile")

    def value(value: object) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, int):
            return str(value)
        if isinstance(value, str):
            return json.dumps(value, ensure_ascii=True)
        raise SharedWorkspaceError("profile value is not a deterministic scalar")

    members = ["svg", "html"] + (["bridge"] if "bridge" in manifests else [])
    lines = ["[workspace]", f"members = [{', '.join(json.dumps(member) for member in members)}]", 'resolver = "2"', "", "[profile.dev]"]
    lines.append("debug = 1")
    for package_name in _PROFILE_PACKAGE_SETTINGS:
        settings = svg_packages.get(package_name)
        if not isinstance(settings, dict):
            raise SharedWorkspaceError("owner package profile setting is missing")
        lines.extend(["", f"[profile.dev.package.{package_name}]"])
        for key in sorted(settings):
            lines.append(f"{key} = {value(settings[key])}")
    lines.extend(["", "[profile.krr-coverage]"])
    for key in ("inherits", "debug", "incremental"):
        lines.append(f"{key} = {value(coverage[key])}")
    lines.extend(["", "[patch.crates-io]", 'katana-svg-engine = { path = "svg" }', ""])
    return ("\n".join(lines)).encode("utf-8")


def _strip_workspace_and_profiles(raw: bytes) -> bytes:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise SharedWorkspaceError("Cargo.toml is not UTF-8") from error
    lines = text.splitlines(keepends=True)
    output: list[str] = []
    skip = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[[") and stripped.endswith("]]" ):
            skip = False
        elif stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1].strip()
            skip = section == "workspace" or section == "profile" or section.startswith("profile.")
        if not skip:
            output.append(line)
    stripped_raw = "".join(output).encode("utf-8")
    manifest = Path("Cargo.toml")
    expected = _toml(manifest, raw)
    expected.pop("workspace", None)
    expected.pop("profile", None)
    if _toml(manifest, stripped_raw) != expected:
        raise SharedWorkspaceError("validation workspace changed owner manifest settings")
    return stripped_raw
