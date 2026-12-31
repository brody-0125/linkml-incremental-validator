# Changelog

Notable changes to this project are recorded here. The format follows
[Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/) and version numbers
follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Try JSON Patch admission with `python -m linkml_incremental_validator.demo` using the bundled schema and rules.

### Changed

- Document the Runtime 1.12.2 SchemaView retention limitation during repeated successful or failed schema compilation.
- Document how to preserve explicit null values when LinkML 1.12.2's default JSON CLI loader would remove them.

### Fixed

- Resolve LinkML slot aliases consistently in identifiers, inline collections, references and rules. Recompile saved bundles to avoid missed or spurious duplicate keys.

- Honor explicit LinkML `extra_slots` in snapshots and JSON Patch. Recompile affected bundles. Collection roots that accept extra keys now retain their root row.

- Preserve scalar and open-object values in slots that use an empty `linkml:Any` marker class. Recompile saved bundles to use the generated value schema instead of a class reference.

- Reject unsupported key-only inline maps during compilation instead of validating them as arrays.
- Match LinkML rule conditions by key presence, giving `value_presence` precedence over `required`.
- Preserve direct boolean expressions on single non-inlined class IDs and reject unsupported inlined or multivalued reference expressions.
- Reject `range_expression` on class-reference slots at compilation instead of silently dropping the constraint during ID normalization.
- Reject unsupported class-level LinkML boolean expressions at compilation, including inherited expressions and expressions on flat document roots, instead of silently omitting them.
- Reject `equals_expression` on processed slots during compilation instead of silently omitting the constraint.

- Reject unsupported `has_member` and `all_members` constraints on class-reference collections at compilation instead of silently dropping membership predicates.

- Allow string rule literals for non-composed enums without enumerated permissible values while preserving finite enum checks.

## [0.2.3] - 2026-12-20

### Fixed

- Accept explicit null for optional scalar slots with LinkML equality constraints in strict validation, without weakening required or non-null checks.

## [0.2.2] - 2026-12-20

### Changed

- Update the paired LinkML and LinkML Runtime requirements to 1.12.2. The optional LinkML Store requirement remains 0.3.2.

### Fixed

- Evaluate dotted `required_key` rules against referenced records instead of treating the path as a field name.

## [0.2.1] - 2026-12-19

### Changed

- Journal records now retain tuple position shapes on restore, without rewriting older records. An unmarked legacy tuple may rebuild once after upgrade; older readers can still read these records but may rebuild for tuple positions.
- Publish the tested distributions to PyPI when a stable GitHub release is published.

### Fixed

- Report missing row identifiers and malformed collections in flat JSON Patch results instead of raising from the path index.
- Hold Store listener fallback scans when the source is not at the announced batch position.
- Report a structural finding for an empty flat JSON Patch document in every validation mode, allowing admission to reject it without raising an exception.
- Keep local operation metrics complete when an optional OpenTelemetry instrument fails.
- Hold trusted-feed updates without advancing the monitor when a fetched row identifier does not match its requested key.
- Hold replayed change events when the source position cannot be read, without advancing the revision or journal.
- Keep scoped refreshes bound to the event’s source position; hold if the source advances instead of acknowledging a later position.

## [0.2.0] - 2026-12-17

### Added

- `Gate.preview()` and `Gate.submit()` report rule work by phase: candidate initialization, evaluation, shadow replay, and restoration. Use `measure_rule_work()` to measure caller-owned setup separately. Existing counters keep their original meaning. ([#9](https://github.com/brody-0125/linkml-incremental-validator/pull/9))
- `Session.fork()` and `PatchSession.fork()` create independent candidates at the current revision. The compiled schema and validators are shared read-only; there is no automatic merge-back or thread-safety guarantee. ([#11](https://github.com/brody-0125/linkml-incremental-validator/pull/11))
- `diff_snapshots()` identifies added, modified, and removed records by class and identifier. It returns a batch only when it can reproduce the target without rebuilding. ([#12](https://github.com/brody-0125/linkml-incremental-validator/pull/12))
- `Gate.baseline_decision()` evaluates the approved state and current policy without advancing the revision or changing the ledger. ([#13](https://github.com/brody-0125/linkml-incremental-validator/pull/13))
- Reproducible synthetic benchmarks cover reference-driven invalidation, journal compaction, and checkpoint recovery. The compaction model is experimental and does not change production journal behavior. ([#14](https://github.com/brody-0125/linkml-incremental-validator/pull/14), [#15](https://github.com/brody-0125/linkml-incremental-validator/pull/15), [#16](https://github.com/brody-0125/linkml-incremental-validator/pull/16))

### Changed

- PatchSession-backed gates reuse approved validation state in an isolated copy instead of reevaluating the baseline for every submission. Structural edits can still trigger full evaluation. ([#10](https://github.com/brody-0125/linkml-incremental-validator/pull/10))
- Checkpoint recovery reuses reports produced during replay. The local benchmark did not show a consistent startup speedup.

### Fixed

- Failed checkpoint recovery no longer exposes partially reconstructed in-memory state. ([#16](https://github.com/brody-0125/linkml-incremental-validator/pull/16))

## [0.1.0] - 2026-12-17

### Added

- Initial public source baseline: a standalone Python library and external LinkML Validator plugin for incremental validation, JSON Patch, admission policies, and violation history. LinkML Store and OpenTelemetry are optional integrations.

[Unreleased]: https://github.com/brody-0125/linkml-incremental-validator/compare/v0.2.3...HEAD
[0.2.3]: https://github.com/brody-0125/linkml-incremental-validator/compare/v0.2.2...v0.2.3
[0.2.2]: https://github.com/brody-0125/linkml-incremental-validator/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/brody-0125/linkml-incremental-validator/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/brody-0125/linkml-incremental-validator/compare/56e951a9c1e19fa245c961b71179f4f310dc75e2...v0.2.0
[0.1.0]: https://github.com/brody-0125/linkml-incremental-validator/tree/56e951a9c1e19fa245c961b71179f4f310dc75e2
