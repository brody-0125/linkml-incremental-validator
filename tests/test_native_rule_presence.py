import pytest
import yaml
from linkml.validator.validation_context import ValidationContext
from linkml_runtime.utils.schemaview import SchemaView

from linkml_incremental_validator import PatchSession, compile_schema, flatten, validate


def schema(phase=None, presence=None, required=None, inherited=False):
    attributes = {
        "id": {"identifier": True, "range": "string"},
        "gate": {"range": "string"},
        "probe": {"range": "string"},
    }
    definition = {"attributes": attributes}
    if phase:
        predicate = {}
        if presence:
            predicate["value_presence"] = presence
        if required is not None:
            predicate["required"] = required
        gate = {"required": True, "equals_string": "on"}
        pre, post = (
            ({"gate": gate}, {"probe": predicate})
            if phase == "post"
            else ({"probe": predicate}, {"gate": gate})
        )
        definition["rules"] = [
            {
                "preconditions": {"slot_conditions": pre},
                "postconditions": {"slot_conditions": post},
            }
        ]
    return SchemaView(yaml.safe_dump({
        "id": "https://example.org/presence",
        "name": "presence",
        "prefixes": {"linkml": "https://w3id.org/linkml/"},
        "imports": ["linkml:types"],
        "classes": (
            {"Parent": definition, "Thing": {"is_a": "Parent"}}
            if inherited
            else {"Thing": definition}
        ),
    }))


VARIANTS = [
    (phase, presence, required, False)
    for phase in ("pre", "post")
    for presence in ("ABSENT", "PRESENT")
    for required in (None, True)
] + [("post", None, True, inherited) for inherited in (False, True)]


def assert_snapshot_and_patches(bundle, before, expected):
    for (operation, changed), conforms in zip(
        (
            ({"op": "remove", "path": "/probe"}, {k: v for k, v in before.items() if k != "probe"}),
            ({"op": "replace", "path": "/probe", "value": None}, {**before, "probe": None}),
            ({"op": "replace", "path": "/probe", "value": "new"}, {**before, "probe": "new"}),
        ),
        expected,
        strict=True,
    ):
        full = validate(bundle, flatten(bundle, changed))
        assert full["conforms"] == conforms, changed
        for strategy in ("full", "incremental"):
            result = PatchSession(bundle, before, mode=strategy).apply(
                [operation], expected_revision=0
            )
            assert result["stats"]["strategy"] == strategy
            assert result["report"] == full


@pytest.mark.parametrize("phase,presence,required,inherited", VARIANTS)
def test_native_presence_matches_pinned_json_schema(phase, presence, required, inherited):
    view = schema(phase, presence, required, inherited)
    validator = ValidationContext(view.schema, "Thing").json_schema_validator(
        closed=True, include_range_class_descendants=True
    )
    bundle = compile_schema(view, "Thing")
    before = {"id": "T", "gate": "on" if phase == "post" else "off", "probe": "old"}
    expected = (presence == "ABSENT", presence != "ABSENT", presence != "ABSENT")
    if phase == "pre":
        expected = tuple(not x for x in expected)
    assert tuple(validator.is_valid(doc) for doc in (
        {k: v for k, v in before.items() if k != "probe"},
        {**before, "probe": None},
        {**before, "probe": "new"},
    )) == expected
    assert_snapshot_and_patches(bundle, before, expected)


def test_custom_exists_still_requires_a_value():
    bundle = compile_schema(
        schema(),
        "Thing",
        {
            "version": "1",
            "rules": [{
                "id": "RULE-EXISTS",
                "target": "Thing",
                "message": "Probe needs a value",
                "assert": {"exists": "probe"},
            }],
        },
    )
    assert_snapshot_and_patches(
        bundle, {"id": "T", "gate": "on", "probe": "old"}, (False, False, True)
    )
