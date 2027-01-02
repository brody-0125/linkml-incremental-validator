"""Preview schema changes against existing data. No file is modified."""

from linkml_runtime.utils.schemaview import SchemaView
import yaml

from linkml_incremental_validator import compile_schema, schema_impact

with open("cold-chain.yaml") as f:
    schema = f.read()
with open("cold-rules.yaml") as f:
    rules = f.read()
with open("review-base.yaml") as f:
    data = yaml.safe_load(f)
current = compile_schema("cold-chain.yaml", rules="cold-rules.yaml")
TEMPERATURE = "      temperature: {range: integer, required: true}\n"


def preview(title, text, rule_text=rules, **options):
    proposed = compile_schema(SchemaView(text), rules=yaml.safe_load(rule_text))
    out = schema_impact(current, proposed, data, **options)
    changes = ", ".join(
        f"{c['kind']} {c['class']}" + (f".{c['field']}" if "field" in c else "")
        for c in out["schema_changes"]
        if not c["kind"].startswith("rule_")
    )
    if out["assessment"] == "compared":
        found = f"introduced={[e['focus'] for e in out['introduced']]}"
    elif "structure" in out:
        found = f"structure={[e['code'] + ' ' + e['focus'] for e in out['structure']['introduced']]}"
    else:
        found = "structure=not compared"
    print(f"{title}: {out['assessment']}; {changes}; {found}")


preview("optional field", schema.replace(TEMPERATURE, TEMPERATURE + "      note: {}\n"))
preview(
    "required field",
    schema.replace(TEMPERATURE, TEMPERATURE + "      unit: {required: true}\n"),
)

start, end = schema.index("  Reading:\n"), schema.index("  Snapshot:\n")
removed = "".join(
    line for line in (schema[:start] + schema[end:]).splitlines(True) if "readings:" not in line
)
preview("class removed", removed, rules[: rules.index("  - id: cold.reading.range")])

renamed = schema.replace("temperature:", "celsius:"), rules.replace("temperature", "celsius")
migrated = dict(
    data,
    readings=[
        {"celsius" if k == "temperature" else k: v for k, v in row.items()}
        for row in data["readings"]
    ],
)
preview("undeclared rename", *renamed, migrated=migrated)
preview(
    "declared rename",
    *renamed,
    migrated=migrated,
    renames={"fields": {"Reading.temperature": "celsius"}},
)
