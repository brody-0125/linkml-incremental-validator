import pytest
import yaml
from linkml.validator import Validator
from linkml_runtime.utils.schemaview import SchemaView

from linkml_incremental_validator import (
    IncrementalValidationPlugin,
    PatchSession,
    compile_schema,
    flatten,
    validate,
)


def write_schema(tmp_path, classes):
    path = tmp_path / "expression.yaml"
    path.write_text(yaml.safe_dump({
        "id": "https://example.org/sum",
        "name": "sum",
        "prefixes": {"linkml": "https://w3id.org/linkml/"},
        "imports": ["linkml:types"],
        "classes": classes,
    }), encoding="utf-8")
    return path


def sum_class(**constraint):
    return {"attributes": {
        "a": {"range": "integer"},
        "b": {"range": "integer"},
        "total": {"range": "integer", **constraint},
    }}


GOOD = {"a": 1, "b": 2, "total": 3}


@pytest.mark.parametrize("inherited", [False, True])
def test_reject_expression_before_snapshot_or_patch_validation(tmp_path, inherited):
    base = sum_class(equals_expression="{a} + {b}")
    classes = {"Sum": base}
    if inherited:
        classes = {"BaseSum": base, "Sum": {"is_a": "BaseSum"}}
    path = write_schema(tmp_path, classes)
    assert SchemaView(str(path)).induced_slot("total", "Sum").equals_expression == "{a} + {b}"
    message = r"Unsupported equals_expression on slot Sum\.total"
    with pytest.raises(ValueError, match=message):
        compile_schema(path, "Sum")
    for field, value in (("total", 5), ("a", 4)):
        for structural in ("strict", "official"):
            plugin = IncrementalValidationPlugin(structural=structural)
            with pytest.raises(ValueError, match=message):
                Validator(str(path), validation_plugins=[plugin]).validate(
                    {**GOOD, field: value}, "Sum"
                )
        for strategy in ("full", "incremental"):
            plugin = IncrementalValidationPlugin(mode="patch", base=GOOD, strategy=strategy)
            with pytest.raises(ValueError, match=message):
                Validator(str(path), validation_plugins=[plugin]).validate(
                    {"revision": 0, "patch": [{"op": "replace", "path": "/" + field, "value": value}]},
                    "Sum",
                )


def test_reject_expression_on_flat_root_before_projection(tmp_path):
    classes = {
        "Item": {"attributes": {"id": {"range": "string", "identifier": True}}},
        "Snapshot": {"attributes": {"items": {
            "range": "Item", "multivalued": True, "inlined_as_list": True,
            "equals_expression": "{other_items}",
        }}},
    }
    path = write_schema(tmp_path, classes)
    with pytest.raises(ValueError, match=r"Unsupported equals_expression on slot Snapshot\.items"):
        compile_schema(path, "Snapshot")
    del classes["Snapshot"]["attributes"]["items"]["equals_expression"]
    bundle = compile_schema(write_schema(tmp_path, classes), "Snapshot")
    assert "document" not in bundle and "Snapshot" not in bundle["model"]


def test_supported_literal_equality_and_unrelated_classes(tmp_path):
    path = write_schema(tmp_path, {
        "Sum": sum_class(equals_number=3),
        "Unrelated": sum_class(equals_expression="{a} + {b}"),
    })
    bundle = compile_schema(path, "Sum")
    assert validate(bundle, flatten(bundle, GOOD))["conforms"]
    bad = {**GOOD, "total": 5}
    expected = validate(bundle, flatten(bundle, bad))
    assert not expected["conforms"]
    for strategy in ("full", "incremental"):
        result = PatchSession(bundle, GOOD, mode=strategy).apply(
            [{"op": "replace", "path": "/total", "value": 5}], expected_revision=0
        )
        assert result["stats"]["strategy"] == strategy
        assert result["report"] == expected
