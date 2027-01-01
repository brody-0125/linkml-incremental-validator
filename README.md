# LinkML Incremental Validator

Validate JSON Patch updates to LinkML datasets in Python. Recheck affected
rules, including those on records that reference the edited object. Preview
updates before accepting them and track violations across revisions.
Structural changes may require a full pass.

This independent library also provides an external LinkML Validator plugin.
It is not an official LinkML distribution.

## Quick start

Use Python 3.11 or newer. The base install does not need LinkML Store, an external database, or a telemetry backend.

### Install from PyPI

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install linkml-incremental-validator
```

### Try a change without downloading example files

The demo is included in builds from this checkout. Until a release includes
it, run `python -m pip install .` from the repository root first.

```sh
python -m linkml_incremental_validator.demo
```

A 7 °C reading exceeds the first proposed limit. The second change is
accepted at the same starting revision.

```text
max_c=5 rejected revision=0
max_c=9 accepted revision=1
```

| Task | Guide |
| --- | --- |
| Check a single patch | [JSON Patch validation](https://github.com/brody-0125/linkml-incremental-validator/blob/main/docs/json-patch-validation.md) |
| Keep state between edits | [Validate changed records](https://github.com/brody-0125/linkml-incremental-validator/blob/main/docs/validate-changed-records.md) |
| Follow references | [Referential integrity](https://github.com/brody-0125/linkml-incremental-validator/blob/main/docs/referential-integrity.md) |
| Review an edited data file in CI | [Review a proposed snapshot](https://github.com/brody-0125/linkml-incremental-validator/blob/main/docs/review-snapshots.md) |
| Preview a schema change on existing data | [Review a schema change](https://github.com/brody-0125/linkml-incremental-validator/blob/main/docs/review-schema-changes.md) |
| Reject an invalid update | [Admission control](https://github.com/brody-0125/linkml-incremental-validator/blob/main/docs/admission-control.md) |
| Read committed changes | [LinkML Store](https://github.com/brody-0125/linkml-incremental-validator/blob/main/docs/linkml-store-integration.md) |
| Choose an evaluation strategy | [Full versus incremental](https://github.com/brody-0125/linkml-incremental-validator/blob/main/docs/full-vs-incremental.md) |

### LinkML compatibility

| Validator version | LinkML | LinkML Runtime | LinkML Store (optional) |
|---|---|---|---|
| 0.2.1 | 1.12.1 | 1.12.1 | 0.3.2 |
| 0.2.2 | 1.12.2 | 1.12.2 | 0.3.2 |

Use the LinkML and LinkML Runtime versions declared by the selected validator
release; do not mix the pins. The Store extra is a separate compatibility
surface. Pre-release builds and new Store backends are not supported until
their CLI, incremental validation, and adapter checks pass. The table does
not promise ongoing maintenance for older validator releases.

In Runtime 1.12.2, repeated calls to
`compile_schema(path)` construct a new SchemaView. The pinned runtime's
shared method caches retain those views even after the returned bundle is
discarded. A failed compilation with an unknown root also retains a view.
Reuse the compiled bundle for repeated validation instead of compiling it
for every input. Do not clear global SchemaView caches in a shared process;
other active views may depend on them. For an application that must compile
many schemas, measure the workload in its own process and consider bounded
worker lifetimes until a supported upstream fix is available.

[Lifetime probe and measurement](bench/schema_view_lifetime.md) records the
observed pinned behavior, not a guarantee of memory consumption in other
workloads. See the [upstream issue](https://github.com/linkml/linkml/issues/3735)
and [proposed fix](https://github.com/linkml/linkml/pull/4270).

### Run the extended examples

The wheel does not install an `examples/` directory. To find the version you
installed, run `python -m pip show linkml-incremental-validator`. Download the
source distribution (`.tar.gz`) for that version from
[PyPI release history](https://pypi.org/project/linkml-incremental-validator/#history)
and extract it. From the extracted directory containing `examples/`, with
the same virtual environment active, run:

```sh
(cd examples && linkml validate --config snapshot.yaml sample.json)
(cd examples && python admission.py)
```

If you are working from a repository checkout instead, run
`python -m pip install .` at its root before running the examples.

`admission.py` uses synthetic cold-chain records and demonstrates a rejected patch and an accepted patch. To see a CLI violation, run `linkml validate --config patch.yaml --include-context patch.json` from `examples/`. That example should report `SHOP-001` and exit with status 1.

`diff_snapshots(bundle, before, after)` compares normalized snapshots by class
and LinkML identifier. It returns added, modified, and removed identities
plus an ordered batch of `Session.apply` operations. An empty batch means no
change; skip applying it. `operations=None` means a single batch cannot
faithfully reproduce the target (for example, a reorder of retained rows).
In that case rebuild the target in an isolated session. The diff never
decides whether a proposed deletion is allowed.

## Choose an entry point

| Use case | Entry point |
|---|---|
| Validate a file or snapshot once | `linkml validate` with `IncrementalValidationPlugin` |
| Apply updates or JSON Patch to an in-memory validation state | `Session` or `PatchSession` |
| Preview a change or apply a local policy before accepting it | `Gate.preview` and `Gate.submit` |
| Track violations after source changes and recover validation state | `Monitor` with an optional `Journal` |
| Compare current rules with a proposed rule set | `rule_impact` |
| Find what a proposed schema does to existing data | `schema_impact` |
| Find what an edited document broke, apart from existing findings | `snapshot_impact`, or the plugin with `mode: compare` |

The CLI validates one input at a time. For state across changes, use the Python API. Incremental evaluation limits the rules it revisits where dependencies allow it. Structural edits may require a full pass. The default monitor still checks the full source for missed changes before evaluating affected rules.

**Explicit null in CLI input.** The default JSON loader in LinkML 1.12.2
removes object keys with a null value before the plugin sees them. A JSON
snapshot can therefore pass a presence rule that would reject the same data
as YAML. In a JSON patch envelope, the loader can also remove an operation's
`"value": null` member or null-valued keys inside its payload. An `add` or
`replace` operation without the required `value` member is invalid; it does
not mean “set the value to null.”

If the distinction matters, pass the snapshot or patch envelope as a YAML
file with `linkml validate`, or pass Python dictionaries containing `None` to
the validation API or `PatchSession.apply`. These routes preserve key
presence; the schema and rules still determine whether a null value is valid.

In strict structural validation (the default), optional scalar equality
constraints apply to non-null values. Explicit presence requirements are not
relaxed. Snapshot mode with `structural="official"` delegates to LinkML's
validator, which can still reject an explicit null for these fields in 1.12.2.

This exception does not extend to optional scalar slots with `all_of`,
`any_of`, `exactly_one_of`, or `none_of` constraints. In the supported LinkML
1.12.2 configuration, an optional integer slot with one of these expressions can
be omitted, but an explicit `null` can fail validation. To clear such a slot,
remove the key (for example, use a JSON Patch `remove` operation when the key
exists) rather than replacing its value with `null`. Required slots still
cannot be omitted.

**Slot aliases.** Use serialized names in input data and JSON Pointers. For
a slot named `sku` with `alias: product_code`, declare a LinkML unique key
on `sku` and patch `/items/0/product_code`. LinkML 1.12.2 normalizes aliases:
`product-code` and `product code` both produce `product_code`. Use that
generated spelling in the document, not the literal alias. Custom rule
paths accept the slot name or the generated name. The compiler resolves
each path segment in its own class and reports the serialized path. It
rejects names that collide after normalization, aliases that shadow
another slot, dotted names and the reserved `__liv_path` field.

Recompile older bundles from the source schema and rules before reopening a
session. Loading a saved bundle does not rebind its paths. With
`structural="official"`, LinkML 1.12.2 can still require the original name
in a native rule condition before the plugin runs its checks. Use the default
strict mode for those rules.

Slots with `equals_expression` are not supported. Compilation rejects this
constraint on processed slots, including inherited slots and flat document
roots, before snapshot or patch validation. The pinned LinkML JSON Schema
validator does not evaluate these expressions either; `structural="official"`
is not a workaround. Literal equality constraints remain supported. Recompile
older bundles from their source schemas to detect omitted expressions.

Class-level `all_of`, `any_of`, `exactly_one_of`, and `none_of` are not
supported. Compilation rejects nonempty expressions on classes it processes,
including expressions inherited from ancestors and expressions on a flat document
root. This applies to the CLI plugin and to bundles built with
`compile_schema()`, including bundles passed to the optional Store adapter.
Supported slot-level expressions and native rule conditions are unchanged.
Recompile bundles built with earlier releases to check for previously omitted
class-level expressions.

Compilation also rejects `range_expression` on slots that reference a class,
including inherited slots and inlined objects. The validator normalizes those
objects into ID references and cannot enforce their value predicates. This
restriction applies to both CLI validation and bundles built with
`compile_schema()`, including bundles used by optional Store adapters. Recompile
older bundles from their source schemas; a saved bundle cannot recover a
predicate lost during compilation.

The compiler also rejects `has_member` and `all_members` on multivalued
class-reference slots, including inlined objects, non-inlined IDs, inherited
slots, and flat document roots. It cannot safely retain these membership
predicates when replacing the collection with ID edges. Ordinary scalar-list
membership constraints remain supported; use LinkML's built-in validator
without this plugin for reference collection membership. Recompile saved
bundles from their source schemas to detect previously omitted constraints.

Direct `any_of`, `all_of`, `exactly_one_of`, and `none_of` expressions on a
single non-inlined class ID retain the rules and null behavior of the generated
LinkML schema. For example, an optional slot may be omitted, but the generated
schema can still reject an explicit null. The compiler rejects these expressions
on inlined and multivalued class references rather than dropping them. Recompile
saved bundles from their source schemas to apply these checks.

**Additional keys.** If a class declares `extra_slots`, the validator uses
the additional-property schema generated by LinkML 1.12.2. For example,
`extra_slots: {range_expression: {range: integer}}` accepts an extra
`count: 1` but rejects `count: "1"`. It follows the generated schema for
explicit nulls. Declared fields keep their own constraints. Without an
explicit policy, classes stay closed.

Use scalar ranges for typed extras. Compilation rejects direct class
references and `equals_expression` on extra keys. A dynamic key cannot
serve as a declared rule path or an indexed reference. The internal
`__liv_path` identifier remains reserved on records without an ID.
Recompile saved bundles from the source schema to pick up this change.
A collection root that permits extra keys now keeps its own row in the
document layout. Use the original document with `PatchSession` or
`flatten` rather than reusing rows from an older flat bundle.

A slot targeting an empty class with `class_uri: linkml:Any` keeps its
value in the parent record. It does not create a child record or a reference.
The pinned LinkML 1.12.2 schema accepts JSON scalars and open objects here.
For an array of values, declare `multivalued: true`. A single-valued slot
does not accept an array. The generated schema still governs nulls and
required keys.

You can test presence or count values. The compiler rejects typed comparisons,
unique keys and `distinct` on these opaque values. Do not give the marker
class fields, inheritance or rules. For those shapes use the built-in LinkML
validator without this plugin. Recompile saved bundles to apply the new layout.

For LinkML Store, verify that your backend preserves JSON types before
relying on this check. In a LinkML Store 0.3.2 DuckDB collection, both
the Boolean `false` and the string `"false"` came back as the string
`"false"` before the adapter read them. Validate the original typed
document if the distinction matters. The plugin cannot recover the
original type from that string.

The compiler rejects multivalued inline maps whose item class has a
`key: true` slot but no `identifier: true` slot. LinkML can use the key
within the map; the incremental validator does not treat it as a global
identifier. To keep the map, use LinkML's built-in validator without this
plugin. If you control both the schema and the data, set
`inlined_as_list: true` and pass an array with an explicit key in each item.
Recompile saved bundles from their source schemas to apply this check.

Custom rules allow string literals for enum slots with no enumerated
permissible values and no enum composition. The pinned JSON Schema generator
validates these slots as strings; this does not establish membership in an
external ontology. Explicit finite enums and composed enum literal checks retain
their existing restrictions. Recompile saved bundles to use this behavior.

### Standalone first, storage agnostic, optional integrations

- Start in memory. Add the standard-library `SQLiteJournal` only if local history and restart recovery are needed.
- Keep validation rules separate from storage. Source reads use the `Source` protocol; persisted validation history uses the `Journal` protocol.
- Install `.[store]` for the LinkML Store adapter or `.[telemetry]` for optional OpenTelemetry integration. Importing the library does not start a listener, poller, or background worker.

The standalone example uses Python's SQLite support without LinkML Store. It reopens the same journal in separate processes. Run the following from the same extracted source directory or checkout, with a fresh journal path:

```sh
journal_dir="$(mktemp -d)"
(cd examples && for step in 0 1 2 3 3; do python standalone.py "$step" "$journal_dir/history.sqlite"; done)
```

The last repeated step should not add a duplicate transition. The journal records validation history, not authoritative source data. Use one writer per stream and a stable source position or a known stable snapshot.

## Operations and integrations

- **Admission:** `Gate` owns its session. `preview` does not commit; `submit` reevaluates the patch and commits only an allowed change to memory. The host owns source transactions, authorization, and write-time version checks. Audit mode does not commit through the gate.
- **Coverage:** A result can be unknown or held rather than valid or resolved. Scoped reads cover roots and reachable data, not global uniqueness or every incoming reference. An unevaluated violation is not a resolved violation.
- **Change delivery:** Call `Monitor.refresh` after source commit, directly or through `events.ChangeAdapter`. The host supplies consistent, ordered positions and handles retries and reconciliation. Use `trusted_feed=True` only when the feed is complete for that scope; periodic reconciliation is still useful. If a trusted-feed lookup returns a row whose identifier does not match the requested key, the monitor holds without acknowledging the position; fix the adapter and reconcile before proceeding.
- **Recovery:** Keep journal streams separate for distinct datasets, schemas, policies, and scopes. Checkpoints can contain source values; protect them and set retention accordingly. A journal failure may require reopening. Do not acknowledge an input as durable if its position has not been committed. The journal is not a substitute for a source change log. Use JSON-compatible cursor values, or tuples of such values: new journal records preserve tuple positions on restore. An older journal may need one fresh rebuild for a tuple position; older package versions can read the new records but may rebuild for those positions.
- **Optional Store adapter:** See `examples/store_demo.py` and `examples/restart.py`. Store adapters live in `linkml_incremental_validator.store`; the demo uses DuckDB through LinkML Store. Neither is required for standalone validation.
- **Store listener:** Call `StoreListener.flush(previous=..., position=...)` after commit. A fallback scan requires the last acknowledged predecessor and a snapshot at the announced position. It holds if the source moves; call `Monitor.reconcile()` explicitly to catch up.
- **Policy and telemetry:** Waivers are scoped and can expire; the host schedules expiration checks and handles authorization. `Metrics` can accept an OpenTelemetry meter; exporters and endpoints belong to the host.

If a candidate has no changes, call
`gate.baseline_decision(expected_revision=gate.revision)` to inspect the
current approved state and policy without advancing the revision or writing
to the ledger. It uses current waiver expiry. A strict policy can reject an
unchanged invalid baseline; a no-new-errors policy may allow its existing
findings, so inspect both `assessment` and `action`. The original
`Gate.baseline` remains the initialization report.

The `no_new_errors` policy identifies a finding by rule and record. A record
that already has a duplicate-key finding stays "unchanged" when it moves to a
different conflict, so that policy can allow the new conflict. Conversely,
reordering rows can move the finding to another record and cause a rejection.
Use `snapshot_impact` when a review must tell those conflicts apart.

The `repair` policy lets a dataset with structural defects improve in steps.
It allows an edit that removes at least one defect and adds none, and reports
progress in `repair`. Coverage stays partial and rules stay unevaluated until
the last defect is gone. See [admission control](https://github.com/brody-0125/linkml-incremental-validator/blob/main/docs/admission-control.md)
for how findings revealed by the last repair are handled.

## Verify locally

```sh
python -m pip install '.[test]'
python -m pip check
python -m pytest -q -rs tests
sh tests/public-check.sh
python bench/differential.py
python bench/patch.py
```

Use a separate environment with `.[test,store,telemetry]` for the optional integration tests and `python bench/recovery.py`. See [development guidelines](AGENTS.md) and the [upstream test fixture sources and license](tests/public/SOURCES.md).

## License

This project is distributed under the [Apache License 2.0](LICENSE).
See [third-party notices](THIRD_PARTY_NOTICES.md) for the upstream test fixtures.
See [the changelog](CHANGELOG.md) for changes by version.
See [release instructions](RELEASING.md) for how to build and check distribution files.

### Measuring validation work

`Gate.preview` and `Gate.submit` return an additive `cost` field. It
separates candidate initialization, candidate evaluation (which can fall back
to a full pass), shadow replay after acceptance, and restoration after preview
or rejection. The total sums these phases only. A rule visit is a row–rule
pair reached by the engine; a predicate check evaluates a `when`, while a rule
body is an assertion or uniqueness-key evaluation after its guard passes.
These counts do not measure structural validation, index maintenance, copying,
or elapsed time. Existing `stats` and report `evaluated` keep their meanings.

To measure caller-owned setup separately, wrap it in
`with measure_rule_work() as baseline_cost:` (import from the package root).
An enclosing measurement also includes the work of any nested Gate call; do
not add the two overlapping totals.

PatchSession-backed Gate operations start with an isolated copy of the approved
validation state, not a new baseline pass. A structural or otherwise non-local
patch can still trigger full candidate evaluation. Copying still costs time
and memory proportional to state size; zero setup rule visits is not zero
setup cost. An empty flat PatchSession document (`{}`) reports a structural
`DOCUMENT` finding in every mode. A strict Gate rejects a patch that would
produce this document and retains the approved revision. Flat candidates with
unknown collections or missing identifiers also return structural findings.
An invalid JSON Patch operation still raises and leaves the previous state intact.

In a rule file, `required_key` checks whether a key is present, not whether
its value is nonempty. A dotted path follows references and matches if at
least one reachable record has the terminal key. An absent or empty
intermediate reference reaches no records. Unlike `exists`, a present key
with an empty list still matches. Structural validation remains separate.

In native LinkML rule conditions, `value_presence` takes precedence over
`required` on the same slot. A key with an explicit null counts as present if
the slot allows null structurally. `ABSENT` requires the key to be missing.
These per-slot semantics match the pinned LinkML JSON Schema validator for
optional scalar slots. Custom rules still use the original `exists` behavior.
Recompile saved bundles to apply the change.

To validate independent alternatives, call `Session.fork()` or
`PatchSession.fork()` before changing the parent. Each fork starts at the
parent's revision and owns its document or records, reverse references,
findings and mutable indexes. The compiled bundle and validators are shared
read-only. Do not race fork creation with a write; session methods are not
synchronized. There is no merge-back or storage transaction. Re-submit the
selected edits to the parent using the revision captured when forking.
