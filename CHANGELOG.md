# Changelog

## [0.2.0]

### Added

- `Gate.preview()` and `Gate.submit()` report rule work by phase: candidate initialization, evaluation, shadow replay, and restoration. Use `measure_rule_work()` to measure caller-owned setup separately. Existing counters keep their original meaning. ([#9](https://github.com/brody-0125/linkml-incremental-validator/pull/9))
- `Session.fork()` and `PatchSession.fork()` create independent candidates at the current revision. The compiled schema and validators are shared read-only; there is no automatic merge-back or thread-safety guarantee. ([#11](https://github.com/brody-0125/linkml-incremental-validator/pull/11))
- `diff_snapshots()` identifies added, modified, and removed records by class and identifier. It returns a batch only when it can reproduce the target without rebuilding. ([#12](https://github.com/brody-0125/linkml-incremental-validator/pull/12))
- `Gate.baseline_decision()` evaluates the approved state and current policy without advancing the revision or changing the ledger. ([#13](https://github.com/brody-0125/linkml-incremental-validator/pull/13))
- Reproducible synthetic benchmarks cover reference-driven invalidation, journal compaction, and checkpoint recovery. The compaction model is experimental and does not change production journal behavior. ([#14](https://github.com/brody-0125/linkml-incremental-validator/pull/14), [#15](https://github.com/brody-0125/linkml-incremental-validator/pull/15), [#16](https://github.com/brody-0125/linkml-incremental-validator/pull/16))

### Changed

- PatchSession-backed gates reuse approved validation state in an isolated copy instead of reevaluating the baseline for every submission. Structural edits can still trigger full evaluation. ([#10](https://github.com/brody-0125/linkml-incremental-validator/pull/10))
- Checkpoint recovery reuses reports produced during replay and publishes reconstructed state only after verification. The local benchmark did not show a consistent startup speedup. ([#16](https://github.com/brody-0125/linkml-incremental-validator/pull/16))

## 0.1.0

Initial public source: a standalone Python library and external LinkML Validator plugin for incremental validation, JSON Patch, admission policies, and violation history. LinkML Store and OpenTelemetry are optional integrations.

[0.2.0]: https://github.com/brody-0125/linkml-incremental-validator/releases/tag/v0.2.0
