import pytest
import yaml
from linkml.validator import Validator
from linkml.validator.validation_context import ValidationContext
from linkml_runtime.utils.schemaview import SchemaView

from linkml_incremental_validator import (
    IncrementalValidationPlugin,
    PatchSession,
    compile_schema,
    flatten,
    validate,
)


GOOD = {
    "id": "D",
    "license": {"id": "L", "category": "draft"},
    "license_id": "L",
    "label": None,
}
BAD = {**GOOD, "license": {"id": "L", "category": "retracted"}}
CHANGE = [{"op": "replace", "path": "/license/category", "value": "retracted"}]


def fixture(tmp_path, inherited=False, constrained=True):
    license = {"range": "License", "inlined": True}
    if constrained:
        license["range_expression"] = {
            "none_of": [
                {"slot_conditions": {"category": {"equals_string": "retracted"}}}
            ]
        }
    attributes = {
        "id": {"identifier": True, "range": "string"},
        "license": license,
        "license_id": {"range": "License"},
        "label": {"range": "string", "equals_string": "note"},
    }
    classes = {
        "License": {
            "attributes": {
                "id": {"identifier": True, "range": "string"},
                "category": {"range": "string"},
            }
        },
        "Document": {"attributes": attributes},
    }
    if inherited:
        classes["BaseDocument"] = classes["Document"]
        classes["Document"] = {"is_a": "BaseDocument"}
    path = tmp_path / "license.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "id": "https://example.org/license-state",
                "name": "license-state",
                "prefixes": {"linkml": "https://w3id.org/linkml/"},
                "imports": ["linkml:types"],
                "classes": classes,
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize("inherited", [False, True])
def test_class_reference_range_expression_cannot_be_dropped(tmp_path, inherited):
    path = fixture(tmp_path, inherited=inherited)
    view = SchemaView(str(path))
    official = ValidationContext(view.schema, "Document").json_schema_validator(
        closed=True, include_range_class_descendants=True
    )
    # Omit the unrelated optional equality field in the upstream oracle.
    good, bad = ({k: v for k, v in doc.items() if k != "label"} for doc in (GOOD, BAD))
    assert official.is_valid(good)
    errors = list(official.iter_errors(bad))
    assert [(list(error.path), error.validator) for error in errors] == [(["license"], "not")]

    message = r"Unsupported range_expression on class-reference slot Document\.license"
    with pytest.raises(ValueError, match=message):
        compile_schema(path, "Document")
    for strategy in ("full", "incremental"):
        plugin = IncrementalValidationPlugin(mode="patch", base=good, strategy=strategy)
        with pytest.raises(ValueError, match=message):
            Validator(str(path), validation_plugins=[plugin]).validate(
                {"revision": 0, "patch": CHANGE}, "Document"
            )


def test_ordinary_inline_and_id_references_keep_full_patch_equivalence(tmp_path):
    bundle = compile_schema(fixture(tmp_path, constrained=False), "Document")
    assert validate(bundle, flatten(bundle, GOOD))["conforms"]
    expected = validate(bundle, flatten(bundle, BAD))
    assert expected["conforms"]
    for strategy in ("full", "incremental"):
        output = PatchSession(bundle, GOOD, mode=strategy).apply(
            CHANGE, expected_revision=0
        )
        assert output["stats"]["strategy"] == strategy
        assert output["report"] == expected
