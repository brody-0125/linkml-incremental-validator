import pytest
from jsonpatch import JsonPatchTestFailed

from linkml_incremental_validator import (
    Gate, PatchSession, Session, compile_schema, measure_rule_work, validate,
)


@pytest.fixture
def guarded(tmp_path):
    schema = tmp_path / "inventory.yaml"
    schema.write_text("""
id: https://example.org/inventory
name: inventory
imports: [linkml:types]
classes:
  Snapshot:
    tree_root: true
    attributes:
      Item: {range: Item, multivalued: true, inlined_as_list: true}
  Item:
    attributes:
      id: {identifier: true, range: string}
      active: {range: boolean}
      stock: {range: integer}
""")
    rules = tmp_path / "rules.yaml"
    rules.write_text("""
rules:
- id: stock
  target: Item
  when:
    eq: [{path: active}, {value: true}]
  assert:
    ge: [{path: stock}, {value: 0}]
  message: Negative stock
""")
    return compile_schema(schema, rules=rules), {
        "Item": [dict(id=str(i), active=flag, stock=1)
                 for i, flag in enumerate([True, False, True])]
    }


@pytest.mark.parametrize("mode", ["incremental", "full"])
def test_cost_for_guarded_patch(guarded, mode):
    bundle, rows = guarded
    with measure_rule_work() as baseline:
        gate = Gate(PatchSession(bundle, rows, mode=mode))
    full = dict(ruleVisits=3, predicateChecks=3, ruleBodies=2)
    assert baseline == full
    with measure_rule_work() as oracle:
        assert gate.baseline["report"] == validate(bundle, rows)
    assert oracle == full
    noop = gate.preview([], expected_revision=0)
    assert noop["stats"]["ruleVisits"] == 0
    assert noop["cost"]["total"]["ruleVisits"] == 0
    result = gate.submit(
        [dict(op="replace", path="/Item/1/stock", value=-1)], expected_revision=0
    )
    assert result["committed"]
    assert result["cost"]["phases"]["candidateInitialization"]["ruleVisits"] == 0
    assert result["cost"]["phases"]["candidateEvaluation"] == (
        dict(ruleVisits=1, predicateChecks=1, ruleBodies=0)
        if mode == "incremental" else full
    )
    result = gate.submit(
        [dict(op="replace", path="/Item/0/stock", value=-1)], expected_revision=1
    )
    assert not result["committed"]
    assert gate.revision == 1 and gate.snapshot()["Item"][0]["stock"] == 1


def test_warm_shadow_cost(guarded):
    bundle, rows = guarded
    gate = Gate(Session(bundle, rows))
    invalid = [{"class": "Item", "upsert": dict(rows["Item"][0], stock=-1)}]
    first = gate.preview(invalid, expected_revision=0)
    second = gate.submit(invalid, expected_revision=0)
    assert not first["committed"] and not second["committed"]
    assert first["cost"]["phases"]["candidateInitialization"]["ruleVisits"] == 3
    assert second["cost"]["phases"]["candidateInitialization"]["ruleVisits"] == 0
    assert second["cost"]["phases"]["restoration"]["ruleVisits"] == 1
    assert second["cost"]["total"]["ruleVisits"] == 2
    good = [{"class": "Item", "upsert": dict(rows["Item"][0], stock=2)}]
    assert gate.submit(good, expected_revision=0)["cost"]["phases"]["shadowReplay"]["ruleVisits"] == 1


def test_patch_candidate_isolation(guarded):
    bundle, rows = guarded
    gate = Gate(PatchSession(bundle, rows, mode="incremental"))
    bad = [dict(op="replace", path="/Item/0/stock", value=-1)]
    for operation in (gate.preview, gate.submit, gate.submit):
        denied = operation(bad, expected_revision=0)
        assert denied["action"] == "reject" and not denied["committed"]
        assert denied["cost"]["total"]["ruleVisits"] == 1
        assert gate.snapshot() == rows and gate.revision == 0
    with pytest.raises(JsonPatchTestFailed):
        gate.submit(
            [dict(op="replace", path="/Item/0/stock", value=6),
             dict(op="test", path="/Item/0/stock", value="not-equal")],
            expected_revision=0,
        )
    assert gate.snapshot() == rows and gate.revision == 0
    structural = [dict(op="remove", path="/Item/2")]
    accepted = gate.submit(structural, expected_revision=0)
    assert accepted["committed"] and accepted["stats"]["strategy"] == "full"
    assert accepted["report"] == validate(bundle, gate.snapshot())
    assert gate.revision == 1
    with pytest.raises(ValueError, match="stale revision"):
        gate.submit([], expected_revision=0)
    good = gate.submit(
        [dict(op="replace", path="/Item/0/stock", value=3)], expected_revision=1
    )
    assert good["committed"] and good["cost"]["total"]["ruleVisits"] == 1
    assert good["report"] == validate(bundle, gate.snapshot())


@pytest.mark.parametrize("patch", [True, False])
def test_independent_forks(guarded, patch):
    bundle, rows = guarded
    parent = PatchSession(bundle, rows, mode="incremental") if patch else Session(bundle, rows)

    def edit(session, expected_revision, stock):
        ops = (
            [dict(op="replace", path="/Item/0/stock", value=stock)]
            if patch else [dict(**{"class": "Item"}, upsert=dict(rows["Item"][0], stock=stock))]
        )
        return session.apply(ops, expected_revision=expected_revision)

    edit(parent, 0, 2)
    with measure_rule_work() as setup:
        first, second = parent.fork(), parent.fork()
    assert setup["ruleVisits"] == 0
    assert first.rev == second.rev == parent.rev == 1
    assert first.snapshot() == second.snapshot() == parent.snapshot()
    bad = edit(first, 1, -1)
    good = edit(second, 1, 4)
    assert not bad["report"]["conforms"] and good["report"]["conforms"]
    assert parent.snapshot()["Item"][0]["stock"] == 2
    assert first.snapshot()["Item"][0]["stock"] == -1
    assert second.snapshot()["Item"][0]["stock"] == 4
    edit(parent, 1, 8)
    with pytest.raises(ValueError, match="stale revision"):
        edit(parent, 1, 4)
    assert parent.snapshot()["Item"][0]["stock"] == 8
    assert second.snapshot()["Item"][0]["stock"] == 4
