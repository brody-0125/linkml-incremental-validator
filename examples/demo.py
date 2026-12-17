from linkml.validator import Validator
from linkml_incremental_validator import (
    IncrementalValidationPlugin,
    read,
    compile_schema,
    Session,
)

plugin = IncrementalValidationPlugin(rules="rules.yaml", structural="official")
validator = Validator(schema="commerce.yaml", validation_plugins=[plugin])
for name in ["sample.json", "bad.json"]:
    print(name, [r.message for r in validator.validate(read(name), "Snapshot").results])
s = Session(compile_schema("commerce.yaml", rules="rules.yaml"), read("sample.json"))
for batch in read("changes.json"):
    out = s.apply(batch["ops"], expected_revision=batch["revision"])
    print(out["revision"], out["stats"]["visitsByRule"], out["report"]["conforms"])
