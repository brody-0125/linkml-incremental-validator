import json

import pytest
import yaml
from linkml.validator.validation_context import ValidationContext
from linkml_runtime.utils.schemaview import SchemaView

from linkml_incremental_validator import (
    PatchSession,
    Session,
    rule_impact,
    compile_schema,
    flatten,
    validate,
)


def schema(tmp_path, definition):
    path = tmp_path / "countries.yaml"
    path.write_text(yaml.safe_dump({
        "id": "https://example.org/countries",
        "name": "countries",
        "prefixes": {"linkml": "https://w3id.org/linkml/", "obo": "http://purl.obolibrary.org/obo/"},
        "imports": ["linkml:types"],
        "classes": {"Record": {"attributes": {
            "id": {"identifier": True, "range": "string"},
            "country": {"range": "Jurisdiction"},
            "status": {"range": "string"},
        }}},
        "enums": {
            "Closed": {"permissible_values": {"IE": {}, "KR": {}}},
            "Jurisdiction": definition,
        },
    }), encoding="utf-8")
    return path


def rules(value, *, condition=False):
    comparison = {"eq": [{"path": "country"}, {"value": value}]}
    rule = {"id": "country.check", "target": "Record", "message": "Unexpected country"}
    if condition:
        rule["when"] = comparison
        rule["assert"] = {"eq": [{"path": "status"}, {"value": "accepted"}]}
    else:
        rule["assert"] = comparison
    return {"version": "1", "rules": [rule]}


OPEN = {"description": "open codes"}
DYNAMIC = {"reachable_from": {"source_ontology": "obo:envo", "source_nodes": ["ENVO:00000428"]}}
CLOSED = {"permissible_values": {"IE": {}, "KR": {}}}


@pytest.mark.parametrize("definition", [OPEN, DYNAMIC], ids=["open", "dynamic"])
@pytest.mark.parametrize("condition", [False, True], ids=["assertion", "condition"])
def test_non_enumerated_rule_literals(tmp_path, definition, condition):
    path = schema(tmp_path, definition)
    view = SchemaView(str(path))
    oracle = ValidationContext(view.schema, "Record").json_schema_validator(
        closed=True, include_range_class_descendants=True
    )
    value = "IE"
    good = {"id": "r", "country": value if not condition else "KR", "status": "pending"}
    bad = {**good, "country": "KR" if not condition else value}
    assert oracle.is_valid(good) and oracle.is_valid(bad)
    rule = rules(value, condition=condition)
    bundle = compile_schema(path, "Record", rule)
    assert validate(bundle, flatten(bundle, good))["conforms"]
    expected = validate(bundle, flatten(bundle, bad))
    assert not expected["conforms"]
    for strategy in ("full", "incremental"):
        patch = [{"op": "replace", "path": "/country", "value": bad["country"]}]
        result = PatchSession(bundle, good, mode=strategy).apply(patch, expected_revision=0)
        assert result["report"] == expected
    # Round-trip the public bundle without reinterpreting its literal constraints.
    restored = json.loads(json.dumps(bundle))
    assert validate(restored, flatten(restored, bad)) == expected


@pytest.mark.parametrize("definition", [OPEN, DYNAMIC, CLOSED])
def test_non_string_enum_literal_rejected(tmp_path, definition):
    path = schema(tmp_path, definition)
    with pytest.raises(ValueError, match="invalid literal"):
        compile_schema(path, "Record", rules(42))


def test_explicit_enum_membership_preserved(tmp_path):
    path = schema(tmp_path, CLOSED)
    with pytest.raises(ValueError, match="invalid literal"):
        compile_schema(path, "Record", rules("XX"))
    bundle = compile_schema(path, "Record", rules("IE"))
    good = {"id": "r", "country": "IE"}
    bad = {**good, "country": "KR"}
    assert validate(bundle, flatten(bundle, good))["conforms"]
    assert not validate(bundle, flatten(bundle, bad))["conforms"]
    structural = compile_schema(path, "Record")
    assert not validate(structural, flatten(structural, {**good, "country": "XX"}))["conforms"]


@pytest.mark.parametrize("definition", [
    {"inherits": ["Closed"]},
    {"inherits": ["Closed"], "minus": [{"permissible_values": {"KR": {}}}]},
])
def test_static_composition_not_treated_as_open(tmp_path, definition):
    path = schema(tmp_path, definition)
    with pytest.raises(ValueError, match="invalid literal"):
        compile_schema(path, "Record", rules("XX"))


def test_rule_impact_for_recompiled_open_enum(tmp_path):
    path = schema(tmp_path, OPEN)
    initial = compile_schema(path, "Record")
    candidate = compile_schema(path, "Record", rules("IE"))
    data = flatten(initial, {"id": "r", "country": "KR"})
    session = Session(initial, data)
    impact = rule_impact(session, candidate)
    assert impact["added"] == ["country.check"]
    assert len(impact["introduced"]) == 1
    assert session.report()["conforms"]


def test_store_reads_open_enum_bundle(tmp_path):
    store = pytest.importorskip("linkml_store")
    from linkml_incremental_validator.store import StoreSource

    path = schema(tmp_path, OPEN)
    bundle = compile_schema(path, "Record", rules("IE"))
    db = store.Client().attach_database(
        "duckdb:///:memory:", schema_view=SchemaView(str(path))
    )
    rows = [{"id": "a", "country": "IE"}, {"id": "b", "country": "KR"}]
    db.get_collection("Record").insert(rows)
    source = StoreSource(db, bundle)
    assert source.fetch("Record", ["a", "b"]) == {row["id"]: row for row in rows}
    result = validate(bundle, source.snapshot())
    assert not result["conforms"]
    assert [(r["code"], r["focus"]) for r in result["results"]] == [
        ("country.check", "Record/b")
    ]
