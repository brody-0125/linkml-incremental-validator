from linkml_incremental_validator.store import StoreJournal, StoreSource, StoreListener
from copy import deepcopy
from test_operations import Memory, B, D, E
from linkml_incremental_validator import (
    Monitor,
    Session,
    Policy,
    Waiver,
    rule_impact,
    Metrics,
)
from linkml_incremental_validator.events import ChangeAdapter
from linkml_runtime.utils.schemaview import SchemaView
import pytest


def test_rule_migration():
    s = Session(B, D)
    new = deepcopy(B)
    new["rules"][1]["assert"] = {"le": [{"path": "temperature"}, {"value": 4}]}
    new["rules"].pop(0)
    result = rule_impact(s, new)
    assert result["modified"] == ["cold.reading.range"]
    assert result["removed"] == ["cold.profile.bounds"]
    assert len(result["introduced"]) == 2 and "StorageProfile.max_c" in result["fields"]
    assert len(rule_impact(Session(new, D), B)["disappeared"]) == 2
    assert s.report()["conforms"]
    with pytest.raises(ValueError):
        rule_impact(s, dict(B, model={}))


@pytest.mark.parametrize("mode", ["strict", "no_new_errors"])
def test_expiry(monkeypatch, mode):
    import linkml_incremental_validator.operations as ops

    monkeypatch.setattr(ops, "time", lambda: 99)
    a = Memory()
    a.d["Reading"][0]["temperature"] = 10
    w = Waiver("cold.reading.range", "Reading/r1", "team", "manual", 100)
    m = Monitor(a, position=lambda: a.n, policy=Policy(mode, waivers=(w,)))
    assert m.baseline["action"] == "allow" and m.baseline["assessment"] == "invalid"
    assert m.baseline["excepted"][0]["reason"] == "manual"
    monkeypatch.setattr(ops, "time", lambda: 100)
    z = m.tick()
    assert (
        z["action"] == "reject"
        and z["delta"]["unchanged"]
        and not z["delta"]["resolved"]
    )
    with pytest.raises(ValueError):
        Monitor(a, policy=Policy(always_block=(w.code,), waivers=(w,)))


def test_outbox_and_metrics():
    a = Memory()
    metrics = Metrics()
    m = Monitor(a, position=lambda: a.n, metrics=metrics)
    adapter = ChangeAdapter(m)
    a.n = 1
    a.d["Reading"][0]["temperature"] = 13
    e = dict(previous=0, position=1, changes={"Reading": ["r1"]})
    assert adapter.deliver(e)["assessment"] == "invalid"
    assert adapter.deliver(e)["action"] == "duplicate"
    assert adapter.deliver(dict(e, previous=2, position=3))["action"] == "hold"
    text = metrics.prometheus()
    assert 'liv_holds_total{operation="refresh",assessment="unknown"} 1' in text
    assert "r1" not in text and "cold.reading" not in text
    assert m.metric_errors == 0


def test_otel():
    meter = pytest.importorskip("opentelemetry.metrics").get_meter("test")
    m = Monitor(Memory(), position=lambda: 0, metrics=Metrics(meter))
    assert m.metric_errors == 0 and m.baseline["assessment"] == "valid"


def test_listener_scope():
    db = (
        pytest.importorskip("linkml_store")
        .Client()
        .attach_database(
            "duckdb:///:memory:", schema_view=SchemaView(str(E / "cold-chain.yaml"))
        )
    )
    for c, rows in D.items():
        db.get_collection(c).insert(rows)
    a = StoreSource(db, B)
    pos = [0]
    adapter = StoreListener(a.watch(position=lambda: pos[0]))
    db.listeners = [adapter.listener]
    db.get_collection("Reading").insert([dict(id="r3", profile="cold", temperature=14)])
    assert adapter.keys["Reading"] == {"r3"}
    pos[0] += 1
    assert adapter.flush(previous=0, position=1)["delta"]["opened"]
    small = a.scoped({"Reading": ["r1"]})
    m = small.watch(position=lambda: pos[0])
    assert m.baseline["scope"] == "reachable" and m.baseline["assessment"] == "valid"
    assert len(m._session.rows) == 2
    with pytest.raises(ValueError):
        small.watch(position=lambda: pos[0], trusted_feed=True)
    with db.engine.begin() as cx:
        cx.exec_driver_sql("UPDATE StorageProfile SET max_c=4")
    pos[0] += 1
    z = m.refresh({"StorageProfile": ["cold"]}, previous=1, position=2)
    assert [x["focus"] for x in z["delta"]["opened"]] == ["Reading/r1"]
    assert (
        a.scoped({"Reading": ["absent"]})
        .watch(position=lambda: pos[0])
        .baseline["action"]
        == "hold"
    )


def test_corruption_and_incompatible():
    db = (
        pytest.importorskip("linkml_store")
        .Client()
        .attach_database("duckdb:///:memory:")
    )
    a = Memory()
    opts = dict(position=lambda: 0, journal=StoreJournal(db), stream="demo")
    Monitor(a, **opts)
    with pytest.raises(ValueError):
        Monitor(a, policy=Policy("strict"), **opts)
    with db.engine.begin() as cx:
        cx.exec_driver_sql("UPDATE liv_journal SET checksum='bad'")
    with pytest.raises(ValueError):
        Monitor(a, **opts)


@pytest.mark.parametrize("after", [False, True])
def test_ambiguous_commit(after):
    class Log:
        writes = []

        def append(self, stream, record):
            if len(self.writes) == 1 and not self.ok:
                if after:
                    self.writes.append(deepcopy(record))
                raise IOError("test")
            self.writes.append(deepcopy(record))

        def records(self, stream):
            return deepcopy(self.writes)

        ok = False

    a = Memory()
    journal = Log()

    def boot():
        return Monitor(a, position=lambda: a.n, journal=journal, stream="test")

    m = boot()
    a.d["Reading"][0]["temperature"] = 12
    assert a.step(m, "Reading", "r1")["assessment"] == "failed"
    assert m.cursor == 0 and m.revision == 1
    assert m.reconcile()["reason"] == "reopen_required"
    journal.ok = True
    m = boot()
    assert len(m.history()) == 2 and m.history()[1]["delta"]["opened"]
