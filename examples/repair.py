"""Repair a dataset with missing references one edit at a time."""

from linkml_incremental_validator import Gate, Policy, PatchSession, compile_schema

bundle = compile_schema("cold-chain.yaml", rules="cold-rules.yaml")
doc = {
    "profiles": [{"id": "chilled", "min_c": 2, "max_c": 8}],
    "readings": [
        {"id": "sensor1", "temperature": 12, "profile": "old1"},
        {"id": "sensor2", "temperature": 7, "profile": "old2"},
    ],
}
gate = Gate(PatchSession(bundle, doc), Policy("repair"))
for index, profile in ((0, "other"), (0, "chilled"), (1, "chilled")):
    patch = [{"op": "replace", "path": f"/readings/{index}/profile", "value": profile}]
    result = gate.submit(patch, expected_revision=gate.revision)
    repair = result["repair"]
    print(
        result["action"],
        result["coverage"],
        f"fixed={repair['fixed']} remaining={repair['remaining']}",
        [e["message"] for e in repair["introduced"]],
        [e["focus"] for e in repair["unattributed"]],
    )
