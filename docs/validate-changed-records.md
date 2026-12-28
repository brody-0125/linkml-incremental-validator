# Validate changed LinkML records and their dependents

Compile the schema once, keep the approved data in a session and pass the
revision observed by the caller. Run this example from `examples/`:

```python
from linkml_incremental_validator import PatchSession, compile_schema, read

bundle = compile_schema("commerce.yaml", rules="rules.yaml")
session = PatchSession(bundle, read("sample.json"), mode="incremental")
change = [{"op": "replace", "path": "/Product/0/floor_price", "value": 125}]
out = session.apply(change, expected_revision=0)
print(out["stats"]["strategy"])
print([issue["code"] for issue in out["report"]["results"]])
```

An applied change can introduce violations. Use a [Gate](admission-control.md)
when acceptance depends on validation. Inspect the actual strategy for each
edit. Structural changes may trigger a full pass. A monitor can still scan
the source for missed changes even when rule evaluation is incremental.
