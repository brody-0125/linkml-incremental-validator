from copy import deepcopy
from pathlib import Path

import pytest

from linkml_incremental_validator import Session, compile_schema, diff_snapshots, read

E = Path(__file__).resolve().parents[1] / "examples"
B = compile_schema(E / "commerce.yaml", rules=E / "rules.yaml")


def test_mixed_diff_round_trip_and_noop():
    before = read(E / "sample.json")
    after = deepcopy(before)
    original = after["Product"][0]
    gone = after["Product"].pop()
    original["title"] = "Changed"
    after["Product"].append(dict(original, id="new"))
    changes = diff_snapshots(B, before, after)
    assert changes["added"] == [("Product", "new")]
    assert changes["modified"] == [("Product", original["id"])]
    assert changes["removed"] == [("Product", gone["id"])]
    session = Session(B, before)
    session.apply(changes["operations"], expected_revision=0)
    assert session.snapshot() == after
    assert diff_snapshots(B, after, after)["operations"] == []
    changes["operations"][-1]["upsert"]["title"] = "Not shared"
    assert after["Product"][-1]["title"] == "Changed"


def test_reorder_and_duplicate_identifiers():
    before = read(E / "sample.json")
    after = deepcopy(before)
    after["Product"].reverse()
    assert diff_snapshots(B, before, after)["operations"] is None
    after["Product"].append(after["Product"][0])
    with pytest.raises(ValueError, match="duplicate identifier"):
        diff_snapshots(B, before, after)


def test_identifier_contract_matches_session():
    class DerivedString(str):
        pass

    data = read(E / "sample.json")
    invalid = deepcopy(data)
    invalid["Product"][0]["id"] = DerivedString(invalid["Product"][0]["id"])
    with pytest.raises(ValueError, match="invalid identifier"):
        diff_snapshots(B, data, invalid)
    with pytest.raises(ValueError, match="stable nonempty string ID"):
        Session(B, invalid)
