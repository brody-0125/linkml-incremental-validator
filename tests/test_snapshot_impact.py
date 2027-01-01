"""Check attribution against oracles that do not use the implementation's indexes."""

from collections import Counter
from copy import deepcopy
from itertools import permutations, product
from pathlib import Path
import subprocess
import sys

import pytest
from linkml.validator import Validator
from linkml_runtime.utils.schemaview import SchemaView

from linkml_incremental_validator import (
    IncrementalValidationPlugin,
    PatchSession,
    compile_schema,
    read,
    snapshot_impact,
)
from linkml_incremental_validator.impact_snapshots import compare

E = Path(__file__).resolve().parents[1] / "examples"
NATIVE = compile_schema(E / "native.yaml")
SHOP = compile_schema(E / "commerce.yaml", rules=E / "rules.yaml")
STEPS = compile_schema(
    SchemaView("""
id: https://example.org/steps
name: steps
prefixes: {linkml: https://w3id.org/linkml/}
imports: [linkml:types]
default_range: string
classes:
  Detail:
    attributes: {size: {range: integer}}
  Step:
    attributes:
      kind: {required: true}
      note: {}
      detail: {range: Detail, inlined: true}
    rules:
    - preconditions: {slot_conditions: {kind: {equals_string: paid}}}
      postconditions: {slot_conditions: {note: {required: true}}}
  Snapshot:
    tree_root: true
    attributes:
      title: {}
      steps: {range: Step, multivalued: true, inlined_as_list: true}
    rules:
    - postconditions: {slot_conditions: {title: {required: true}}}
""")
)


def purchase(i, code):
    return dict(id=i, shop="S", code=code, kind="new")


def ids(findings):
    return [e["focus"].split("/", 1)[1] for e in findings]


def session(bundle, doc):
    return PatchSession(bundle, doc, mode="incremental")


def states(reorder):
    for codes in product((None, "1", "2"), repeat=3):
        rows = [purchase(i, c) for i, c in zip("ABC", codes) if c]
        for order in permutations(rows) if reorder else (rows,):
            state = {r["id"]: r["code"] for r in order}
            yield state, session(NATIVE, {"purchases": list(order)})


def test_unique_attribution_is_exhaustive_for_three_records():
    checked = 0
    targets = list(states(True))
    for old, before in states(False):
        for new, after in targets:
            out = compare(before, after)
            introduced, persisting = ids(out["introduced"]), ids(out["persisting"])
            assert len(introduced) + len(persisting) == len(out["report"]["results"])
            for code in "12":
                members = {i for i, c in new.items() if c == code}
                shared = members & {i for i, c in old.items() if c == code}
                joined = members - shared
                hits = {i for i in introduced if new[i] == code}
                kept = {i for i in persisting if new[i] == code}
                assert hits <= joined and kept <= shared
                if len(members) < 2:
                    assert not hits | kept
                elif shared:
                    assert hits == joined
                else:
                    assert len(hits) == len(joined) - 1
            previous = Counter(ids(before.report()["results"]))
            assert previous == Counter(
                persisting + ids(out["resolved"]) + ids(out["retired"])
            )
            assert all(i not in new for i in ids(out["retired"]))
            checked += 1
    assert checked == 27 * 79


@pytest.mark.parametrize(
    "old,new,expected",
    [
        # B stays flagged under one rule id while its conflict is a new one.
        ({"C": "2", "A": "1", "B": "1"}, {"C": "2", "A": "1", "B": "2"}, ["B"]),
        # B is untouched; the edited C takes over the slot A left behind.
        ({"C": "2", "A": "1", "B": "1"}, {"C": "1", "A": "9", "B": "1"}, ["C"]),
        # A reorder changes which duplicate a plain report names, nothing else.
        ({"A": "1", "B": "1"}, {"B": "1", "A": "1"}, []),
    ],
)
def test_duplicate_conflicts_have_an_identity(old, new, expected):
    doc = lambda d: {"purchases": [purchase(i, c) for i, c in d.items()]}
    assert ids(snapshot_impact(NATIVE, doc(old), doc(new))["introduced"]) == expected


def test_records_without_identifiers_match_by_content():
    kinds = [
        dict(kind="new", detail={"size": 1}),
        dict(kind="paid", detail={"size": 1}),
        dict(kind="paid", detail={"size": 2}),
    ]
    docs = [
        (seq, session(STEPS, {"title": "t", "steps": [kinds[i] for i in seq]}))
        for n in range(4)
        for seq in product(range(3), repeat=n)
    ]
    for old, before in docs:
        for new, after in docs:
            out = compare(before, after)
            fresh = Counter(i for i in new if i) - Counter(i for i in old if i)
            assert len(out["introduced"]) == sum(fresh.values())
            assert len(out["persisting"]) == sum(map(bool, new)) - sum(fresh.values())


def test_document_root_keeps_its_identity():
    before = {"steps": []}
    out = snapshot_impact(STEPS, before, {"steps": [{"kind": "new"}]})
    assert not out["introduced"] and ids(out["persisting"]) == ["#"]


def test_dependent_record_is_attributed_without_an_edit():
    before = read(E / "sample.json")
    after = deepcopy(before)
    after["Product"][0]["floor_price"] = 125
    originals = deepcopy((before, after))
    out = snapshot_impact(SHOP, before, after)
    assert out["changes"] == dict(added=[], modified=[("Product", "A")], removed=[])
    assert [(e["code"], e["focus"], e["origin"]) for e in out["introduced"]] == [
        ("SHOP-001", "OrderLine/L1", "dependency")
    ]
    assert (before, after) == originals
    back = snapshot_impact(SHOP, after, before)
    assert [e["focus"] for e in back["resolved"]] == ["OrderLine/L1"]


def test_removed_record_retires_its_finding():
    before = read(E / "sample.json")
    before["OrderLine"][0]["price"] = 1
    after = deepcopy(before)
    del after["OrderLine"][0]
    out = snapshot_impact(SHOP, before, after)
    assert not out["resolved"] and {e["focus"] for e in out["retired"]} == {"OrderLine/L1"}


@pytest.mark.parametrize("broken", ["before", "after"])
def test_structural_findings_prevent_attribution(broken):
    docs = dict(before=read(E / "sample.json"), after=read(E / "sample.json"))
    docs[broken]["OrderLine"][0]["product"] = "missing"
    out = snapshot_impact(SHOP, **docs)
    assert out["assessment"] == "unknown" and "introduced" not in out
    assert out["conforms"] == (broken == "before")


def run(base, instance, name="commerce", rules="rules.yaml"):
    plugin = IncrementalValidationPlugin(
        mode="compare", base=base, rules=rules and E / rules
    )
    found = Validator(str(E / f"{name}.yaml"), validation_plugins=[plugin])
    return [(e.type, e.severity.value) for e in found.validate(instance, "Snapshot").results]


def test_plugin_never_passes_an_unattributed_error():
    base = read(E / "sample.json")
    base["OrderLine"][0]["product"] = "missing"
    dangling = deepcopy(base)
    assert run(base, dangling) == [("REFERENCE", "ERROR")]
    repaired = read(E / "sample.json")
    assert run(base, repaired) == []
    repaired["OrderLine"][0]["price"] = 1
    assert ("SHOP-001", "ERROR") in run(base, repaired)
    assert run(read(E / "sample.json"), {}) == [("DOCUMENT", "ERROR")]


def test_plugin_requires_one_base_document(tmp_path):
    with pytest.raises(ValueError, match="require a base"):
        IncrementalValidationPlugin(mode="compare")
    path = tmp_path / "two.yaml"
    path.write_text("purchases: []\n---\npurchases: []\n")
    with pytest.raises(ValueError, match="expected one base document"):
        run(path, {"purchases": []}, "native", None)


def cli(*files):
    return subprocess.run(
        [str(Path(sys.executable).with_name("linkml")), "validate", "--config", *files],
        cwd=E, text=True, capture_output=True,
    )


def test_cli_fails_only_for_introduced_findings():
    out = cli("review.yaml", "--include-context", "review-proposed.yaml")
    assert out.returncode == 1, out.stderr
    assert "[ERROR] [review-proposed.yaml/0] cold.reading.range Reading/sensor1" in out.stdout
    assert "[INFO] [review-proposed.yaml/0] cold.reading.range Reading/legacy" in out.stdout
    assert '"origin": "dependency"' in out.stdout
    unchanged = cli("review.yaml", "review-base.yaml")
    assert unchanged.returncode == 0 and "[INFO]" in unchanged.stdout


def test_json_base_loses_nulls_like_the_json_input(tmp_path):
    text = '{"purchases": [{"id": "A", "shop": "S", "code": "1", "kind": "paid", "receipt": null}]}'
    for name in ("base.json", "new.json"):
        (tmp_path / name).write_text(text)
    (tmp_path / "review.yaml").write_text(
        f"schema: {E / 'native.yaml'}\ntarget_class: Snapshot\nplugins:\n"
        "  linkml_incremental_validator.IncrementalValidationPlugin:\n"
        f"    mode: compare\n    base: {tmp_path / 'base.json'}\n"
    )
    out = cli(str(tmp_path / "review.yaml"), str(tmp_path / "new.json"))
    assert out.returncode == 0 and "[INFO]" in out.stdout, out.stdout + out.stderr
