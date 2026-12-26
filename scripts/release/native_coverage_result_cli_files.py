"""Bounded JSON input and fresh manifest file operations for the coverage CLI."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import native_coverage_result as coverage_result


def _read_json(path: Path, label: str) -> object:
    try:
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
            raise coverage_result.CoverageResultError(f"{label} must be a regular non-symlink file")
        return json.loads(path.read_bytes())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise coverage_result.CoverageResultError(f"{label} is unavailable or invalid JSON") from error


def _fresh_output(root: Path, requested: Path) -> Path:
    output = requested if requested.is_absolute() else root / requested
    try:
        relative = output.relative_to(root)
    except ValueError as error:
        raise coverage_result.CoverageResultError("new manifest must be written under repository tmp") from error
    if not relative.parts or relative.parts[0] != "tmp" or ".." in relative.parts:
        raise coverage_result.CoverageResultError("new manifest must be written under repository tmp")
    cursor = root
    for part in relative.parts[:-1]:
        cursor /= part
        try:
            mode = cursor.lstat().st_mode
        except OSError as error:
            raise coverage_result.CoverageResultError("manifest output parent must already exist") from error
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise coverage_result.CoverageResultError("manifest output parent must be a real directory")
    if output.exists() or output.is_symlink():
        raise coverage_result.CoverageResultError("manifest output already exists")
    return output


def _write_fresh(path: Path, value: object) -> None:
    encoded = (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(encoded)
