import pytest
from linkml.validator import Validator

from linkml_incremental_validator import (
    IncrementalValidationPlugin,
    PatchSession,
    compile_schema,
    flatten,
    validate,
)


@pytest.fixture
def schema(tmp_path):
    path = tmp_path / "optional-equality.yaml"
    path.write_text(
        """id: https://example.org/optional-equality
name: optional-equality
prefixes:
  linkml: https://w3id.org/linkml/
imports: [linkml:types]
classes:
  Thing:
    attributes:
      id: {identifier: true, range: string}
      text: {range: string, equals_string: x}
      choice: {range: string, equals_string_in: [x, y]}
      number: {range: integer, equals_number: 2}
      required_text: {range: string, required: true, equals_string: x}
      plain: {range: string}
      present: {range: string, equals_string: x, value_presence: PRESENT}
""",
        encoding="utf-8",
    )
    return path


BASE = {
    "id": "a",
    "text": "x",
    "choice": "y",
    "number": 2,
    "required_text": "x",
    "plain": "ok",
    "present": "x",
}


@pytest.mark.parametrize(
    ("field", "value", "expected", "finding"),
    [
        ("text", None, True, None),
        ("choice", None, True, None),
        ("number", None, True, None),
        ("plain", None, True, None),
        ("required_text", None, False, "TYPE"),
        ("present", None, False, "SCHEMA"),
        ("text", "z", False, "SCHEMA"),
        ("choice", "z", False, "ENUM"),
        ("number", 3, False, "SCHEMA"),
        ("choice", "x", True, None),
    ],
)
def test_optional_equality_snapshot_patch_and_plugin(schema, field, value, expected, finding):
    bundle = compile_schema(schema, "Thing")
    omitted = {"id": "a", "required_text": "x", "present": "x"}
    assert validate(bundle, flatten(bundle, omitted))["conforms"]
    data = {**BASE, field: value}
    full = validate(bundle, flatten(bundle, data))
    patched = PatchSession(bundle, BASE, mode="incremental").apply(
        [{"op": "replace", "path": "/" + field, "value": value}], expected_revision=0
    )
    assert patched["stats"]["strategy"] == "incremental"
    assert patched["report"] == full
    assert full["conforms"] == expected
    if finding is not None:
        assert finding in {f["code"] for f in full["results"]}
    plugin = Validator(str(schema), validation_plugins=[IncrementalValidationPlugin()])
    assert (not plugin.validate(data, "Thing").results) == expected


def test_official_snapshot_defers_to_pinned_linkml(schema):
    plugin = Validator(
        str(schema), validation_plugins=[IncrementalValidationPlugin(structural="official")]
    )
    findings = plugin.validate({**BASE, "text": None}, "Thing").results
    assert [f.type for f in findings] == ["jsonschema validation"]
