import json
import math
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from itertools import islice
from typing import Any

MAX_CONTRACT_DEPTH = 64


@dataclass(frozen=True)
class DriftIssue:
    code: str
    path: str
    expected: str | int | None = None
    actual: str | int | None = None


def compare_contract(
    expected_schema: dict,
    actual_payload: Any,
    strict: bool = False,
    *,
    limit: int | None = None,
) -> list[DriftIssue]:
    """Compare a stored contract descriptor with a JSON value in traversal order."""
    issues = iter_contract_issues(expected_schema, actual_payload, strict)
    return list(issues if limit is None else islice(issues, limit))


def iter_contract_issues(
    expected_schema: dict, actual_payload: Any, strict: bool = False
) -> Iterator[DriftIssue]:
    return _compare(expected_schema, actual_payload, strict, "", 0)


def json_type(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    if isinstance(value, float) and math.isfinite(value):
        return "integer" if value.is_integer() else "number"
    if isinstance(value, Decimal) and value.is_finite():
        return "integer" if value == value.to_integral_value() else "number"
    return "non_json"


def _pointer(path: str, key: str) -> str:
    return f"{path}/{key.replace('~', '~0').replace('/', '~1')}"


def _compare(
    schema: dict, value: Any, strict: bool, path: str, depth: int
) -> Iterator[DriftIssue]:
    if depth > MAX_CONTRACT_DEPTH:
        raise ValueError("Contract nesting exceeds the supported depth")

    expected = schema["type"]
    if value is None:
        if not schema.get("nullable", False):
            yield DriftIssue("nullability_violation", path, expected, "null")
        return

    actual = json_type(value)
    if actual != expected and (expected, actual) != ("number", "integer"):
        yield DriftIssue("type_mismatch", path, expected, actual)
        return

    if expected == "object":
        properties = schema["properties"]
        required = set(schema.get("required", ()))
        keys = properties.keys() | value.keys() if strict else properties.keys()
        for key in sorted(keys):
            child_path = _pointer(path, key)
            if key not in properties:
                yield DriftIssue("unexpected_key", child_path)
            elif key in value:
                yield from _compare(
                    properties[key], value[key], strict, child_path, depth + 1
                )
            elif key in required:
                yield DriftIssue("missing_required", child_path)
    elif expected == "array":
        for index, item in enumerate(value):
            yield from _compare(
                schema["items"], item, strict, f"{path}/{index}", depth + 1
            )


def _unique_object(pairs: list[tuple[str, Any]]) -> dict:
    obj: dict = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate JSON object key")
        # These keys cannot be persisted as JSONB drift paths.
        if "\x00" in key:
            raise ValueError("JSON object key contains a null character")
        key.encode("utf-8")
        obj[key] = value
    return obj


def _reject_constant(value: str) -> Any:
    raise ValueError(f"Invalid JSON constant: {value}")


def decode_payload(body: bytearray) -> Any:
    payload = json.loads(
        body,
        object_pairs_hook=_unique_object,
        parse_constant=_reject_constant,
        parse_float=Decimal,
        parse_int=Decimal,
    )
    _check_depth(payload, 0)
    return payload


def _check_depth(value: Any, depth: int) -> None:
    if depth > MAX_CONTRACT_DEPTH:
        raise ValueError("Response JSON exceeds the supported nesting depth")
    if isinstance(value, dict):
        value = value.values()
    elif not isinstance(value, list):
        return
    for child in value:
        _check_depth(child, depth + 1)
