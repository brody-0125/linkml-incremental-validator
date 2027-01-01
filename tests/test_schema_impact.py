"""Adopting a changed schema: names, rule identity and existing data."""

from copy import deepcopy
from pathlib import Path
import random

import pytest
import yaml
from linkml_runtime.utils.schemaview import SchemaView

from linkml_incremental_validator import (
    compile_schema,
    read,
    schema_impact,
    snapshot_impact,
)

E = Path(__file__).resolve().parents[1] / "examples"
TEXT = (E / "native.yaml").read_text()
SHOP = yaml.safe_load((E / "commerce.yaml").read_text())
RULES = yaml.safe_load((E / "rules.yaml").read_text())


def build(schema, rules=None):
    text = schema if isinstance(schema, str) else yaml.safe_dump(schema, sort_keys=False)
    return compile_schema(SchemaView(text), rules=rules)


def edit(old, new, text=TEXT):
    assert old in text
    return text.replace(old, new)


OLD = build(TEXT)
SHOP_B = build(SHOP, RULES)


def row(i, **kw):
    return dict(dict(id=i, shop="S", code=i, kind="new"), **kw)


def doc(*rows):
    return {"purchases": list(rows)}


def codes(findings):
    return [(e["code"], e["focus"]) for e in findings]


def test_optional_field_is_harmless():
    new = build(edit("receipt: {range: string}", "receipt: {range: string}\n      memo: {range: string}"))
    out = schema_impact(OLD, new, doc(row("A"), row("B", kind="paid")))
    assert out["changes"]["fields"]["added"] == [{"field": "Purchase.memo", "required": False}]
    assert out["assessment"] == "compared" and not out["introduced"]
    assert codes(out["persisting"]) == [("NATIVE-0001", "Purchase/B")]


def test_stricter_requirement_names_the_records_that_fail():
    new = build(edit("receipt: {range: string}", "receipt: {range: string, required: true}"))
    data = doc(row("A"), row("B", receipt="r"))
    out = schema_impact(OLD, new, data)
    assert out["changes"]["fields"]["changed"] == [
        {"field": "Purchase.receipt", "required": [False, True]}
    ]
    assert (out["assessment"], out["reason"]) == ("unknown", "structure")
    assert codes(out["structure"]["introduced"]) == [("REQUIRED", "Purchase/A")]
    assert "introduced" not in out
    migrated = doc(row("A", receipt="r"), row("B", receipt="r"))
    assert schema_impact(OLD, new, data, migrated)["assessment"] == "compared"


def shop(**changes):
    schema = deepcopy(SHOP)
    for cls, body in changes.items():
        schema["classes"][cls] = body
    return schema


def test_removed_class_before_and_after_migration():
    schema = deepcopy(SHOP)
    del schema["classes"]["Warehouse"], schema["classes"]["Store"]["attributes"]["warehouse"]
    del schema["classes"]["Snapshot"]["attributes"]["Warehouse"]
    dropped = {"SHOP-002", "SHOP-006", "SHOP-008"}
    rules = dict(RULES, rules=[r for r in RULES["rules"] if r["id"] not in dropped])
    new, data = build(schema, rules), read(E / "sample.json")
    out = schema_impact(SHOP_B, new, data)
    assert out["changes"]["classes"]["removed"] == ["Warehouse"]
    assert out["changes"]["fields"]["removed"] == ["Store.warehouse"]
    assert out["changes"]["collections"]["removed"] == ["Warehouse"]
    assert out["changes"]["rules"]["removed"] == sorted(dropped)
    assert {c for c, _ in codes(out["structure"]["introduced"])} == {"COLLECTION", "UNKNOWN_FIELD"}
    after = deepcopy(data)
    del after["Warehouse"], after["Store"][0]["warehouse"]
    out = schema_impact(SHOP_B, new, data, after)
    assert out["assessment"] == "compared" and out["conforms"]
    assert ("Warehouse", "W1") in out["records"]["removed"]


def test_generated_rule_numbers_are_not_identity():
    # The new key sorts first and takes over NATIVE-0002.
    new = build(edit("    unique_keys:\n", """    unique_keys:
      by_receipt:
        unique_key_slots: [receipt]
        consider_nulls_inequal: true
"""))
    data = doc(row("A", code="x", receipt="r1"), row("B", code="x", receipt="r2"))
    out = schema_impact(OLD, new, data)
    assert codes(out["persisting"]) == [("NATIVE-0003", "Purchase/B")]
    assert not out["introduced"] and not out["resolved"]
    assert out["changes"]["rules"] == dict(added=["NATIVE-0002"], modified=[], removed=[])
    both = doc(row("A", receipt="r"), row("B", receipt="r"))
    out = schema_impact(OLD, new, both)
    assert [(e["code"], e["focus"], e["origin"]) for e in out["introduced"]] == [
        ("NATIVE-0002", "Purchase/B", "rule")
    ]


def test_undeclared_class_rename_is_not_guessed():
    new = build(edit("Purchase", "Order"))
    data = doc(row("A", kind="paid"))
    out = schema_impact(OLD, new, data)
    assert (out["assessment"], out["reason"]) == ("unknown", "identity")
    assert out["untracked"] == dict(before=["Purchase"], after=["Order"])
    assert "structure" not in out and "introduced" not in out
    out = schema_impact(OLD, new, data, renames={"classes": {"Purchase": "Order"}})
    assert codes(out["persisting"]) == [("NATIVE-0001", "Order/A")] and not out["introduced"]
    out = schema_impact(OLD, new, data, renames={"classes": {"Purchase": None}})
    assert codes(out["introduced"]) == [("NATIVE-0001", "Order/A")]
    assert codes(out["retired"]) == [("NATIVE-0001", "Purchase/A")]


def test_gained_identifier_breaks_correspondence():
    anonymous = build(edit("id: {identifier: true, range: string}", "id: {range: string}"))
    data = doc(row("A", kind="paid"), row("B"))
    out = schema_impact(anonymous, OLD, data)
    assert out["reason"] == "identity"
    assert out["changes"]["classes"]["changed"] == [
        {"class": "Purchase", "identifier": [None, "id"]}
    ]


def test_same_failure_survives_a_different_limit():
    limit = lambda n: build(edit("code: {range: string", f"code: {{range: integer, minimum_value: {n}"))
    data = doc(row("A", code=1), row("B", code=7), row("C", code=20))
    out = schema_impact(limit(5), limit(10), data)
    assert codes(out["structure"]["persisting"]) == [("MIN", "Purchase/A")]
    assert codes(out["structure"]["introduced"]) == [("MIN", "Purchase/B")]
    changed = out["changes"]["fields"]["changed"]
    assert changed == [{
        "field": "Purchase.code",
        "constraints": [{"type": "integer", "minimum": 5}, {"type": "integer", "minimum": 10}],
    }]


def test_severity_change_is_a_new_finding():
    def rules(severity):
        return {"version": "1", "rules": [{
            "id": "R", "target": "Purchase", "severity": severity,
            "message": "m", "assert": {"exists": "receipt"}}]}
    data = doc(row("A"))
    warn, error = build(TEXT, rules("WARNING")), build(TEXT, rules("ERROR"))
    out = schema_impact(warn, error, data)
    assert codes(out["introduced"]) == codes(out["resolved"]) == [("R", "Purchase/A")]
    assert out["introduced"][0]["origin"] == "rule"
    assert out["changes"]["rules"]["modified"] == ["R"]


def test_unreadable_candidate_is_unknown():
    nested = edit("  Snapshot:\n    tree_root: true\n    attributes:\n",
                  "  Snapshot:\n    tree_root: true\n    attributes:\n      title: {required: true}\n")
    out = schema_impact(OLD, build(nested), doc(row("A")), {"title": "t", "purchases": {}})
    assert (out["assessment"], out["reason"], out["conforms"]) == ("unknown", "document", False)


def test_document_root_keeps_its_identity_across_names():
    nested = edit("  Snapshot:\n    tree_root: true\n    attributes:\n", """  Snapshot:
    tree_root: true
    rules:
      - postconditions: {slot_conditions: {title: {required: true}}}
    attributes:
      title: {}
""")
    a = build(nested)
    b = compile_schema(SchemaView(edit("Snapshot", "Dataset", nested)), root="Dataset")
    out = schema_impact(a, b, doc(row("A")))
    assert out["assessment"] == "compared" and not out["introduced"]
    assert [e["focus"] for e in out["persisting"]] == ["Dataset/#"]


@pytest.mark.parametrize("renames", [
    {"class": {}},
    {"classes": {"Nope": "Purchase"}},
    {"classes": {"Purchase": "Nope"}},
    {"fields": {"Purchase.nope": "code"}},
    {"fields": {"Purchase.code": "nope"}},
    {"fields": {"Purchase.code": "shop"}},
])
def test_invalid_renames(renames):
    with pytest.raises(ValueError):
        schema_impact(OLD, OLD, doc(row("A")), renames=renames)


# Every class and field gets a new name; only the collection names stay.
CLASSES = {c: c + "2" for c in SHOP["classes"] if c != "Snapshot"}
FIELDS = {"id", *(f for c in CLASSES for f in SHOP["classes"][c]["attributes"])}


def renamed_bundle():
    schema = deepcopy(SHOP)
    out = {}
    for cls, body in schema["classes"].items():
        if cls != "Snapshot":
            body["slots"] = ["id_n"]
            body["attributes"] = {f + "_n": s for f, s in body["attributes"].items()}
            for key in body.get("unique_keys", {}).values():
                key["unique_key_slots"] = [f + "_n" for f in key["unique_key_slots"]]
        for spec in body["attributes"].values():
            spec["range"] = CLASSES.get(spec["range"], spec["range"])
        out[CLASSES.get(cls, cls)] = body
    schema["classes"] = out
    schema["slots"] = {"id_n": schema["slots"]["id"]}

    def path(p):
        return ".".join(part + "_n" for part in p.split("."))

    def walk(e):
        if isinstance(e, list):
            return [walk(x) for x in e]
        if not isinstance(e, dict):
            return e
        return {
            k: path(v) if k in ("path", "count", "exists", "distinct") else v if k == "value" else walk(v)
            for k, v in e.items()
        }

    rules = []
    for r in deepcopy(RULES["rules"]):
        r.update({k: walk(r[k]) for k in ("when", "assert") if k in r})
        if "target" in r:
            r["target"] = CLASSES[r["target"]]
        if "field" in r:
            r["field"] = path(r["field"])
        if "native" in r:
            r["native"] = r["native"].replace("OrderLine", "OrderLine2")
        rules.append(r)
    return build(schema, dict(RULES, rules=rules))


def test_renaming_everything_matches_the_single_schema_comparison():
    new = renamed_bundle()
    renames = dict(
        classes=CLASSES,
        fields={f"{c}.{f}": f + "_n" for c in CLASSES for f in SHOP_B["model"][c]["fields"]},
    )
    move = lambda d: {c: [{f + "_n": v for f, v in r.items()} for r in rows] for c, rows in d.items()}
    plain = lambda found: [(e["code"], e["focus"].replace("2/", "/", 1), e.get("origin")) for e in found]
    rng, seen = random.Random(3), set()

    def mutate(d):
        d = deepcopy(d)
        for _ in range(rng.randint(0, 4)):
            line = rng.choice(d["OrderLine"])
            kind = rng.randrange(6)
            if kind == 0:
                rng.choice(d["Product"])["floor_price"] = rng.choice([0, 100, 120])
            elif kind == 1:
                rng.choice(d["Product"])["active"] = rng.random() < 0.5
            elif kind == 2:
                line["price"] = rng.choice([80, 110, 130])
            elif kind == 3:
                d["OrderLine"].append(dict(line, id=f"N{rng.randrange(10**6)}"))
            elif kind == 4 and len(d["OrderLine"]) > 1:
                d["OrderLine"].remove(line)
            elif kind == 5:
                line["product"] = rng.choice(["A", "B", "B", "gone"])
        for rows in d.values():
            rng.shuffle(rows)
        return d

    for _ in range(200):
        before = mutate(read(E / "sample.json"))
        after = mutate(before)
        expected = snapshot_impact(SHOP_B, before, after)
        out = schema_impact(SHOP_B, new, before, move(after), renames=renames)
        assert out["assessment"] == expected["assessment"]
        same = schema_impact(SHOP_B, SHOP_B, before, after)
        for kind in ("introduced", "persisting", "resolved", "retired"):
            if expected["assessment"] == "compared":
                assert plain(out[kind]) == plain(expected[kind]) == plain(same[kind])
                seen.update([kind] if expected[kind] else [])
            elif kind != "retired":
                assert plain(out["structure"][kind]) == plain(same["structure"][kind])
                seen.update(["s" + kind] if same["structure"][kind] else [])
        changes = out["changes"]
        assert not any(changes["rules"].values()) and not changes["fields"]["changed"]
        assert not any(any(v.values()) for v in (same["changes"]["classes"], same["changes"]["fields"]))
    assert seen == {"introduced", "persisting", "resolved", "retired",
                    "sintroduced", "spersisting", "sresolved"}


def test_inputs_are_not_changed():
    data = doc(row("A", kind="paid"))
    copies = deepcopy((OLD, data))
    schema_impact(OLD, OLD, data, renames={"fields": {"Purchase.code": "code"}})
    assert (OLD, data) == copies


def test_missing_required_fields_are_told_apart():
    data = row("A")
    before, after = deepcopy(data), deepcopy(data)
    del before["shop"], after["code"]
    out = schema_impact(OLD, OLD, doc(before), doc(after))["structure"]
    assert [e["path"] for e in out["introduced"]] == ["code"]
    assert [e["path"] for e in out["resolved"]] == ["shop"]
    new = build(TEXT.replace("shop:", "store:").replace("[shop, code]", "[store, code]"))
    out = schema_impact(
        OLD, new, doc(before), renames={"fields": {"Purchase.shop": "store"}}
    )["structure"]
    assert [e["path"] for e in out["persisting"]] == ["store"] and not out["introduced"]
