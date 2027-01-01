"""Check schema-change attribution, and that undeclared identity is never guessed."""

from copy import deepcopy
from itertools import product
from pathlib import Path
import json
import re
import subprocess
import sys

import pytest
from linkml_runtime.utils.schemaview import SchemaView

from linkml_incremental_validator import (
    PatchSession,
    compile_schema,
    read,
    schema_impact,
    snapshot_impact,
)

E = Path(__file__).resolve().parents[1] / "examples"
COLD = (E / "cold-chain.yaml").read_text()
RULES = E / "cold-rules.yaml"
READING = "      temperature: {range: integer, required: true}\n"
DOC = {
    "profiles": [{"id": "chilled", "min_c": 2, "max_c": 8}],
    "readings": [
        {"id": "ok", "temperature": 5, "profile": "chilled"},
        {"id": "hot", "temperature": 12, "profile": "chilled"},
    ],
}
NOTES = """
id: https://example.org/notes
name: notes
prefixes: {linkml: https://w3id.org/linkml/}
imports: [linkml:types]
default_range: string
classes:
  Note:
    attributes:
      kind: {required: true}
      text: {}
    rules:
    - preconditions: {slot_conditions: {kind: {equals_string: paid}}}
      postconditions: {slot_conditions: {text: {required: true}}}
  Snapshot:
    tree_root: true
    attributes:
      notes: {range: Note, multivalued: true, inlined_as_list: true}
"""


def build(text, *edits, rules=RULES):
    for old, new in edits:
        assert old in text
        text = text.replace(old, new)
    return compile_schema(SchemaView(text), rules=rules)


def kinds(out):
    return [(c["kind"], c["class"], c.get("field")) for c in out["schema_changes"]]


def focuses(findings):
    return [e["focus"] for e in findings]


def listed(findings):
    """One entry per defect; a plain report names all unknown fields at once."""
    out = []
    for e in findings:
        many = e["code"] == "UNKNOWN_FIELD"
        names = re.findall("'(.*?)'", e["message"]) if many else [e["message"]]
        out += [(e["code"], e["focus"], e["path"], name) for name in names]
    return sorted(out)


def accounted(out, before):
    """Every finding on either side belongs to exactly one group."""
    groups = out if out["assessment"] == "compared" else out["structure"]
    # Under "structure", a side without structural findings contributes none.
    compared, earlier = out["assessment"] == "compared", before.report()
    if compared or out["after_stage"] == "structure":
        found = listed(groups["introduced"] + groups["persisting"])
        assert found == listed(out["report"]["results"])
    if compared or earlier["stage"] == "structure":
        total = sum(len(groups[k]) for k in ("persisting", "resolved", "retired"))
        assert total == len(listed(earlier["results"]))


BASE = build(COLD)
OPTIONAL = (READING, READING + "      note: {range: string}\n")


def test_optional_field_changes_nothing_for_existing_data():
    original = deepcopy(DOC)
    out = schema_impact(BASE, build(COLD, OPTIONAL), DOC)
    assert kinds(out) == [("optional_field_added", "Reading", "note")]
    assert out["assessment"] == "compared" and not out["introduced"]
    assert focuses(out["persisting"]) == ["Reading/hot"]
    assert out["changes"] == dict(added=[], modified=[], removed=[])
    assert DOC == original
    accounted(out, PatchSession(BASE, DOC))


@pytest.mark.parametrize(
    "attribute",
    [
        "range: string",
        "range: integer",
        "range: date",
        "range: Level",
        "range: string, equals_string: a",
        "range: string, pattern: '^a'",
        "range: string, multivalued: true",
        "range: Level, multivalued: true",
        "range: StorageProfile",
        "range: StorageProfile, multivalued: true",
        "range: Extra, inlined: true",
        "range: Extra, multivalued: true, inlined_as_list: true",
        "range: integer, any_of: [{minimum_value: 1}, {equals_number: -1}]",
        "range: integer, exactly_one_of: [{minimum_value: 1}, {equals_number: -1}]",
        "range: integer, all_of: [{minimum_value: 1}, {maximum_value: 9}]",
        "range: integer, none_of: [{equals_number: 3}]",
        "range: string, equals_string_in: [a, b]",
    ],
)
def test_requirement_is_reported_apart_from_other_constraints(attribute):
    extra = "  Extra: {attributes: {size: {range: integer}}}\n"
    enums = "enums: {Level: {permissible_values: {a: {}, b: {}}}}\n"
    text = enums + COLD.replace("  Snapshot:\n", extra + "  Snapshot:\n")
    field = "      level: {%s}\n"
    loose = build(text, (READING, READING + field % attribute))
    strict = build(text, (READING, READING + field % (attribute + ", required: true")))
    assert kinds(schema_impact(loose, loose, DOC)) == []
    out = schema_impact(loose, strict, DOC)
    assert kinds(out) == [("requirement_tightened", "Reading", "level")]
    assert out["assessment"] == "unknown" and "introduced" not in out
    missing = out["structure"]["introduced"]
    assert [(e["code"], e["focus"], e["origin"]) for e in missing] == [
        ("REQUIRED", "Reading/ok", "schema"),
        ("REQUIRED", "Reading/hot", "schema"),
    ]
    back = schema_impact(strict, loose, DOC)
    assert kinds(back) == [("requirement_relaxed", "Reading", "level")]
    assert focuses(back["structure"]["resolved"]) == ["Reading/ok", "Reading/hot"]


def test_required_field_passes_once_the_data_is_migrated():
    new = build(COLD, (READING, READING + "      unit: {range: string, required: true}\n"))
    migrated = deepcopy(DOC)
    for row in migrated["readings"]:
        row["unit"] = "C"
    out = schema_impact(BASE, new, DOC, migrated=migrated)
    assert kinds(out) == [("required_field_added", "Reading", "unit")]
    assert out["assessment"] == "compared" and not out["introduced"]
    assert [(e["focus"], e["origin"]) for e in out["persisting"]] == [("Reading/hot", "edited")]


NO_READINGS = (
    (COLD[COLD.index("  Reading:\n") : COLD.index("  Snapshot:\n")], ""),
    ("      readings: {range: Reading, multivalued: true, inlined_as_list: true}\n", ""),
)
PROFILE_RULES = {"version": "1", "rules": []}


def test_class_removal_counts_records_and_names_leftover_data():
    new = build(COLD, *NO_READINGS, rules=PROFILE_RULES)
    out = schema_impact(BASE, new, DOC)
    removed = out["schema_changes"][0]
    assert (removed["kind"], removed["class"], removed["records"]) == ("class_removed", "Reading", 2)
    assert out["assessment"] == "unknown" and not out["conforms"]
    assert [(e["code"], e["focus"]) for e in out["structure"]["introduced"]] == [
        ("COLLECTION", "readings")
    ]
    migrated = {"profiles": DOC["profiles"]}
    out = schema_impact(BASE, new, DOC, migrated=migrated)
    assert out["assessment"] == "compared" and not out["introduced"]
    assert focuses(out["retired"]) == ["Reading/hot"] and not out["resolved"]


RENAMED = [
    ("  Reading:\n", "  Measurement:\n"),
    ("range: Reading", "range: Measurement"),
    ("      temperature:", "      celsius:"),
]


def renamed_rules():
    return compile_rules_text(("target: Reading", "target: Measurement"), ("temperature", "celsius"))


def compile_rules_text(*edits):
    import yaml

    text = RULES.read_text()
    for old, new in edits:
        text = text.replace(old, new)
    return yaml.safe_load(text)


def test_renames_are_matched_only_when_declared():
    new = build(COLD, *RENAMED, rules=renamed_rules())
    migrated = deepcopy(DOC)
    for row in migrated["readings"]:
        row["celsius"] = row.pop("temperature")
    migrated["readings"].reverse()
    guess = schema_impact(BASE, new, DOC, migrated=migrated)
    assert guess["assessment"] == "unknown"
    assert not {"introduced", "structure", "changes"} & guess.keys()
    assert "Reading was removed while Measurement was added" in guess["reasons"][0]

    classes = {"Reading": "Measurement"}
    half = schema_impact(BASE, new, DOC, migrated=migrated, renames={"classes": classes})
    assert half["assessment"] == "unknown" and "Reading.temperature" in half["reasons"][0]

    renames = {"classes": classes, "fields": {"Reading.temperature": "celsius"}}
    out = schema_impact(BASE, new, DOC, migrated=migrated, renames=renames)
    assert out["assessment"] == "compared", out["reasons"]
    assert kinds(out) == [
        ("class_renamed", "Measurement", None),
        ("field_renamed", "Measurement", "celsius"),
    ]
    assert focuses(out["persisting"]) == ["Measurement/hot"]
    assert not out["introduced"] + out["resolved"] + out["retired"]
    assert out["changes"] == dict(added=[], modified=[], removed=[])


def test_renamed_records_without_identifiers_match_by_content():
    old = build(NOTES, rules=None)
    new = build(
        NOTES,
        ("  Note:\n", "  Memo:\n"),
        ("range: Note", "range: Memo"),
        ("      text: {}", "      body: {}"),
        ("conditions: {text:", "conditions: {body:"),
        rules=None,
    )
    doc = {"notes": [{"kind": "paid"}, {"kind": "paid", "text": "a"}, {"kind": "new"}]}
    migrated = {"notes": [{"kind": "new"}, {"kind": "paid", "body": "a"}, {"kind": "paid"}]}
    renames = {"classes": {"Note": "Memo"}, "fields": {"Note.text": "body"}}
    out = schema_impact(old, new, doc, migrated=migrated, renames=renames)
    assert out["assessment"] == "compared", out["reasons"]
    assert focuses(out["persisting"]) == ["Memo/#/notes/2"]
    assert not out["introduced"] + out["resolved"] + out["retired"]


def test_none_states_that_a_removed_class_is_unrelated():
    new = build(COLD, *RENAMED, rules=renamed_rules())
    migrated = {"profiles": DOC["profiles"], "readings": [
        {"id": "hot", "celsius": 12, "profile": "chilled"}]}
    out = schema_impact(BASE, new, DOC, migrated=migrated, renames={"classes": {"Reading": None}})
    assert focuses(out["introduced"]) == ["Measurement/hot"]
    assert focuses(out["retired"]) == ["Reading/hot"]
    assert {"class_removed", "class_added"} <= {k for k, *_ in kinds(out)}


def test_merged_classes_are_unknown():
    out = schema_impact(BASE, BASE, DOC, renames={"classes": {"Reading": "StorageProfile"}})
    assert out["assessment"] == "unknown" and "cannot be told apart" in out["reasons"][0]


@pytest.mark.parametrize(
    "renames",
    [
        {"class": {}},
        {"classes": {"Typo": "Reading"}},
        {"classes": {"Reading": "Typo"}},
        {"fields": {"Reading.typo": "temperature"}},
        {"fields": {"Reading.temperature": "typo"}},
        {"fields": {"Snapshot.readings": "readings"}},
    ],
)
def test_bad_renames_are_errors(renames):
    with pytest.raises(ValueError):
        schema_impact(BASE, BASE, DOC, renames=renames)


def test_collections_are_renamed_through_the_root():
    new = build(COLD, ("      readings:", "      measurements:"))
    migrated = {"profiles": DOC["profiles"], "measurements": DOC["readings"]}
    assert schema_impact(BASE, new, DOC, migrated=migrated)["assessment"] == "unknown"
    renames = {"fields": {"#.readings": "measurements"}}
    out = schema_impact(BASE, new, DOC, migrated=migrated, renames=renames)
    assert out["assessment"] == "compared" and not out["introduced"]
    assert focuses(out["persisting"]) == ["Reading/hot"]


def test_identifier_change_is_unknown():
    new = build(
        NOTES, ("      kind: {required: true}", "      kind: {identifier: true}"), rules=None
    )
    out = schema_impact(build(NOTES, rules=None), new, {"notes": []})
    assert "identifier changed from no identifier to kind" in out["reasons"]


def test_unreadable_document_is_unknown_but_a_bad_baseline_is_an_error():
    old = build(NOTES, rules=None)
    new = build(NOTES, ("range: Note, multivalued: true, inlined_as_list: true", "range: Note"), rules=None)
    doc = {"notes": [{"kind": "new"}]}
    out = schema_impact(old, new, doc)
    assert (out["assessment"], out["after_stage"], out["report"]) == ("unknown", "unreadable", None)
    assert kinds(out) == [("constraint_changed", "Snapshot", "notes")]
    with pytest.raises(ValueError):
        schema_impact(new, old, doc)


def test_enum_narrowing_is_attributed_to_the_schema():
    enums = "enums: {Level: {permissible_values: {%s}}}\n"
    text = COLD.replace(READING, READING + "      level: {range: Level}\n")
    old = build(enums % "a: {}, b: {}" + text)
    new = build(enums % "a: {}" + text)
    doc = deepcopy(DOC)
    doc["readings"][0]["level"], doc["readings"][1]["level"] = "a", "b"
    out = schema_impact(old, new, doc)
    assert kinds(out) == [("constraint_changed", "Reading", "level")]
    assert [(e["code"], e["focus"]) for e in out["structure"]["introduced"]] == [
        ("ENUM", "Reading/hot")
    ]


def test_old_structural_findings_are_not_blamed_on_the_schema():
    doc = deepcopy(DOC)
    doc["readings"][0].update(profile="gone", typo=1)
    new = build(COLD, (READING, READING + "      unit: {range: string, required: true}\n"))
    out = schema_impact(BASE, new, doc)
    codes = lambda group: [(e["code"], e["focus"]) for e in out["structure"][group]]
    assert codes("persisting") == [("UNKNOWN_FIELD", "Reading/ok"), ("REFERENCE", "Reading/ok")]
    assert codes("introduced") == [("REQUIRED", "Reading/ok"), ("REQUIRED", "Reading/hot")]
    assert len(out["reasons"]) == 2


def test_new_unknown_field_is_visible_next_to_an_old_one():
    text = COLD.replace(READING, READING + "      note: {range: string}\n")
    doc = deepcopy(DOC)
    doc["readings"][0].update(typo=1, note="x")
    out = schema_impact(build(text), BASE, doc)
    assert ["'note'" in e["message"] for e in out["structure"]["introduced"]] == [True]
    assert ["'typo'" in e["message"] for e in out["structure"]["persisting"]] == [True]


def test_lost_target_is_a_dependency_and_a_new_range_is_a_schema_change():
    migrated = dict(DOC, profiles=[{"id": "other", "min_c": 0, "max_c": 1}])
    out = schema_impact(BASE, BASE, DOC, migrated=migrated)
    assert {e["origin"] for e in out["structure"]["introduced"]} == {"dependency"}
    new = build(
        COLD, ("profile: {range: StorageProfile", "profile: {range: Reading"), rules=PROFILE_RULES
    )
    out = schema_impact(build(COLD, rules=PROFILE_RULES), new, DOC)
    assert kinds(out) == [("constraint_changed", "Reading", "profile")]
    assert {e["origin"] for e in out["structure"]["introduced"]} == {"schema"}


def test_shifted_native_rule_numbers_do_not_swap_findings():
    old = build(NOTES, rules=None)
    added = "  Alpha:\n    attributes: {kind: {}}\n    rules:\n    - postconditions: {slot_conditions: {kind: {required: true}}}\n"
    new = build(
        NOTES,
        ("  Note:\n", added + "  Note:\n"),
        ("      notes:", "      alphas: {range: Alpha, multivalued: true, inlined_as_list: true}\n      notes:"),
        rules=None,
    )
    doc = {"notes": [{"kind": "paid"}]}
    out = schema_impact(old, new, doc)
    assert [e["code"] for e in out["persisting"]] == ["NATIVE-0002"]
    assert not out["introduced"] + out["resolved"] + out["retired"]


def test_edited_native_rule_needs_a_stable_id():
    edit = ("equals_string: paid", "equals_string: new")
    doc = {"notes": [{"kind": "paid"}, {"kind": "new"}]}
    out = schema_impact(build(NOTES, rules=None), build(NOTES, edit, rules=None), doc)
    assert out["assessment"] == "unknown" and "'native'" in out["reasons"][0]
    bound = {"rules": [dict(native="Note.rules.Note.0", id="note.text")]}
    out = schema_impact(build(NOTES, rules=bound), build(NOTES, edit, rules=bound), doc)
    assert [c["kind"] for c in out["schema_changes"]] == ["rule_modified"]
    assert [(e["focus"], e["origin"]) for e in out["introduced"]] == [("Note/#/notes/1", "schema")]
    assert focuses(out["resolved"]) == ["Note/#/notes/0"]


def test_removed_rule_retires_its_finding_instead_of_resolving_it():
    rules = compile_rules_text()
    del rules["rules"][1]
    out = schema_impact(BASE, build(COLD, rules=rules), DOC)
    assert focuses(out["retired"]) == ["Reading/hot"] and not out["resolved"]


def test_rule_through_a_retargeted_reference_counts_as_changed():
    other = COLD[COLD.index("  StorageProfile:\n") : COLD.index("  Reading:\n")]
    other = other.replace("StorageProfile", "Limit")
    both = COLD.replace("  Reading:\n", other + "  Reading:\n").replace(
        "      readings:",
        "      limits: {range: Limit, multivalued: true, inlined_as_list: true}\n      readings:",
    )
    new = build(both, ("profile: {range: StorageProfile", "profile: {range: Limit"))
    doc = dict(DOC, limits=[{"id": "chilled", "min_c": 6, "max_c": 20}])
    out = schema_impact(build(both), new, doc)
    assert {(e["focus"], e["origin"]) for e in out["introduced"]} == {("Reading/ok", "schema")}
    assert focuses(out["resolved"]) == ["Reading/hot"]


def test_changed_unique_key_is_a_different_rule():
    text = (E / "native.yaml").read_text()
    found = re.search(r"unique_key_slots: \[(.*?)\]", text)
    new = build(text, (found[0], "unique_key_slots: [code]"), rules=None)
    rows = [dict(id=i, shop=s, code="1", kind="new") for i, s in (("A", "S"), ("B", "S"))]
    out = schema_impact(build(text, rules=None), new, {"purchases": rows})
    assert out["assessment"] == "compared"
    assert focuses(out["introduced"]) == focuses(out["retired"]) == ["Purchase/B"]
    assert not out["resolved"]


def test_adding_a_root_rule_keeps_records_matched():
    root_rule = "    rules:\n    - postconditions: {slot_conditions: {readings: {required: true}}}\n"
    new = build(COLD + root_rule)
    assert "document" in new and "document" not in BASE
    for a, b in ((BASE, new), (new, BASE)):
        out = schema_impact(a, b, DOC)
        assert {k for k, *_ in kinds(out)} <= {"rule_added", "rule_removed"}
        assert focuses(out["persisting"]) == ["Reading/hot"] and not out["introduced"]
        assert out["changes"] == dict(added=[], modified=[], removed=[])
    out = schema_impact(BASE, new, {"profiles": []})
    assert [(e["focus"], e["origin"]) for e in out["introduced"]] == [("Snapshot/#", "schema")]


def test_same_schema_agrees_with_snapshot_impact():
    cases = []
    shop = compile_schema(E / "commerce.yaml", rules=E / "rules.yaml")
    sample = read(E / "sample.json")
    edited = deepcopy(sample)
    edited["Product"][0]["floor_price"] = 125
    cases.append((shop, [sample, edited]))
    rows = [dict(kind="new"), dict(kind="paid"), dict(kind="paid", text="x")]
    docs = [{"notes": [rows[i] for i in seq]} for n in range(3) for seq in product(range(3), repeat=n)]
    cases.append((build(NOTES, rules=None), docs))
    native = compile_schema(E / "native.yaml")
    buy = lambda i, c: dict(id=i, shop="S", code=c, kind="new")
    docs = [
        {"purchases": [buy(i, c) for i, c in zip(order, codes)]}
        for order in ("ABC", "CBA")
        for codes in ("111", "112", "121", "122", "123")
    ]
    cases.append((native, docs))
    for bundle, docs in cases:
        other = json.loads(json.dumps(bundle))
        for before, after in product(docs, repeat=2):
            expected = snapshot_impact(bundle, before, after)
            out = schema_impact(bundle, other, before, migrated=after)
            assert out["schema_changes"] == []
            for key, value in expected.items():
                assert out[key] == value, key


def test_every_finding_is_accounted_for():
    """Cross schema edits with broken data; no finding may vanish or repeat."""
    edits = [
        [],
        [OPTIONAL],
        [(READING, READING + "      unit: {range: string, required: true}\n")],
        [("temperature: {range: integer, required", "temperature: {range: integer, maximum_value: 9, required")],
        [("max_c: {range: integer, required: true}", "max_c: {range: integer}")],
    ]
    bundles = [build(COLD, *e) for e in edits]
    docs = [DOC]
    for change in (
        dict(note="x"), dict(unit="C", typo=1), dict(temperature="5"), dict(profile="gone"), dict(id="ok")
    ):
        doc = deepcopy(DOC)
        doc["readings"][1].update(change)
        docs.append(doc)
    for (a, b), doc in product(product(bundles, repeat=2), docs):
        out = schema_impact(a, b, doc)
        reason = [r for r in out["reasons"] if not r.startswith("structural")]
        if reason:
            # An optional field replaced by a required one might be a rename.
            assert "structure" not in out
            continue
        accounted(out, PatchSession(a, doc, mode="incremental"))


def test_example():
    out = subprocess.run(
        [sys.executable, "schema_impact.py"], cwd=E, text=True, capture_output=True
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines() == [
        "optional field: compared; optional_field_added Reading.note; introduced=[]",
        "required field: unknown; required_field_added Reading.unit; "
        "structure=['REQUIRED Reading/legacy', 'REQUIRED Reading/sensor1']",
        "class removed: unknown; class_removed Reading, field_removed #.readings; "
        "structure=['COLLECTION readings']",
        "undeclared rename: unknown; unknown Reading; structure=not compared",
        "declared rename: compared; field_renamed Reading.celsius; introduced=[]",
    ]
