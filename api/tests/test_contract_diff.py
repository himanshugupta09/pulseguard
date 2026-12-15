import pytest

from app.services.contract_diff import DriftIssue, compare_contract


def test_nested_drift_checks_every_array_item_in_deterministic_order():
    schema = {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string", "nullable": True},
                        "id": {"type": "integer"},
                        "active": {"type": "boolean"},
                    },
                    "required": ["id", "label"],
                },
            }
        },
        "required": ["items"],
    }
    payload = {
        "items": [
            {"label": None, "id": 1},
            {"id": "2", "active": None, "new/field~": 42},
            "not an object",
        ],
        "extra": {"ignore": True},
    }

    assert compare_contract(schema, payload) == [
        DriftIssue("nullability_violation", "/items/1/active", "boolean", "null"),
        DriftIssue("type_mismatch", "/items/1/id", "integer", "string"),
        DriftIssue("missing_required", "/items/1/label"),
        DriftIssue("type_mismatch", "/items/2", "object", "string"),
    ]
    assert compare_contract(schema, payload, strict=True) == [
        DriftIssue("unexpected_key", "/extra"),
        DriftIssue("nullability_violation", "/items/1/active", "boolean", "null"),
        DriftIssue("type_mismatch", "/items/1/id", "integer", "string"),
        DriftIssue("missing_required", "/items/1/label"),
        DriftIssue("unexpected_key", "/items/1/new~1field~0"),
        DriftIssue("type_mismatch", "/items/2", "object", "string"),
    ]
    assert compare_contract(schema, {"items": []}) == []


@pytest.mark.parametrize(
    ("expected", "value", "mismatched_type"),
    [
        ("integer", True, "boolean"),
        ("number", False, "boolean"),
        ("boolean", 1, "integer"),
        ("boolean", True, None),
        ("integer", 2.0, None),
        ("integer", 2.5, "number"),
        ("number", 2, None),
        ("number", 2.5, None),
    ],
)
def test_primitive_json_types(expected, value, mismatched_type):
    issues = compare_contract({"type": expected}, value)
    if mismatched_type is None:
        assert issues == []
    else:
        assert issues == [DriftIssue("type_mismatch", "", expected, mismatched_type)]


def test_root_nullability():
    assert compare_contract({"type": "string", "nullable": True}, None) == []
    assert compare_contract({"type": "string"}, None) == [
        DriftIssue("nullability_violation", "", "string", "null")
    ]
