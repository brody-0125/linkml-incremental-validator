import json
from copy import deepcopy

import pytest
import yaml
from linkml.validator.validation_context import ValidationContext
from linkml_runtime.utils.schemaview import SchemaView

from linkml_incremental_validator import PatchSession, compile_schema


def schema(**attributes):
    return {
        "id": "https://example.org/alias",
        "name": "alias",
        "prefixes": {"linkml": "https://w3id.org/linkml/"},
        "imports": ["linkml:types"],
        "classes": {
            "Doc": {"attributes": {"items": {
                "range": "Item", "multivalued": True, "inlined_as_list": True,
            }}},
            "Item": {"attributes": {"id": {"identifier": True, "range": "string"}, **attributes}},
        },
    }


def compile_doc(raw, rules=None):
    view = SchemaView(yaml.safe_dump(raw))
    return json.loads(json.dumps(compile_schema(view, "Doc", rules)))


@pytest.mark.parametrize("mode", ["full", "incremental"])
@pytest.mark.parametrize("skip_missing", [True, False])
@pytest.mark.parametrize("aliased", [True, False])
def test_unique_alias_and_missing_keys(mode, skip_missing, aliased):
    name = "product_code" if aliased else "sku"
    raw = schema(sku={"range": "string", **({"alias": name} if aliased else {})})
    raw["classes"]["Item"]["unique_keys"] = {
        "by_sku": {"unique_key_slots": ["sku"], "consider_nulls_inequal": skip_missing}
    }
    bundle = compile_doc(raw)
    doc = {"items": [{"id": "1", name: "A"}, {"id": "2", name: "B"}]}
    session = PatchSession(bundle, doc, mode=mode)
    assert session.report()["conforms"]
    for i, (value, valid) in enumerate([("A", False), ("C", True)]):
        result = session.apply(
            [{"op": "replace", "path": "/items/1/" + name, "value": value}],
            expected_revision=i,
        )
        assert result["stats"]["strategy"] == mode
        assert result["report"]["conforms"] is valid
        assert {f["code"] for f in result["report"]["results"]} == (
            set() if valid else {"NATIVE-0001"}
        )
    assert session.snapshot()["items"][1] == {"id": "2", name: "C"}
    assert doc["items"][1][name] == "B"
    missing = {"items": [{"id": "1"}, {"id": "2"}]}
    assert PatchSession(bundle, missing, mode=mode).report()["conforms"] is skip_missing


def test_aliased_flat_collection_and_identifier():
    raw = schema()
    raw["classes"]["Doc"]["attributes"]["items"]["alias"] = "rows"
    raw["classes"]["Item"]["attributes"]["id"]["alias"] = "node_id"
    bundle = compile_doc(raw)
    assert "document" not in bundle
    doc = {"rows": [{"node_id": "a"}]}
    session = PatchSession(bundle, doc, mode="incremental")
    assert session.report()["conforms"]
    assert session.locations == {"/rows/0": ("Item", "a")}
    assert not PatchSession(bundle, {"rows": [{"id": "a"}]}).report()["conforms"]


@pytest.mark.parametrize("path", ["items.sku", "rows.product_code"])
def test_aliased_inline_map_and_rule_paths(path):
    raw = schema(sku={"range": "string", "alias": "product_code"})
    raw["classes"]["Doc"]["attributes"]["items"].update(
        alias="rows", inlined=True, inlined_as_list=False,
    )
    raw["classes"]["Item"]["attributes"]["id"]["alias"] = "node_id"
    rules = {"rules": [{
        "id": "CODE", "target": "Doc", "message": "No product code",
        "field": path, "assert": {"required_key": path},
    }]}
    original = deepcopy(rules)
    bundle = compile_doc(raw, rules)
    assert rules == original
    doc = {"rows": {"a/b~": {"product_code": "sku"}}}
    session = PatchSession(bundle, doc, mode="incremental")
    assert session.report()["conforms"]
    assert session.locations["/rows/a~1b~0"] == ("Item", "a/b~")
    result = session.apply(
        [{"op": "remove", "path": "/rows/a~1b~0/product_code"}], expected_revision=0
    )
    assert result["stats"]["strategy"] == "incremental"
    assert [(f["code"], f["path"]) for f in result["report"]["results"]] == [
        ("CODE", "rows.product_code")
    ]
    assert session.snapshot() == {"rows": {"a/b~": {}}}


def test_native_condition_and_custom_literal_are_distinct():
    raw = schema(sku={"range": "string", "alias": "product_code"})
    raw["classes"]["Item"]["rules"] = [
        {"postconditions": {"slot_conditions": {"sku": {"required": True}}}}
    ]
    bundle = compile_doc(raw, {"rules": [{
        "id": "LITERAL", "target": "Item", "message": "Expected sku",
        "assert": {"eq": [{"path": "sku"}, {"value": "sku"}]},
    }]})
    assert PatchSession(bundle, {"items": [{"id": "1", "product_code": "sku"}]}).report()["conforms"]
    findings = PatchSession(bundle, {"items": [{"id": "1"}]}).report()["results"]
    assert {f["code"] for f in findings} == {"NATIVE-0001", "LITERAL"}


@pytest.mark.parametrize("alias", ["product_code", "sku", "__liv_path", "bad.path"])
def test_reject_unrepresentable_or_ambiguous_alias(alias):
    raw = schema(sku={"range": "string", "alias": "product_code"},
                 other={"range": "string", "alias": alias})
    with pytest.raises(ValueError, match="Item"):
        compile_doc(raw)


def test_shared_rule_operand_binds_in_the_target_class_and_follows_references():
    raw = schema(sku={"range": "string", "alias": "product_code"})
    raw["classes"]["Doc"]["attributes"]["orders"] = {
        "range": "Order", "multivalued": True, "inlined_as_list": True,
    }
    raw["classes"]["Order"] = {"attributes": {
        "id": {"range": "string", "identifier": True},
        "sku": {"range": "string", "alias": "ordered_code"},
        "product": {"range": "Item", "alias": "item_ref"},
    }}
    shared = {"exists": "sku"}
    rules = {"rules": [
        {"id": cls, "target": cls, "message": "Missing code", "assert": shared}
        for cls in ("Item", "Order")
    ] + [{
        "id": "MATCH", "target": "Order", "message": "Code mismatch",
        "assert": {"eq": [{"path": "sku"}, {"path": "product.sku"}]},
    }]}
    bundle = compile_doc(raw, rules)
    session = PatchSession(bundle, {
        "items": [{"id": "a", "product_code": "A"}],
        "orders": [{"id": "b", "ordered_code": "A", "item_ref": "a"}],
    }, mode="incremental")
    assert session.report()["conforms"]
    result = session.apply(
        [{"op": "replace", "path": "/items/0/product_code", "value": "B"}],
        expected_revision=0,
    )
    assert result["stats"]["strategy"] == "incremental"
    assert [(f["code"], f["focus"]) for f in result["report"]["results"]] == [
        ("MATCH", "Order/b")
    ]
    assert shared == {"exists": "sku"}


@pytest.mark.parametrize("alias", ["unique-id", "unique  id", "unique,id", "$schema"])
def test_identifier_uses_the_generated_property(alias):
    raw = schema()
    raw["classes"]["Item"]["attributes"]["id"]["alias"] = alias
    view = SchemaView(yaml.safe_dump(raw))
    validator = ValidationContext(view.schema, "Item").json_schema_validator(
        closed=True, include_range_class_descendants=True
    )
    name, = validator.schema["properties"]
    assert validator.is_valid({name: "a"})
    bundle = compile_doc(raw)
    assert bundle["model"]["Item"]["id"] == name
    assert PatchSession(bundle, {"items": [{name: "a"}]}).report()["conforms"]
    if alias != name:
        assert not PatchSession(bundle, {"items": [{alias: "a"}]}).report()["conforms"]


@pytest.mark.parametrize("mode", ["full", "incremental"])
def test_normalized_collection_and_inherited_key(mode):
    raw = schema()
    classes = raw["classes"]
    classes["Doc"]["attributes"]["items"].update(alias="order-items", required=True)
    classes["Base"] = {"attributes": {"sku": {"range": "string", "alias": "product code"}}}
    classes["Item"].update(is_a="Base", unique_keys={"by_sku": {"unique_key_slots": ["sku"]}})
    bundle = compile_doc(raw)
    data = {"order_items": [{"id": "1", "product_code": "A"}, {"id": "2", "product_code": "B"}]}
    session = PatchSession(bundle, data, mode=mode)
    assert session.report()["conforms"]
    for i, value in enumerate(["A", "C"]):
        result = session.apply(
            [{"op": "replace", "path": "/order_items/1/product_code", "value": value}],
            expected_revision=i,
        )
        assert result["stats"]["strategy"] == mode
        assert result["report"]["conforms"] == (value == "C")
    assert session.snapshot()["order_items"][1]["product_code"] == "C"


def test_normalization_cannot_merge_distinct_slots():
    raw = schema(a={"alias": "item-id"}, b={"alias": "item id"})
    with pytest.raises(ValueError, match="Ambiguous serialized field Item.item_id"):
        compile_doc(raw)
