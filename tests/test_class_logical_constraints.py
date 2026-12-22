import pytest
import yaml
from linkml.validator import Validator
from linkml_runtime.utils.schemaview import SchemaView

from linkml_incremental_validator import (
    IncrementalValidationPlugin,
    PatchSession,
    compile_schema,
)


def schema(classes):
    return yaml.safe_dump(
        {
            "id": "https://example.org/class-logic",
            "name": "class-logic",
            "prefixes": {"linkml": "https://w3id.org/linkml/"},
            "imports": ["linkml:types"],
            "classes": classes,
        }
    )


def item():
    return {
        "attributes": {
            "id": {"range": "string", "identifier": True},
            "code": {"range": "string"},
            "name": {"range": "string"},
        }
    }


def either(*fields):
    return [{"slot_conditions": {name: {"required": True}}} for name in fields]


@pytest.mark.parametrize("operator", ["all_of", "any_of", "exactly_one_of", "none_of"])
def test_reject_top_level_class_expressions(operator):
    view = SchemaView(schema({"Thing": {**item(), operator: either("code", "name")}}))
    with pytest.raises(ValueError, match=rf"class-level LinkML expression Thing\.{operator}"):
        compile_schema(view, "Thing")


@pytest.mark.parametrize("relationship", [{"is_a": "Base"}, {"mixins": ["Base"]}])
def test_reject_inherited_class_expression(relationship):
    view = SchemaView(
        schema(
            {
                "Base": {**item(), "any_of": either("code", "name")},
                "Thing": relationship,
            }
        )
    )
    with pytest.raises(ValueError, match=r"Base\.any_of .*compiling Thing"):
        compile_schema(view, "Thing")


def test_reject_flat_root_before_projecting_it_away():
    classes = {"Item": item(), "Alternate": item(), "Spare": item()}
    classes["Snapshot"] = {
        "attributes": {
            name: {"range": target, "multivalued": True, "inlined_as_list": True}
            for name, target in (("items", "Item"), ("alternates", "Alternate"), ("spares", "Spare"))
        },
        "any_of": either("items", "alternates"),
    }
    with pytest.raises(ValueError, match=r"Snapshot\.any_of"):
        compile_schema(SchemaView(schema(classes)))

    # Without the unsupported expression the same shape is a flat document;
    # a neutral collection keeps the document nonempty after the patch.
    del classes["Snapshot"]["any_of"]
    bundle = compile_schema(SchemaView(schema(classes)))
    assert "document" not in bundle and "Snapshot" not in bundle["model"]
    data = {"items": [{"id": "i"}], "spares": [{"id": "s"}]}
    for strategy in ("full", "incremental"):
        report = PatchSession(bundle, data, mode=strategy).apply(
            [{"op": "remove", "path": "/items"}], expected_revision=0
        )["report"]
        assert report["conforms"]


@pytest.mark.parametrize("strategy", ["full", "incremental"])
def test_plugin_cannot_validate_after_removing_only_qualifying_value(tmp_path, strategy):
    path = tmp_path / "schema.yaml"
    path.write_text(schema({"Thing": {**item(), "any_of": either("code", "name")}}))
    plugin = IncrementalValidationPlugin(
        mode="patch", base={"id": "a", "code": "A"}, strategy=strategy
    )
    with pytest.raises(ValueError, match=r"Thing\.any_of"):
        Validator(str(path), validation_plugins=[plugin]).validate(
            {"revision": 0, "patch": [{"op": "remove", "path": "/code"}]}, "Thing"
        )


def test_unrelated_classes_are_not_compiled_and_native_absence_is_preserved():
    absent = {
        "postconditions": {
            "slot_conditions": {
                key: {"value_presence": "ABSENT"} for key in ("code", "name")
            }
        }
    }
    view = SchemaView(
        schema(
            {
                "Thing": {**item(), "rules": [absent]},
                "Unrelated": {**item(), "any_of": either("code", "name")},
            }
        )
    )
    bundle = compile_schema(view, "Thing")
    outcomes = []
    for mode in ("full", "incremental"):
        session = PatchSession(bundle, {"id": "a", "code": "A"}, mode=mode)
        assert not session.report()["conforms"]
        outcomes.append(
            session.apply([{"op": "remove", "path": "/code"}], expected_revision=0)["report"]
        )
    assert outcomes[0] == outcomes[1]
    assert outcomes[0]["conforms"]
