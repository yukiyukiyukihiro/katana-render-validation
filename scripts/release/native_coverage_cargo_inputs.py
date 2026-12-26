from __future__ import annotations

import json
from typing import cast

from native_coverage_result import JsonObject


class CargoCoverageArtifactError(ValueError):
    """Raised when the measured Cargo library unit is missing or differs by owner."""


def _object(value: object, label: str) -> JsonObject:
    if not isinstance(value, dict):
        raise CargoCoverageArtifactError(f"invalid {label}")
    return cast(JsonObject, value)


def _unique_fields(pairs: list[tuple[str, object]]) -> JsonObject:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise CargoCoverageArtifactError("Cargo output contains duplicate JSON fields")
    return fields


def _load_object(raw: str, label: str) -> JsonObject:
    try:
        return _object(json.loads(raw, object_pairs_hook=_unique_fields), label)
    except json.JSONDecodeError as error:
        raise CargoCoverageArtifactError(f"invalid {label} JSON") from error
