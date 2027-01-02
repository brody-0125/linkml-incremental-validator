# Check a schema change against existing data

Use this before adopting a changed schema. It lists what changed and which
existing records the new schema rejects. From `examples/`, run
`python schema_change.py`:

```text
structure [{'field': 'Purchase.receipt', 'required': [False, True]}]
[('REQUIRED', 'Purchase/P2')]
identity {'before': ['Purchase'], 'after': ['Order']}
compared 0 ['Order/P2']
```

The first case makes an optional field required. The second renames a class
without saying so. The last one declares the rename, and the violation that
already existed is kept apart from new ones.

```python
from linkml_incremental_validator import compile_schema, schema_impact

old = compile_schema("old.yaml", rules="old-rules.yaml")
new = compile_schema("new.yaml", rules="new-rules.yaml")
out = schema_impact(
    old, new, before, after,
    renames={"classes": {"Purchase": "Order"}, "fields": {"Purchase.shop": "store"}},
)
```

`before` is a document for the old schema. `after` is the migrated document.
Omit it to check the current data unchanged. The function does not migrate data.

## Read the result

| Key | Meaning |
| --- | --- |
| `changes` | Added, removed, renamed and changed classes, fields, collections and rules. A changed attribute is an `[old, new]` pair |
| `structure` | Structural findings: `introduced`, `persisting` and `resolved` |
| `introduced`, `persisting`, `resolved`, `retired` | Rule findings, as in [snapshot review](review-snapshots.md) |
| `records` | Added, modified and removed records |
| `assessment`, `reason` | Whether rule findings could be attributed |

Rule findings are present only when `assessment` is `compared`. An `unknown`
assessment has one of these reasons:

- `structure`: one side has structural findings, so its rules did not run. Use
  `structure` to see what to migrate.
- `identity`: records have no determined counterpart. `untracked` names the
  classes. Declare the rename, or map the old class to `None` if its records
  do not continue. `structure` is omitted as well.
- `document`: the new schema cannot read the document at all. See `message`.

The `origin` of a rule finding can also be `rule`, when the new schema or rule
file added or modified that rule.

## Renames and rule identity

Names are never guessed. An undeclared field rename appears as one removed and
one added field. Findings that depend on it can then appear as both introduced
and resolved, but they are not hidden.

Rules with an explicit ID are matched by that ID. Native rules numbered
`NATIVE-0001` and up are matched by definition, because adding a rule can shift
the numbers. Editing such a rule therefore counts as removing one and adding
another. Bind native rules to explicit IDs in a rule file to track edits.
A changed severity makes existing findings of that rule new.

A record without an identifier matches by content, so a migration that edits
it breaks the match. Its rule findings are then reported as introduced.

Both documents are evaluated in full. Only classes reachable from the compiled
root are compared.
