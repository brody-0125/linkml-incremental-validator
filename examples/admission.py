from linkml_incremental_validator import Gate, Policy, PatchSession, compile_schema

bundle = compile_schema("cold-chain.yaml", rules="cold-rules.yaml")
doc = {
    "profiles": [{"id": "chilled", "min_c": 2, "max_c": 8}],
    "readings": [{"id": "sensor1", "temperature": 7, "profile": "chilled"}],
}
gate = Gate(PatchSession(bundle, doc), Policy("strict"))
for limit in (5, 9):
    patch = [{"op": "replace", "path": "/profiles/0/max_c", "value": limit}]
    preview = gate.preview(patch, expected_revision=0)
    result = gate.submit(patch, expected_revision=0)
    print(
        limit,
        preview["action"],
        result["committed"],
        result["revision"],
        result["delta"]["opened"],
    )
    assert result["committed"] == (limit == 9)
