import json
from copy import deepcopy

import pytest
import yaml
from linkml.validator import Validator
from linkml.validator.plugins import JsonschemaValidationPlugin
from linkml_runtime import SchemaView

from linkml_incremental_validator import IncrementalValidationPlugin, PatchSession, compile_schema


def schema(tmp_path, policy, *, collection=False):
    path = tmp_path / "extra.yaml"
    bag = {"attributes": {"label": {"range": "string"}}}
    if policy is not None:
        bag["extra_slots"] = policy
    classes = {
        "bag_item": bag,
        "Doc": {"attributes": {"extras": {"range": "bag_item", "inlined": True}}},
    }
    if collection:
        bag["attributes"]["items"] = {
            "range": "Item", "multivalued": True, "inlined_as_list": True
        }
        del bag["attributes"]["label"]
        classes["Item"] = {"attributes": {"id": {"identifier": True, "range": "string"}}}
    path.write_text(yaml.safe_dump({
        "id": "https://example.org/extra",
        "name": "extra",
        "prefixes": {"linkml": "https://w3id.org/linkml/", "d": "https://example.org/extra/"},
        "default_prefix": "d",
        "imports": ["linkml:types"],
        "classes": classes,
    }))
    return path


INTEGER = {"range_expression": {"range": "integer", "minimum_value": 0}}


@pytest.mark.parametrize("nested", [False, True])
def test_typed_extras_keep_the_class_policy_after_cache_reuse(tmp_path, nested):
    path = schema(tmp_path, INTEGER)
    top = "Doc" if nested else "bag_item"
    prefix = "/extras" if nested else ""

    def document(bag):
        return {"extras": bag} if nested else bag

    view = SchemaView(str(path))
    compile_schema(view, "Doc")
    bundle = compile_schema(view, top)
    plugins = [
        Validator(str(path), validation_plugins=[p])
        for p in (IncrementalValidationPlugin(), IncrementalValidationPlugin(structural="official"))
    ]
    for value, expected in [(0, True), (1, True), (None, True), (-1, False),
                            (False, False), (1.5, False), ("s", False)]:
        data = document({"label": "x", "count": value})
        # Use a fresh schema: LinkML 1.12.2 resets the root policy on cache hits.
        reference = Validator(str(path), validation_plugins=[JsonschemaValidationPlugin(closed=True)])
        assert (not reference.validate(deepcopy(data), top).results) == expected
        for v in plugins:
            assert (not v.validate(deepcopy(data), top).results) == expected

    for b in [bundle, json.loads(json.dumps(bundle))]:
        sessions = [PatchSession(b, document({}), mode=mode) for mode in ("full", "incremental")]
        for rev, (op, fields, valid) in enumerate([
            ("add", {"value": 1}, True),
            ("replace", {"value": "1"}, False),
            ("replace", {"value": -1}, False),
            ("replace", {"value": 0}, True),
            ("remove", {}, True),
        ]):
            patch = [{"op": op, "path": prefix + "/a~1b", **fields}]
            results = [s.apply(patch, expected_revision=rev) for s in sessions]
            assert results[0]["report"] == results[1]["report"]
            assert results[0]["report"]["conforms"] is valid
            assert results[1]["stats"]["strategy"] == "incremental"
            expected = document({} if op == "remove" else {"a/b": fields["value"]})
            assert all(s.snapshot() == expected for s in sessions)


@pytest.mark.parametrize("policy, valid", [(None, False), ({"allowed": False}, False), ({"allowed": True}, True)])
def test_boolean_extra_policy_does_not_override_declared_fields(tmp_path, policy, valid):
    bundle = compile_schema(schema(tmp_path, policy), "bag_item")
    assert PatchSession(bundle, {"x": {}}).report()["conforms"] is valid
    assert not PatchSession(bundle, {"label": {}}).report()["conforms"]
    with pytest.raises(ValueError, match="reserved"):
        PatchSession(bundle, {"__liv_path": "#"})


def test_collection_root_cannot_discard_extra_keys(tmp_path):
    path = schema(tmp_path, INTEGER, collection=True)
    bundle = compile_schema(path, "bag_item")
    assert "document" in bundle
    doc = {"items": [{"id": "x"}], "count": 1}
    assert PatchSession(bundle, doc).report()["conforms"]
    assert not PatchSession(bundle, {**doc, "count": "1"}).report()["conforms"]
    closed = compile_schema(schema(tmp_path, None, collection=True), "bag_item")
    assert "document" not in closed


def test_extra_key_pattern_survives_document_normalization(tmp_path):
    path = schema(tmp_path, {"range_expression": {"range": "string", "pattern": "^x"}})
    bundle = compile_schema(path, "Doc")
    assert PatchSession(bundle, {"extras": {"key": "x1"}}).report()["conforms"]
    assert not PatchSession(bundle, {"extras": {"key": "other"}}).report()["conforms"]


def test_dynamic_reference_keys_cannot_be_indexed(tmp_path):
    path = schema(tmp_path, {"range_expression": {"range": "Item"}}, collection=True)
    with pytest.raises(ValueError, match="extra_slots"):
        compile_schema(path, "bag_item")
