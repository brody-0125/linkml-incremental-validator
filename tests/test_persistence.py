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


def test_checkpoint_replay_keeps_state_unpublished_on_error():
    from copy import deepcopy
    from types import SimpleNamespace

    from linkml_incremental_validator import Policy, compile_schema
    from linkml_incremental_validator.journal import Checkpoints, digest
    from linkml_incremental_validator.local import MappingSource
    from linkml_incremental_validator.operations import Ledger, presence
    from linkml_incremental_validator import Session
    from pathlib import Path
    import pytest

    e = Path(__file__).resolve().parents[1] / "examples"
    b = compile_schema(e / "cold-chain.yaml", rules=e / "cold-rules.yaml")
    rows = {"StorageProfile": [dict(id="p", min_c=0, max_c=8)],
            "Reading": [dict(id="r", profile="p", temperature=5)]}
    source = MappingSource(b, rows)
    ledger = Ledger(Policy("audit"), b)
    m = SimpleNamespace(source=source, ledger=ledger, revision=0, cursor=None, _session=None)

    class Memory:
        def __init__(self):
            self.rows = []

        def append(self, stream, record):
            self.rows.append(deepcopy(record))

        def records(self, stream):
            return deepcopy(self.rows)

    sink = Memory()
    cp = Checkpoints(sink, "x", 2, m)
    s = Session(b, rows)
    cp.save(m, s, ledger.evaluate(s.report(), presence(s)), None, 0)
    m.revision = 1
    cp.save(m, s, ledger.evaluate(s.report(), presence(s)), [], 1)
    m.revision = 2
    ops = [{"class": "Reading", "upsert": dict(id="r", profile="p", temperature=9)}]
    s.apply(ops, expected_revision=0)
    cp.save(m, s, ledger.evaluate(s.report(), presence(s)), ops, 2)
    expected = deepcopy(sink.rows)
    m.revision = 0
    cp.restore(m)
    assert (m.revision, m.cursor, m._session.snapshot()) == (3, 2, s.snapshot())
    assert m.ledger.active
    live = m._session, m.ledger, m.revision, m.cursor, cp.last
    sink.rows[-1]["report_hash"] = "corrupt"
    with pytest.raises(ValueError, match="validation replay mismatch"):
        cp.restore(m)
    assert live == (m._session, m.ledger, m.revision, m.cursor, cp.last)
    sink.rows = deepcopy(expected)
    # A torn last append is rejected by the hash chain, not treated as empty.
    sink.rows[-1]["previous"] = "torn"
    with pytest.raises(ValueError, match="discontinuity"):
        cp.restore(m)
    sink.rows = deepcopy(expected[:1])
    sink.rows[0].pop("snapshot")
    with pytest.raises(ValueError, match="checkpoint missing"):
        cp.restore(m)
    sink.rows = deepcopy(expected[:2])  # no latest delta: valid older head
    cp.restore(m)
    assert (m.revision, m.cursor, cp.last) == (2, 1, digest(sink.rows[-1]))
