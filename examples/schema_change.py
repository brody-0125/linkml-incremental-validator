"""Check what a proposed schema does to existing data before adopting it."""

from pathlib import Path

from linkml_runtime.utils.schemaview import SchemaView

from linkml_incremental_validator import compile_schema, schema_impact

text = Path("native.yaml").read_text()
old = compile_schema(SchemaView(text))
strict = compile_schema(
    SchemaView(text.replace("receipt: {range: string}", "receipt: {range: string, required: true}"))
)
renamed = compile_schema(SchemaView(text.replace("Purchase", "Order")))
data = {
    "purchases": [
        {"id": "P1", "shop": "S", "code": "1", "kind": "new", "receipt": "R1"},
        {"id": "P2", "shop": "S", "code": "2", "kind": "paid"},
    ]
}

out = schema_impact(old, strict, data)
print(out["reason"], out["changes"]["fields"]["changed"])
print([(e["code"], e["focus"]) for e in out["structure"]["introduced"]])

out = schema_impact(old, renamed, data)
print(out["reason"], out["untracked"])
out = schema_impact(old, renamed, data, renames={"classes": {"Purchase": "Order"}})
print(out["assessment"], len(out["introduced"]), [e["focus"] for e in out["persisting"]])
