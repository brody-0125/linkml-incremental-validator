# Preview a schema change on existing data

Use this before merging a schema edit, to see what it does to data you already
have. `rule_impact` compares rules on one model and raises an error when the
model differs. `schema_impact` compares two schemas. From `examples/`, run:

```sh
python schema_impact.py
```

The [example](../examples/schema_impact.py) previews an optional field, a new
required field, a removed class and a renamed field. It modifies no file.

```python
from linkml_incremental_validator import compile_schema, schema_impact

current = compile_schema("schema.yaml", rules="rules.yaml")
proposed = compile_schema("schema-next.yaml", rules="rules-next.yaml")
out = schema_impact(current, proposed, data)
if out["assessment"] == "unknown":
    print(out["reasons"])
else:
    print(out["introduced"])
```

By default the same document is read with both schemas. If the change needs a
data migration, pass the converted document as `migrated`. The function does
not convert data. Use `catalog` and `migrated_catalog` for referenced records
outside the document.

## What is reported

`schema_changes` lists each difference by `kind`:

| Kind | Meaning |
| --- | --- |
| `optional_field_added`, `required_field_added`, `field_removed` | Fields of a class present in both schemas |
| `requirement_tightened`, `requirement_relaxed` | The minimum number of values went up or down |
| `constraint_changed` | Another check on the field changed, such as its range or enum |
| `class_added`, `class_removed` | `class_removed` includes the number of existing `records` |
| `class_renamed`, `field_renamed` | A rename that you declared |
| `extra_fields_changed` | The policy for additional keys changed |
| `rule_added`, `rule_removed`, `rule_modified` | Custom rules and compiled LinkML rules |
| `unknown` | The two sides cannot be matched; see `reason` |

Only classes reachable from the document root are compared. In a flat
document, whose root only holds lists of records, the root is named `#`.

A `compared` result has the same groups as
[`snapshot_impact`](review-snapshots.md): `introduced`, `persisting`,
`resolved` and `retired`. A violation is also retired, not resolved, when its
rule was removed. `origin` says why a finding is there: `edited` when its
record was added or modified by the migration, `schema` when its rule or field
check is new or changed, and `dependency` otherwise.

A missing required value is a structural finding, and rules cannot run until
it is fixed. The assessment is then `unknown`, and `structure` holds the same
four groups for structural findings only. Use it to find the records that need
a value. An empty `structure["introduced"]` does not mean that the change is
safe; only a `compared` assessment covers the rules.

## How records are matched

- Classes and fields match when their names are equal. A rename counts only
  when you declare it. Use serialized field names and the old class name:

  ```python
  renames = {
      "classes": {"Reading": "Measurement"},
      "fields": {"Reading.temperature": "celsius", "#.readings": "measurements"},
  }
  ```

- If one name disappears while another appears, it might be a rename. The
  result is `unknown` until you declare the new name, or `None` to say that
  the old one was removed. The same applies to fields of one class. Two
  reference fields to unrelated classes are not considered a rename.
- Within matched classes, records match by identifier, or by content when they
  have none. Declared field renames do not count as edits.
- Rules match by `id`, or by identical conditions. LinkML rules without an id
  are numbered by position, so an edited one cannot be recognized and returns
  `unknown`. Give it an id with `native` in the rule files of both bundles.
- A uniqueness rule over different fields is a different rule.

## Limits

- The result is also `unknown` when a class gains, loses or changes its
  identifier, when two classes or fields are merged into one, or when the new
  schema cannot read the document at all.
- A name reused for a different purpose looks unchanged. Declare it as `None`
  to separate the two.
- Adding a field value to a record without an identifier makes it a different
  record. Its old violation is retired and its current one is introduced.
- Both documents are evaluated in full and held in memory.
- This is a preview for Python callers. The CLI plugin has no mode for it, and
  a clean result does not migrate a journal or a
  running session. Start those from a fresh baseline after a schema change.
