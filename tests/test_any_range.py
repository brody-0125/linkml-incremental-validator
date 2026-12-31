from copy import deepcopy

import pytest
import yaml
from linkml.validator import Validator
from linkml.validator.plugins import JsonschemaValidationPlugin

from linkml_incremental_validator import (
    IncrementalValidationPlugin,
    PatchSession,
    compile_schema,
    flatten,
    validate,
)


def schema(tmp_path, *, uri="linkml:Any", target="Flexible", extra=None, **flags):
    path = tmp_path / "fields.yaml"
    classes = {
        target: {"class_uri": uri, **(extra or {})},
        "Doc": {"attributes": {"metadata": {"range": target, **flags}}},
    }
    path.write_text(yaml.safe_dump({
        "id": "https://example.org/fields",
        "name": "fields",
        "prefixes": {"linkml": "https://w3id.org/linkml/", "d": "https://example.org/fields/"},
        "default_prefix": "d",
        "imports": ["linkml:types"],
        "classes": classes,
    }))
    return path


@pytest.mark.parametrize("required", [False, True])
def test_any_snapshot_and_patch_follow_pinned_property(tmp_path, required):
    path = schema(tmp_path, required=required)
    bundle = compile_schema(path, "Doc")
    plugins = [
        Validator(str(path), validation_plugins=[p])
        for p in (JsonschemaValidationPlugin(closed=True), IncrementalValidationPlugin(),
                  IncrementalValidationPlugin(structural="official"))
    ]
    base = {"metadata": {}}
    for value in ["hello", 42, False, None, {"foo": 1}, {"nested": [1]}, {}, [1, 2], []]:
        data = {"metadata": value}
        expected = not isinstance(value, list)
        for plugin in plugins:
            assert (not plugin.validate(deepcopy(data), "Doc").results) == expected
        rows = flatten(bundle, data)
        assert set(rows) == {"Doc"}
        assert rows["Doc"][0]["metadata"] == value
        full = validate(bundle, rows)
        assert full["conforms"] is expected
        for mode in ("full", "incremental"):
            session = PatchSession(bundle, base, mode=mode)
            result = session.apply(
                [{"op": "replace", "path": "/metadata", "value": value}], expected_revision=0
            )
            assert result["stats"]["strategy"] == mode
            assert result["report"] == full
            assert session.snapshot() == data
    for plugin in plugins:
        assert bool(plugin.validate({}, "Doc").results) is required
    removed = PatchSession(bundle, base, mode="incremental").apply(
        [{"op": "remove", "path": "/metadata"}], expected_revision=0
    )
    assert removed["report"]["conforms"] is (not required)


def test_any_nested_patch_keeps_the_value_inside_the_parent(tmp_path):
    bundle = compile_schema(schema(tmp_path), "Doc")
    original = {"metadata": {"nested": [1]}}
    session = PatchSession(bundle, original, mode="incremental")
    out = session.apply([{"op": "add", "path": "/metadata/nested/-", "value": 2}], expected_revision=0)
    assert out["stats"]["strategy"] == "full"
    assert out["report"]["conforms"]
    assert session.snapshot() == {"metadata": {"nested": [1, 2]}}
    assert original == {"metadata": {"nested": [1]}}


def test_ordinary_class_named_anyvalue_still_has_an_edge(tmp_path):
    path = schema(tmp_path, target="AnyValue", uri="d:Fixed")
    bundle = compile_schema(path, "Doc")
    assert not validate(bundle, flatten(bundle, {"metadata": {"extra": 1}}))["conforms"]
    with pytest.raises(ValueError, match="expected AnyValue object"):
        flatten(bundle, {"metadata": 42})


def test_any_does_not_hide_a_structured_class_or_become_a_unique_key(tmp_path):
    path = schema(tmp_path, extra={"attributes": {"n": {"range": "integer"}}})
    with pytest.raises(ValueError, match="linkml:Any.*Doc.metadata"):
        compile_schema(path, "Doc")
    rule = {"id": "distinct", "target": "Doc", "unique": ["metadata"], "message": "duplicate"}
    with pytest.raises(ValueError, match="linkml:Any"):
        compile_schema(schema(tmp_path), "Doc", {"rules": [rule]})


def test_explicit_many_keeps_array_items_and_cardinality(tmp_path):
    path = schema(tmp_path, multivalued=True, minimum_cardinality=1)
    bundle = compile_schema(path, "Doc")
    ref = Validator(str(path), validation_plugins=[JsonschemaValidationPlugin(closed=True)])
    for value in [[], [{}], [1, False, "x", {"foo": [2]}], [[1]], "x"]:
        data = {"metadata": value}
        expected = not ref.validate(deepcopy(data), "Doc").results
        assert validate(bundle, flatten(bundle, data))["conforms"] == expected
        result = PatchSession(bundle, {"metadata": [{}]}, mode="incremental").apply(
            [{"op": "replace", "path": "/metadata", "value": value}], expected_revision=0
        )
        assert result["report"]["conforms"] == expected


def test_any_presence_does_not_require_value_comparison(tmp_path):
    rule = {"id": "present", "target": "Doc", "message": "missing",
            "assert": {"required_key": "metadata"}}
    bundle = compile_schema(schema(tmp_path), "Doc", {"rules": [rule]})
    for data in [{}, {"metadata": None}, {"metadata": {"details": [2]}}]:
        assert validate(bundle, flatten(bundle, data))["conforms"] == ("metadata" in data)
    rule["assert"] = {"eq": [{"path": "metadata"}, {"value": "x"}]}
    with pytest.raises(ValueError, match="linkml:Any"):
        compile_schema(schema(tmp_path), "Doc", {"rules": [rule]})


def test_any_list_can_be_counted_but_items_need_not_be_hashable(tmp_path):
    path = schema(tmp_path, multivalued=True)
    rule = {"id": "n", "target": "Doc", "message": "wrong count",
            "assert": {"eq": [{"count": "metadata"}, {"value": 1}]}}
    bundle = compile_schema(path, "Doc", {"rules": [rule]})
    for values in [[], [{}], [{"x": 1}, {"x": 2}]]:
        rows = flatten(bundle, {"metadata": values})
        assert validate(bundle, rows)["conforms"] == (len(values) == 1)
    rule["assert"] = {"distinct": "metadata"}
    with pytest.raises(ValueError, match="linkml:Any"):
        compile_schema(path, "Doc", {"rules": [rule]})
