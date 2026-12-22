import pytest
import yaml
from linkml.validator.validation_context import ValidationContext
from linkml_runtime.utils.schemaview import SchemaView

from linkml_incremental_validator import PatchSession, compile_schema, flatten, validate


OPERATORS = {
    "any_of": [{"equals_string": "alpha"}, {"equals_string": "gamma"}],
    "all_of": [{"pattern": "^[a-z]+$"}, {"pattern": "^a"}],
    "exactly_one_of": [{"equals_string": "alpha"}, {"equals_string": "gamma"}],
    "none_of": [{"equals_string": "beta"}],
}
CATALOG = {"Contact": [{"id": "alpha"}, {"id": "beta"}]}
GOOD = {"id": "D", "contact": "alpha", "control": "alpha"}


def schema(operator, inherited=False, **slot_flags):
    clauses = {operator: OPERATORS[operator]}
    attrs = {
        "id": {"identifier": True, "range": "string"},
        "contact": {"range": "Contact", **clauses, **slot_flags},
        "control": {"range": "string", **clauses},
    }
    classes = {
        "Document": {"attributes": attrs},
        "Contact": {"attributes": {"id": {"identifier": True, "range": "string"}}},
    }
    if inherited:
        classes["Base"] = classes["Document"]
        classes["Document"] = {"is_a": "Base"}
    return SchemaView(yaml.safe_dump({
        "id": "https://example.org/contact-check",
        "name": "contact-check",
        "prefixes": {"linkml": "https://w3id.org/linkml/"},
        "imports": ["linkml:types"],
        "classes": classes,
    }))


@pytest.mark.parametrize("operator", list(OPERATORS))
@pytest.mark.parametrize("inherited", [False, True])
def test_reference_id_and_scalar_boolean_slots_agree_with_pinned_validator(operator, inherited):
    view = schema(operator, inherited=inherited)
    oracle = ValidationContext(view.schema, "Document").json_schema_validator(
        closed=True, include_range_class_descendants=True
    )
    bundle = compile_schema(view, "Document")
    def report(doc):
        return validate(bundle, flatten(bundle, doc, CATALOG))

    assert oracle.is_valid(GOOD) and report(GOOD)["conforms"]
    assert oracle.is_valid({"id": "D", "control": "alpha"})
    assert report({"id": "D", "control": "alpha"})["conforms"]

    # Both IDs exist, so a rejected beta must be the field predicate, not a dangling ID.
    # For optional class IDs use the pinned generated schema's explicit-null behavior.
    for field, value in (("contact", "beta"), ("control", "beta"), ("contact", None)):
        document = GOOD | {field: value}
        assert not oracle.is_valid(document)
        full = report(document)
        assert not full["conforms"]
        assert not any(result["code"] == "REFERENCE" for result in full["results"])
        for mode in ("full", "incremental"):
            patched = PatchSession(bundle, GOOD, catalog=CATALOG, mode=mode).apply(
                [{"op": "replace", "path": "/" + field, "value": value}],
                expected_revision=0,
            )
            assert patched["stats"]["strategy"] == mode
            assert patched["report"] == full


@pytest.mark.parametrize("flags", [{"inlined": True}, {"multivalued": True}])
def test_unsupported_boolean_reference_shapes_fail_closed(flags):
    with pytest.raises(
        ValueError, match=r"Unsupported boolean expression on class-reference slot Document\.contact"
    ):
        compile_schema(schema("none_of", **flags), "Document")
