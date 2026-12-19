from pathlib import Path

import jsonpatch
import pytest

from linkml_incremental_validator import Gate, PatchSession, Policy, Session, compile_schema

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
BUNDLE = compile_schema(EXAMPLES / "cold-chain.yaml", rules=EXAMPLES / "cold-rules.yaml")
DOC = {
    "profiles": [{"id": "cold", "min_c": 2, "max_c": 8}],
    "readings": [{"id": "r1", "profile": "cold", "temperature": 7}],
}
REMOVE_ID = {"op": "remove", "path": "/readings/0/id"}
UNKNOWN = {"op": "add", "path": "/unmodeled", "value": []}
REPAIR = {"op": "replace", "path": "/readings/0/temperature", "value": 6}


@pytest.mark.parametrize("mode", ["full", "auto", "incremental"])
@pytest.mark.parametrize(("operation", "code"), [
    (REMOVE_ID, "REQUIRED"),
    ({"op": "replace", "path": "/readings/0/id", "value": None}, "TYPE"),
    ({"op": "replace", "path": "/readings/0/id", "value": ""}, "EMPTY_ID"),
    (UNKNOWN, "COLLECTION"),
    ({"op": "add", "path": "/Reading", "value": []}, "COLLECTION"),
    ({"op": "replace", "path": "/readings", "value": {}}, "COLLECTION"),
    ({"op": "replace", "path": "/readings/0", "value": None}, "OBJECT"),
    ({"op": "add", "path": "/readings/-", "value": DOC["readings"][0]}, "DUPLICATE_ID"),
])
def test_invalid_flat_candidates_are_reported_not_admitted(mode, operation, code):
    session = PatchSession(BUNDLE, DOC, mode=mode)
    gate = Gate(session.fork())
    for call in (gate.preview, gate.submit):
        result = call([operation], expected_revision=0)
        assert not result["committed"] and result["action"] == "reject"
        assert result["report"]["stage"] == "structure"
        assert any(item["code"] == code for item in result["report"]["results"])
        assert gate.snapshot() == DOC and gate.revision == 0
    direct = session.apply([operation], expected_revision=0)
    assert direct["report"] == result["report"] and direct["revision"] == 1
    assert gate.submit([REPAIR], expected_revision=0)["committed"]


@pytest.mark.parametrize("policy", ["strict", "no_new_errors", "audit"])
def test_existing_violation_on_a_surviving_row_is_deferred(policy):
    doc = {**DOC, "readings": [{**DOC["readings"][0], "temperature": 10}]}
    gate = Gate(PatchSession(BUNDLE, doc, mode="incremental"), Policy(policy))
    assert gate.baseline["report"]["results"][0]["code"] == "cold.reading.range"
    result = gate.submit([UNKNOWN], expected_revision=0)
    assert result["action"] == ("notify" if policy == "audit" else "reject")
    assert [item["focus"] for item in result["delta"]["deferred"]] == ["Reading/r1"]
    assert not result["delta"]["retired"] and not result["delta"]["resolved"]
    assert not result["committed"] and gate.snapshot() == doc and gate.revision == 0


@pytest.mark.parametrize("mode", ["full", "auto", "incremental"])
@pytest.mark.parametrize(("failure", "error"), [
    ({"op": "remove", "path": "/absent"}, jsonpatch.JsonPatchConflict),
    ({"op": "test", "path": "/readings/0/id", "value": "different"}, jsonpatch.JsonPatchTestFailed),
])
def test_failed_operations_do_not_commit_an_earlier_edit(mode, failure, error):
    gate = Gate(PatchSession(BUNDLE, DOC, mode=mode))
    with pytest.raises(error):
        gate.submit([REPAIR, failure], expected_revision=0)
    assert gate.snapshot() == DOC and gate.revision == 0


def test_unmapped_class_name_is_not_a_flat_collection():
    session = PatchSession(BUNDLE, {"Reading": []}, mode="incremental")
    assert [(item["code"], item["focus"]) for item in session.report()["results"]] == [
        ("COLLECTION", "Reading"),
    ]


def test_raw_session_still_requires_a_row_identifier():
    with pytest.raises(ValueError, match="stable nonempty string ID required"):
        Session(BUNDLE, {"Reading": [{"profile": "cold", "temperature": 7}]})
