from pathlib import Path

import jsonpatch
import pytest
from linkml_incremental_validator import Gate, PatchSession, Session, compile_schema

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
BUNDLE = compile_schema(EXAMPLES / "cold-chain.yaml", rules=EXAMPLES / "cold-rules.yaml")
DOCUMENT = {"readings": []}
REMOVE_LAST = [{"op": "remove", "path": "/readings"}]
RESTORE = [{"op": "add", "path": "/readings", "value": []}]


@pytest.mark.parametrize("mode", ["full", "auto", "incremental"])
def test_empty_flat_document_reports_a_finding_and_can_recover(mode):
    expected = PatchSession(BUNDLE, {}, mode="full").report()
    assert [item["code"] for item in expected["results"]] == ["DOCUMENT"]
    empty = PatchSession(BUNDLE, {}, mode=mode)
    assert empty.report() == expected and empty.rev == 0 and empty.snapshot() == {}

    session = PatchSession(BUNDLE, DOCUMENT, mode=mode)
    candidate = session.apply(REMOVE_LAST, expected_revision=0)
    assert candidate["report"] == expected
    assert candidate["revision"] == session.rev == 1 and session.snapshot() == {}
    recovered = session.apply(RESTORE, expected_revision=1)
    assert recovered["report"]["conforms"]
    assert recovered["revision"] == session.rev == 2 and session.snapshot() == DOCUMENT


@pytest.mark.parametrize("mode", ["full", "auto", "incremental"])
def test_gate_rejects_last_collection_removal_and_failed_patch_is_atomic(mode):
    session = PatchSession(BUNDLE, DOCUMENT, mode=mode)
    with pytest.raises(jsonpatch.JsonPatchConflict):
        session.apply(
            REMOVE_LAST + [{"op": "remove", "path": "/missing"}],
            expected_revision=0,
        )
    assert session.rev == 0 and session.snapshot() == DOCUMENT
    gate = Gate(session)
    for call in (gate.preview, gate.submit):
        result = call(REMOVE_LAST, expected_revision=0)
        assert result["action"] == "reject" and not result["committed"]
        assert [item["code"] for item in result["report"]["results"]] == ["DOCUMENT"]
        assert gate.revision == 0 and gate.snapshot() == DOCUMENT


def test_raw_session_still_rejects_empty_normalized_input():
    with pytest.raises(ValueError, match="expected compiled bundle and class arrays"):
        Session(BUNDLE, {})
