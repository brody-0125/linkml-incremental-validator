from linkml_incremental_validator.store import StoreSource
from pathlib import Path
from copy import deepcopy
import pytest
from linkml_incremental_validator import (
    Gate,
    Policy,
    Monitor,
    Session,
    PatchSession,
    compile_schema,
    read,
)
from linkml_runtime.utils.schemaview import SchemaView

E = Path(__file__).resolve().parents[1] / "examples"
B = compile_schema(E / "cold-chain.yaml", rules=E / "cold-rules.yaml")
P = dict(id="cold", min_c=2, max_c=8)
R = dict(id="r1", profile="cold", temperature=7)
D = {"StorageProfile": [P], "Reading": [R, dict(R, id="r2")]}


def update(**kw):
    return [{"class": "StorageProfile", "upsert": dict(P, **kw)}]


class Memory:
    bundle = B

    def __init__(self):
        self.d = deepcopy(D)
        self.n = 0

    def snapshot(self):
        return deepcopy(self.d)

    def fetch(self, c, ids):
        return {r["id"]: r for r in self.d[c] if r["id"] in ids}

    def step(self, m, c, x):
        self.n += 1
        return m.refresh({c: [x]}, previous=self.n - 1, position=self.n)


@pytest.mark.parametrize("trusted", [True, False])
def test_lifecycle(trusted):
    a = Memory()
    m = Monitor(a, position=lambda: a.n, trusted_feed=trusted)
    assert m.baseline["assessment"] == "valid"
    a.d["StorageProfile"][0]["max_c"] = 5
    v = a.step(m, "StorageProfile", "cold")
    assert len(v["delta"]["opened"]) == 2 and v["action"] == "notify"
    a.d["Reading"][1]["profile"] = "absent"
    z = a.step(m, "Reading", "r2")
    assert len(z["delta"]["deferred"]) == 2 and not z["delta"]["resolved"]
    assert z["coverage"] == "partial"
    a.d["Reading"][1]["profile"] = "cold"
    assert len(a.step(m, "Reading", "r2")["delta"]["unchanged"]) == 2
    a.d["StorageProfile"][0]["max_c"] = 8
    assert len(a.step(m, "StorageProfile", "cold")["delta"]["resolved"]) == 2
    a.d["Reading"][0]["temperature"] = 10
    assert len(a.step(m, "Reading", "r1")["delta"]["reopened"]) == 1
    a.d["Reading"].pop(0)
    r = a.step(m, "Reading", "r1")
    assert len(r["delta"]["retired"]) == 1 and not r["delta"]["resolved"]


def test_gate():
    g = Gate(Session(B, D))
    for call in (g.preview, g.submit):
        v = call(update(max_c=5), expected_revision=0)
        assert not v["committed"] and g.revision == 0 and g.snapshot() == D
        assert len(v["delta"]["opened"]) == 2
    assert not g.preview(update(max_c=9), expected_revision=0)["committed"]
    assert g.submit(update(max_c=9), expected_revision=0)["committed"]
    with pytest.raises(ValueError):
        g.submit(update(max_c=6), expected_revision=0)
    assert g.submit(update(max_c=10), expected_revision=1)["revision"] == 2


def test_policy():
    d = deepcopy(D)
    d["Reading"][0]["temperature"] = 9
    for mode, allowed in [("strict", False), ("no_new_errors", True), ("audit", False)]:
        g = Gate(Session(B, d), Policy(mode))
        assert g.submit(update(min_c=1), expected_revision=0)["committed"] == allowed
        assert not g.submit(update(max_c=4), expected_revision=g.revision)["committed"]
    with pytest.raises(ValueError):
        Policy("typo")


def test_native():
    b = compile_schema(E / "native.yaml")
    row = dict(id="x", kind="new", code="abc", shop="a")
    g = Gate(PatchSession(b, {"purchases": [row]}))
    v = g.submit(
        [dict(op="replace", path="/purchases/0/kind", value="paid")],
        expected_revision=0,
    )
    assert v["action"] == "reject" and g.snapshot() == {"purchases": [row]}


def test_gap_and_outage():
    a = Memory()
    m = Monitor(a, position=lambda: a.n)
    a.n = 2
    assert (
        m.refresh({"Reading": ["r1"]}, previous=1, position=2)["reason"]
        == "position_gap"
    )
    assert (
        m.refresh({"Reading": ["r1"]}, previous=0, position=2)["reason"]
        == "reconcile_required"
    )
    assert m.reconcile()["assessment"] == "valid"
    a.snapshot = lambda: 1 / 0
    z = m.reconcile()
    assert z["assessment"] == "failed" and z["delta"] is None
    assert Monitor(Memory()).baseline["assessment"] == "unknown"
    assert Monitor(Memory()).reconcile(stable_snapshot=True)["assessment"] == "valid"
    assert (
        Monitor(Memory(), position=iter([1, 2]).__next__).baseline["reason"]
        == "unstable_read"
    )


def test_store_missed_event():
    db = (
        pytest.importorskip("linkml_store")
        .Client()
        .attach_database(
            "duckdb:///:memory:", schema_view=SchemaView(str(E / "commerce.yaml"))
        )
    )
    for c, rows in read(E / "sample.json").items():
        db.get_collection(c).insert(rows)
    src = StoreSource(
        db, compile_schema(E / "commerce.yaml", rules=E / "rules.yaml"), page_size=1
    )
    clock = [0]
    m = src.watch(position=lambda: clock[0])
    with db.engine.begin() as cx:
        cx.exec_driver_sql("UPDATE Product SET floor_price=135 WHERE id='A'")
    clock[0] = 1
    v = m.refresh({"OrderLine": ["L1"]}, previous=0, position=1)
    assert (
        v["reason"] == "missing_change"
        and v["action"] == "hold"
        and v["assessment"] == "unknown"
    )
    r = m.reconcile()
    assert r["drift"] == 1 and r["delta"]["opened"][0]["code"] == "SHOP-001"
    assert m.reconcile()["drift"] == 0


def test_mixed_replica():
    import random

    rng = random.Random(12)
    g = Gate(Session(B, D))
    for i in range(300):
        baseline = g.snapshot()
        oracle = Session(B, baseline)
        x = rng.choice(["r1", "r2", "r3"])
        op = {
            "class": "Reading",
            "upsert": dict(R, id=x, temperature=rng.randrange(12)),
        }
        if rng.random() < 0.2 and ("Reading", x) in oracle.rows:
            op = {"class": "Reading", "delete": x}
        expected = oracle.apply([op], expected_revision=0)["report"]
        submit = rng.random() < 0.5
        z = (g.submit if submit else g.preview)([op], expected_revision=g.revision)
        assert z["report"] == expected
        assert g.snapshot() == (
            oracle.snapshot() if submit and expected["conforms"] else baseline
        )


def test_domain_policy():
    d = deepcopy(D)
    d["Reading"][0]["temperature"] = 9
    gate = Gate(
        Session(B, d), Policy("no_new_errors", always_block=("cold.reading.range",))
    )
    assert gate.preview(update(min_c=1), expected_revision=0)["action"] == "reject"
    with pytest.raises(ValueError):
        Gate(Session(B, d), Policy(always_block=("unknown",)))


@pytest.mark.parametrize("mode,expected", [("strict", "reject"), ("no_new_errors", "allow")])
def test_baseline_decision_existing_violation(mode, expected):
    d = deepcopy(D)
    d["Reading"][0]["temperature"] = 9
    g = Gate(Session(B, d), Policy(mode))
    active = deepcopy(g._ledger.active)
    first = g.baseline_decision(expected_revision=0)
    assert first["assessment"] == "invalid" and first["action"] == expected
    assert first["delta"]["unchanged"] and not first["delta"]["opened"]
    assert g._ledger.active == active and g.snapshot() == d and g.revision == 0
    assert g.submit(update(max_c=9), expected_revision=0)["committed"]
    assert g.baseline_decision(expected_revision=1)["assessment"] == "valid"
    with pytest.raises(ValueError, match="stale revision"):
        g.baseline_decision(expected_revision=0)


def test_baseline_decision_tracks_waiver_expiration(monkeypatch):
    from linkml_incremental_validator import Waiver

    d = deepcopy(D)
    d["Reading"][0]["temperature"] = 9
    finding = Session(B, d).report()["results"][0]
    waiver = Waiver(finding["code"], finding["focus"], "reviewer", "temporary", 200.0)
    g = Gate(Session(B, d), Policy(waivers=(waiver,)))
    module = "linkml_incremental_validator.operations.time"
    monkeypatch.setattr(module, lambda: 199)
    assert g.baseline_decision(expected_revision=0)["action"] == "allow"
    monkeypatch.setattr(module, lambda: 201)
    assert g.baseline_decision(expected_revision=0)["action"] == "reject"
    assert g.revision == 0
