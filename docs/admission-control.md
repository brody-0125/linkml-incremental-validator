# Preview a change before accepting it

Run `python -m linkml_incremental_validator.demo` from the installed checkout.
A reading of 7 °C references a profile whose maximum is 8 °C.

| Proposed maximum | Strict decision | Committed revision |
| --- | --- | --- |
| 5 °C | Reject because the reading exceeds the limit | 0 |
| 9 °C | Accept because the reading is in range | 1 |

See [the runnable implementation](../src/linkml_incremental_validator/demo.py).
Preview leaves the revision unchanged. Submit the same operations with the
same expected revision and inspect `committed`. After rejection the next
attempt still starts at zero. If another writer advanced the revision,
fetch the current state and reassess the edit. The host must coordinate
its own durable writes.

## Repair structural defects step by step

Rules are evaluated only when the whole dataset is structurally valid. With
`strict` or `no_new_errors`, one missing reference therefore blocks every edit
that does not remove all structural defects at once. `Policy("repair")` accepts
partial progress. From `examples/`, run `python repair.py`:

```text
reject partial fixed=1 remaining=2 ['missing StorageProfile/other'] []
allow partial fixed=1 remaining=1 [] []
allow complete fixed=1 remaining=0 [] ['Reading/sensor1']
```

While the approved state has structural defects, an edit is allowed only if it
removes at least one and introduces none. The result has a `repair` field:

| Key | Meaning |
| --- | --- |
| `fixed` | Number of structural defects removed |
| `remaining` | Number of structural defects left |
| `introduced` | New structural defects; any entry causes a rejection |
| `unattributed` | All rule findings that the last repair made visible |

Use these values rather than `delta` to judge progress. A report describes a
missing reference by list position, so an unrelated removal can look like a
new finding in `delta`. `repair` compares missing targets, individual unknown
fields and the number of duplicates instead.

Keep these limits in mind:

- `allow` with `coverage: partial` does not mean that the edit follows the
  rules. They were not evaluated, so the same patch can also break one.
- The last repair is allowed even if it reveals rule findings. They may be
  older than the edit or come from any earlier repair. Review `unattributed`.
- Rules in `always_block` are enforced once they can be evaluated. Include the
  fix for such a finding in the last repair.
- Removing a record with a defect counts as a repair. Check `delta["retired"]`
  if deletions need approval.
- A fix that exposes another defect is rejected. For example, turning a scalar
  into a list can expose a missing reference. Fix both in one patch.
- Once the dataset is structurally valid, the policy acts like `no_new_errors`.

Creating a session still raises an error for a nested document that cannot be
read into records, such as one with a missing identifier. In the indexed modes
a duplicate identifier in a nested document also raises. Use `mode="full"` on
the `PatchSession` to repair duplicates there.
