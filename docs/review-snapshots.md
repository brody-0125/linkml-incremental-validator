# Review a proposed snapshot against the current one

Use this when LinkML data lives in files and a change arrives as an edited
file, for example in a pull request. There is no JSON Patch to replay, and the
current data may already contain violations that the change did not cause.

From `examples/`, run:

```sh
linkml validate --config review.yaml --include-context review-proposed.yaml
```

The [proposal](../examples/review-proposed.yaml) lowers the `chilled` maximum
to 5 °C and reorders both lists. Expect exit code 1 with one `ERROR` on
`sensor1`, whose own row was not edited (`"origin": "dependency"`). The
`legacy` reading already violated its profile in the
[base](../examples/review-base.yaml), so it appears as `INFO`. Validating
`review-base.yaml` with the same configuration exits with 0.

## In continuous integration

Write the target branch's version to a temporary file, then validate the
edited file:

```sh
git show origin/main:data/records.yaml > base.yaml
linkml validate --config review.yaml data/records.yaml
```

Set `base: base.yaml` in the configuration. The path is relative to the
directory where the command runs. Both files go through LinkML's
default loaders, so a JSON base and a JSON proposal lose null-valued keys in
the same way. The base must contain exactly one document. Compare mode uses
the proposal's schema and rules for both files. Use `rule_impact` to review a
rule change separately, and
[`schema_impact`](review-schema-changes.md) to review a schema change.

## In Python

```python
from linkml_incremental_validator import compile_schema, snapshot_impact

bundle = compile_schema("cold-chain.yaml", rules="cold-rules.yaml")
out = snapshot_impact(bundle, before, after)
if out["assessment"] == "unknown":
    findings = out["report"]["results"]
else:
    findings = out["introduced"]
```

| Key | Meaning |
| --- | --- |
| `introduced` | Violations that the change caused |
| `persisting` | Violations present on both sides |
| `resolved` | Earlier violations that the change fixed |
| `retired` | Earlier violations whose record was removed |
| `changes` | Added, modified and removed records |
| `report` | The full report for `after` |

`origin` is `edited` when the record itself was added or modified and
`dependency` when only other records changed.

## What counts as the same finding

- A record with an identifier is the same record wherever it appears in the
  file. A finding persists when the same rule already failed on it, even if
  the edit made the value worse. Check `origin` on persisting findings.
- A duplicate-key finding persists only while the record stays in conflict
  over the same key. Joining a different conflict is introduced. When existing
  members remain, the newcomer is reported, so the named record can differ
  from a plain report. The number of findings is the same.
- A record without an identifier matches by class and content. Moving it does not
  create a finding. Editing one that stays invalid reports it as introduced,
  because the edit cannot be told apart from a replacement.

## Limits

If either side has a structural finding, such as a missing reference, rules
were not evaluated there. The assessment is `unknown` and compare mode reports
every finding in the proposal with its normal severity. Repair the base first
to get attribution.

Both documents are evaluated in full, and comparison holds both in memory.
For a stream of small edits to one dataset, keep a
[session](validate-changed-records.md) instead. A passing review does not
commit anything; use [admission](admission-control.md) for that decision.
