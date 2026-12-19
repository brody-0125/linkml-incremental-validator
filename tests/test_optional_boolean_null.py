import pytest

from linkml_incremental_validator import PatchSession, compile_schema, flatten, validate


@pytest.mark.parametrize(
    ("operator", "clauses"),
    [
        ("all_of", "[{minimum_value: 2}, {maximum_value: 8}]"),
        ("any_of", "[{maximum_value: 4}, {minimum_value: 8}]"),
        ("exactly_one_of", "[{maximum_value: 4}, {minimum_value: 8}]"),
        ("none_of", "[{equals_number: 6}]"),
    ],
)
@pytest.mark.parametrize("required", [False, True])
def test_boolean_slot_removal_and_null_replacement(tmp_path, operator, clauses, required):
    schema = tmp_path / "boolean-slot.yaml"
    schema.write_text(
        f"""id: https://example.org/boolean-slot
name: boolean-slot
prefixes:
  linkml: https://w3id.org/linkml/
imports: [linkml:types]
classes:
  Thing:
    attributes:
      id: {{identifier: true, range: string}}
      number: {{range: integer, required: {str(required).lower()}, {operator}: {clauses}}}
""",
        encoding="utf-8",
    )
    bundle = compile_schema(schema, "Thing")
    original = {"id": "a", "number": 4}
    assert validate(bundle, flatten(bundle, original))["conforms"]

    invalid = 9 if operator == "all_of" else 6
    cases = (
        ({"op": "remove"}, {"id": "a"}, not required),
        ({"op": "replace", "value": None}, {**original, "number": None}, False),
        ({"op": "replace", "value": invalid}, {**original, "number": invalid}, False),
    )
    for operation, record, conforms in cases:
        full = validate(bundle, flatten(bundle, record))
        patch = PatchSession(bundle, original, mode="incremental").apply(
            [{**operation, "path": "/number"}], expected_revision=0
        )
        assert patch["stats"]["strategy"] == "incremental"
        assert patch["report"] == full
        assert full["conforms"] is conforms
