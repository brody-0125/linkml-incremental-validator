from linkml_incremental_validator.store import StoreJournal
from test_operations import Memory
from linkml_incremental_validator import Monitor
import pytest


def test_journal(tmp_path):
    db = (
        pytest.importorskip("linkml_store")
        .Client()
        .attach_database("duckdb:///" + str(tmp_path / "state.db"))
    )
    a = Memory()
    journal = StoreJournal(db)

    def load():
        return Monitor(
            a,
            position=lambda: a.n,
            journal=journal,
            stream="cold",
            checkpoint_interval=3,
        )

    m = load()
    assert m.baseline["assessment"] == "valid", m.baseline
    a.d["Reading"][0]["temperature"] = 11
    assert a.step(m, "Reading", "r1")["delta"]["opened"]
    m = load()
    assert m.revision == 2 and m.baseline["assessment"] == "invalid"
    a.d["Reading"][1]["profile"] = "missing"
    assert a.step(m, "Reading", "r2")["delta"]["deferred"]
    m = load()
    a.d["Reading"][1]["profile"] = "cold"
    assert a.step(m, "Reading", "r2")["delta"]["unchanged"]
    a.d["Reading"][0]["temperature"] = 5
    assert a.step(m, "Reading", "r1")["delta"]["resolved"]
    m = load()
    a.d["Reading"][0]["temperature"] = 10
    assert a.step(m, "Reading", "r1")["delta"]["reopened"]
    assert len(m.history()) == 6
