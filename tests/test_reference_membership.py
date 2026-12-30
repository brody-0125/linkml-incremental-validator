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


def schema(tmp_path, operator, *, inlined=True, inherited=False, flat=False,
           scalar=False, constrained=True):
    slot = {"range": "string" if scalar else "Contributor", "multivalued": True}
    if not scalar:
        slot.update(inlined_as_list=True) if inlined else slot.update(inlined=False)
    if constrained:
        slot[operator] = (
            {"range_expression": {"slot_conditions": {"role": {"equals_string": "editor"}}}}
            if inlined and not scalar else {"equals_string": "c1"}
        )
    fields = {"contributors": slot}
    if not flat:
        fields["id"] = {"identifier": True, "range": "string"}
    classes = {
        "Book": {"attributes": fields},
        "Contributor": {"attributes": {
            "id": {"identifier": True, "range": "string"},
            "role": {"range": "string", "required": True},
        }},
        "Unrelated": {"attributes": {"members": {
            "range": "Contributor", "multivalued": True,
            "has_member": {"equals_string": "c1"},
        }}},
    }
    if inherited:
        classes["BaseBook"] = classes["Book"]
        classes["Book"] = {"is_a": "BaseBook"}
    path = tmp_path / "membership.yaml"
    path.write_text(yaml.safe_dump({
        "id": "https://example.org/membership",
        "name": "membership",
        "prefixes": {"linkml": "https://w3id.org/linkml/"},
        "imports": ["linkml:types"],
        "classes": classes,
    }), encoding="utf-8")
    return path


CATALOG = {"Contributor": [{"id": "c1", "role": "editor"}, {"id": "c2", "role": "author"}]}


@pytest.mark.parametrize("operator", ["has_member", "all_members"])
@pytest.mark.parametrize("inlined", [True, False])
@pytest.mark.parametrize("inherited", [False, True])
def test_class_reference_membership_fails_closed(tmp_path, operator, inlined, inherited):
    path = schema(tmp_path, operator, inlined=inlined, inherited=inherited)
    good = {"id": "b", "contributors": [CATALOG["Contributor"][0] if inlined else "c1"]}
    bad = {"id": "b", "contributors": [CATALOG["Contributor"][1] if inlined else "c2"]}
    oracle = ValidationContext(SchemaView(str(path)).schema, "Book").json_schema_validator(
        closed=True, include_range_class_descendants=True
    )
    assert oracle.is_valid(good)
    assert not oracle.is_valid(bad)
    message = rf"Unsupported {operator} on class-reference slot Book\.contributors"
    with pytest.raises(ValueError, match=message):
        compile_schema(path, "Book")
    for structural in ("strict", "official"):
        plugin = IncrementalValidationPlugin(structural=structural)
        with pytest.raises(ValueError, match=message):
            Validator(str(path), validation_plugins=[plugin]).validate(bad, "Book")
    for strategy in ("full", "incremental"):
        plugin = IncrementalValidationPlugin(mode="patch", base=good, strategy=strategy)
        patch = [{"op": "replace", "path": "/contributors/0", "value": bad["contributors"][0]}]
        with pytest.raises(ValueError, match=message):
            Validator(str(path), validation_plugins=[plugin]).validate(
                {"revision": 0, "patch": patch}, "Book"
            )


@pytest.mark.parametrize("operator", ["has_member", "all_members"])
def test_membership_on_flat_root_fails_before_removing_root(tmp_path, operator):
    path = schema(tmp_path, operator, flat=True)
    with pytest.raises(ValueError, match=rf"Unsupported {operator} on class-reference slot Book\.contributors"):
        compile_schema(path, "Book")
    bundle = compile_schema(schema(tmp_path, operator, flat=True, constrained=False), "Book")
    assert "document" not in bundle and "Book" not in bundle["model"]


@pytest.mark.parametrize("operator", ["has_member", "all_members"])
def test_scalar_membership_predicates_remain_enforced(tmp_path, operator):
    path = schema(tmp_path, operator, scalar=True)
    good = {"id": "b", "contributors": ["c1"]}
    bad = {"id": "b", "contributors": ["c2"]}
    oracle = ValidationContext(SchemaView(str(path)).schema, "Book").json_schema_validator(
        closed=True, include_range_class_descendants=True
    )
    bundle = compile_schema(path, "Book")
    assert oracle.is_valid(good) and validate(bundle, flatten(bundle, good))["conforms"]
    expected = validate(bundle, flatten(bundle, bad))
    assert not oracle.is_valid(bad) and not expected["conforms"]
    for mode in ("full", "incremental"):
        output = PatchSession(bundle, good, mode=mode).apply(
            [{"op": "replace", "path": "/contributors/0", "value": "c2"}],
            expected_revision=0,
        )
        assert output["report"] == expected


@pytest.mark.parametrize("inlined", [True, False])
def test_unconstrained_references_and_unrelated_class(tmp_path, inlined):
    bundle = compile_schema(schema(tmp_path, "has_member", inlined=inlined, constrained=False), "Book")
    catalog = None if inlined else CATALOG
    good = {"id": "b", "contributors": [CATALOG["Contributor"][0] if inlined else "c1"]}
    bad = {"id": "b", "contributors": [CATALOG["Contributor"][1] if inlined else "c2"]}
    assert validate(bundle, flatten(bundle, good, catalog))["conforms"]
    expected = validate(bundle, flatten(bundle, bad, catalog))
    assert expected["conforms"]
    for mode in ("full", "incremental"):
        result = PatchSession(bundle, good, catalog=catalog, mode=mode).apply(
            [{"op": "replace", "path": "/contributors/0", "value": bad["contributors"][0]}],
            expected_revision=0,
        )
        assert result["report"] == expected
