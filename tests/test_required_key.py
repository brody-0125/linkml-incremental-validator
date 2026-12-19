from pathlib import Path

import pytest

from linkml_incremental_validator import Gate, PatchSession, Session, compile_schema, validate


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
RULES = """rules:
  - id: test.referenced-key
    target: Reading
    assert: {required_key: profile.max_c}
    message: Missing referenced profile maximum
  - id: test.direct-key
    target: Reading
    assert: {required_key: profile}
    message: Missing profile key
  - id: test.referenced-value
    target: Reading
    assert: {exists: profile.max_c}
    message: Missing referenced value
"""
FLAT = {
    "profiles": [{"id": "cold", "min_c": 2, "max_c": 8}],
    "readings": [{"id": "r1", "profile": "cold", "temperature": 7}],
}


@pytest.mark.parametrize("mode", ["full", "incremental", "auto"])
def test_required_key_admits_patch_with_referenced_key(tmp_path, mode):
    rules = tmp_path / "rules.yaml"
    rules.write_text(RULES)
    bundle = compile_schema(EXAMPLES / "cold-chain.yaml", rules=rules)
    gate = Gate(PatchSession(bundle, FLAT, mode=mode))
    result = gate.submit(
        [{"op": "replace", "path": "/readings/0/temperature", "value": 6}],
        expected_revision=0,
    )
    assert result["report"]["results"] == []
    assert result["committed"] and gate.revision == 1


def test_referenced_key_checks_presence_not_value_and_updates_dependents(tmp_path):
    schema = tmp_path / "schema.yaml"
    schema.write_text(
        (EXAMPLES / "cold-chain.yaml").read_text()
        .replace("      min_c:", "      labels: {range: string, multivalued: true}\n      min_c:")
        .replace("      temperature:", "      alternatives: {range: StorageProfile, multivalued: true}\n      temperature:")
    )
    rules = tmp_path / "rules.yaml"
    rules.write_text("""rules:
  - id: test.one-key
    target: Reading
    assert: {required_key: profile.labels}
    message: Profile has no labels key
  - id: test.any-key
    target: Reading
    assert: {required_key: alternatives.labels}
    message: No alternative has a labels key
  - id: test.direct-empty
    target: StorageProfile
    when: {eq: [{path: id}, {value: cold}]}
    assert: {required_key: labels}
    message: Primary profile has no labels key
""")
    bundle = compile_schema(schema, rules=rules)
    p0 = {"id": "cold", "min_c": 2, "max_c": 8}
    p1 = {**p0, "id": "backup"}
    reading = {"id": "r1", "profile": "cold", "temperature": 7, "alternatives": ["backup", "cold"]}
    data = {"StorageProfile": [p0, p1], "Reading": [reading]}
    session = Session(bundle, data)

    def check(codes):
        assert session.report() == validate(bundle, session.snapshot())
        assert {item["code"] for item in session.report()["results"]} == codes

    all_codes = {"test.one-key", "test.any-key", "test.direct-empty"}
    check(all_codes)
    session.apply(
        [{"class": "StorageProfile", "upsert": {**p0, "labels": []}}],
        expected_revision=0,
    )
    check(set())
    session.apply(
        [
            {"class": "StorageProfile", "upsert": p0},
            {"class": "StorageProfile", "upsert": {**p1, "labels": []}},
        ],
        expected_revision=1,
    )
    check({"test.one-key", "test.direct-empty"})
    session.apply(
        [{"class": "Reading", "upsert": {**reading, "alternatives": []}}],
        expected_revision=2,
    )
    check(all_codes)
