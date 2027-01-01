"""Repair mode: an edit may only remove structural defects."""

from collections import Counter
from copy import deepcopy
from itertools import product
from pathlib import Path
import random

import pytest
from linkml_runtime.utils.schemaview import SchemaView

from linkml_incremental_validator import (
    Gate,
    PatchSession,
    Policy,
    Session,
    compile_schema,
    read,
    validate,
)

E = Path(__file__).resolve().parents[1] / "examples"
B = compile_schema(E / "commerce.yaml", rules=E / "rules.yaml")
MODES = ("auto", "full", "incremental")


def sample():
    return read(E / "sample.json")


def gate(doc, mode="auto", **policy):
    return Gate(PatchSession(B, doc, mode=mode), Policy("repair", **policy))


def put(path, value):
    return dict(op="replace", path=path, value=value)


@pytest.mark.parametrize("mode", MODES)
def test_references_exhaustively_match_missing_targets(mode):
    values = [
        list(v) for n in (1, 2, 3) for v in product(("A", "x", "y"), repeat=n)
    ]
    missing = lambda v: Counter(i for i in v if i != "A")
    # One session per base; previews never change it.
    for old in values:
        if not missing(old):
            continue
        doc = sample()
        doc["Warehouse"][0]["products"] = old
        g = gate(doc, mode)
        for new in values:
            out = g.preview([put("/Warehouse/0/products", new)], expected_revision=0)
            was, now = missing(old), missing(new)
            assert (out["action"] == "allow") == (now < was), (old, new)
            assert len(out["repair"]["introduced"]) == (now - was).total()
            assert out["repair"]["remaining"] == now.total()
            assert out["coverage"] == ("partial" if now else "complete")


@pytest.mark.parametrize("mode", MODES)
def test_last_repair_reveals_unattributed_rule_findings(mode):
    doc = sample()
    doc["OrderLine"][0].update(product="gone", price=1)
    doc["Store"][0]["warehouse"] = "gone"
    g = gate(doc, mode)
    first = g.submit([put("/OrderLine/0/product", "A")], expected_revision=0)
    assert first["committed"] and first["coverage"] == "partial"
    assert first["repair"]["unattributed"] == [] and first["assessment"] == "invalid"
    last = g.submit([put("/Store/0/warehouse", "W1")], expected_revision=1)
    assert last["committed"] and last["coverage"] == "complete"
    assert "SHOP-001" in {e["code"] for e in last["repair"]["unattributed"]}
    assert last["repair"]["unattributed"] == last["report"]["results"]
    assert not any(e["code"].startswith("SHOP") for e in first["delta"]["resolved"])
    # A complete dataset is held to no_new_errors from here on.
    worse = g.preview([put("/OrderLine/1/price", 1)], expected_revision=2)
    assert worse["action"] == "reject" and "repair" not in worse
    broken = g.preview([put("/OrderLine/1/product", "gone")], expected_revision=2)
    assert broken["action"] == "reject" and "repair" not in broken
    assert g.preview([put("/OrderLine/1/price", 120)], expected_revision=2)["action"] == "allow"


def test_mandatory_rule_still_blocks_when_it_can_be_evaluated():
    doc = sample()
    doc["OrderLine"][0].update(product="gone", price=1)
    g = gate(doc, always_block=("SHOP-001",))
    fix = put("/OrderLine/0/product", "A")
    assert g.preview([fix], expected_revision=0)["action"] == "reject"
    both = [fix, put("/OrderLine/0/price", 120)]
    assert g.submit(both, expected_revision=0)["committed"]


def test_unrelated_edit_is_rejected_while_rules_are_unevaluated():
    doc = sample()
    doc["OrderLine"][0]["product"] = "gone"
    out = gate(doc).preview([put("/OrderLine/1/price", 200)], expected_revision=0)
    assert out["action"] == "reject" and out["repair"]["fixed"] == 0


def test_repair_does_not_pay_for_a_new_defect():
    doc = sample()
    doc["Warehouse"][0]["products"] = ["x", "y"]
    out = gate(doc).preview(
        [put("/Warehouse/0/products", ["A"]), put("/Store/0/warehouse", "gone")],
        expected_revision=0,
    )
    assert out["action"] == "reject" and out["repair"]["fixed"] == 2
    assert [(e["code"], e["focus"], e["path"], e["message"])
            for e in out["repair"]["introduced"]] == [
        ("REFERENCE", "Store/S", "warehouse", "missing Warehouse/gone")
    ]


def test_deleting_a_referenced_record_is_not_a_repair():
    doc = sample()
    doc["Product"][1]["legacy"] = 1
    out = gate(doc).preview([dict(op="remove", path="/Product/1")], expected_revision=0)
    assert out["repair"]["fixed"] == 1 and out["action"] == "reject"


@pytest.mark.parametrize("mode", MODES)
def test_fields_duplicates_and_types_are_repaired_one_at_a_time(mode):
    doc = sample()
    doc["Product"][0].update(old_a=1, old_b=2)
    doc["Product"] += [dict(doc["Product"][1]), dict(doc["Product"][1])]
    doc["OrderLine"][0]["price"] = -5
    del doc["Store"][0]["region"]
    g = gate(doc, mode)
    steps = [
        dict(op="remove", path="/Product/0/old_a"),
        dict(op="remove", path="/Product/3"),
        dict(op="add", path="/Store/0/region", value="KR"),
        dict(op="remove", path="/Product/2"),
        put("/OrderLine/0/price", 110),
        dict(op="remove", path="/Product/0/old_b"),
    ]
    for i, step in enumerate(steps):
        out = g.submit([step], expected_revision=i)
        assert out["committed"] and out["repair"]["fixed"] == 1, step
        assert out["repair"]["remaining"] == len(steps) - i - 1
    assert out["coverage"] == "complete" and out["assessment"] == "valid"


@pytest.mark.parametrize("mode", MODES)
def test_row_without_identifier_keeps_siblings_repairable(mode):
    doc = sample()
    del doc["OrderLine"][0]["id"]
    doc["Product"][0]["old"] = 1
    g = gate(doc, mode)
    assert g.submit([dict(op="remove", path="/Product/0/old")], expected_revision=0)["committed"]
    out = g.submit([dict(op="add", path="/OrderLine/0/id", value="L1")], expected_revision=1)
    assert out["committed"] and out["assessment"] == "valid"


def test_positions_do_not_matter_without_identifiers():
    bundle = compile_schema(SchemaView("""
id: https://example.org/steps
name: steps
prefixes: {linkml: https://w3id.org/linkml/}
imports: [linkml:types]
default_range: string
classes:
  Step:
    attributes: {size: {range: integer, required: true}}
  Snapshot:
    tree_root: true
    attributes:
      title: {}
      steps: {range: Step, multivalued: true, inlined_as_list: true}
"""))
    doc = {"title": "t", "steps": [{}, {"size": 1}, {"size": "x"}]}
    for mode in MODES:
        g = Gate(PatchSession(bundle, doc, mode=mode), Policy("repair"))
        assert g.submit([dict(op="remove", path="/steps/0")], expected_revision=0)["committed"]
        out = g.preview([dict(op="remove", path="/steps/0")], expected_revision=1)
        assert out["action"] == "reject" and out["repair"]["introduced"] == []
        assert g.submit([put("/steps/1/size", 2)], expected_revision=1)["committed"]


def test_session_backed_gate():
    doc = sample()
    doc["Store"][0]["warehouse"] = "gone"
    doc["OrderLine"][0]["product"] = "gone"
    g = Gate(Session(B, doc), Policy("repair"))
    good = sample()
    for i, (c, row) in enumerate((("Store", good["Store"][0]), ("OrderLine", good["OrderLine"][0]))):
        assert g.submit([{"class": c, "upsert": row}], expected_revision=i)["committed"]
    assert g.snapshot() == good


def test_other_modes_and_baseline_are_unchanged():
    doc = sample()
    doc["Warehouse"][0]["products"] = ["x", "y"]
    fix = [put("/Warehouse/0/products", ["x"])]
    for mode, action in (("strict", "reject"), ("no_new_errors", "reject"), ("audit", "notify")):
        out = Gate(PatchSession(B, doc), Policy(mode)).preview(fix, expected_revision=0)
        assert out["action"] == action and "repair" not in out
    assert gate(doc).baseline_decision(expected_revision=0)["action"] == "reject"


def test_any_order_of_repairs_reaches_a_complete_dataset():
    rng = random.Random(5)
    good = sample()
    good["OrderLine"] += [dict(good["OrderLine"][0], id=f"N{i}", order_id=f"N{i}") for i in range(6)]
    slots = [("OrderLine", i, f) for i in range(8) for f in ("product", "store", "price", "rush")]
    slots += [("Product", i, f) for i in range(2) for f in ("title", "active", "extra")]
    slots += [("Store", 0, "warehouse"), ("Warehouse", 0, "products"), ("Warehouse", 1, "backup")]
    for trial in range(40):
        doc, chosen = deepcopy(good), rng.sample(slots, rng.randint(1, 7))
        for c, i, f in chosen:
            doc[c][i][f] = ["gone"] if f == "products" else "gone" if f != "title" else 7
        g = gate(doc, rng.choice(MODES))
        rng.shuffle(chosen)
        for n, (c, i, f) in enumerate(chosen):
            path = f"/{c}/{i}/{f}"
            op = put(path, good[c][i][f]) if f in good[c][i] else dict(op="remove", path=path)
            out = g.submit([op], expected_revision=n)
            assert out["committed"], (doc, op, out["repair"])
            assert out["report"] == validate(B, g.snapshot())
            assert (out["coverage"] == "complete") == (n == len(chosen) - 1)
        assert g.snapshot() == good
