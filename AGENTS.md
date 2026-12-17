# Development guidelines

## Standalone first

- Keep the base install usable for CLI and Python validation, JSON Patch, impact analysis, admission, violation tracking, and local SQLite history.
- Do not introduce file writes, connections, subscriptions, or background work on import or plugin construction.
- Keep domain-specific constraints in schema, rule, policy, and test files rather than in the engine.

## Storage agnostic

- Use `Source.snapshot` and `Source.fetch` for input and `Journal.records` and `Journal.append` for history. Inject optional snapshot hydration as a callback.
- Keep database queries, pagination, transactions, listener handling, and storage-specific exceptions in adapters.
- Compare equivalent normalized inputs, rules, scopes, positions, and policies across adapters. Cover nulls, missing values, duplicate IDs, deletes, and reference changes.
- Do not treat incomplete or stale observations as valid, or mark an unevaluated violation resolved. Scoped evidence does not imply global integrity.
- Append each journal record atomically. A failed write must not acknowledge an unconfirmed position. Test failures immediately before and after a write, then restart and check for duplicate transitions.

## Optional integrations

- Keep LinkML Store and OpenTelemetry in their respective extras. Do not import or re-export optional modules from the package root or core.
- The host controls post-commit delivery, retries, reconciliation, expiration, and notifications. Missing optional dependencies should produce an actionable error when the integration is requested.
- Telemetry failures must not change validation verdicts.

## Change history

- Follow [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/) and the [maintainer workflow](CONTRIBUTING.md#changelog-and-releases).
- In the same PR as a user-visible change, add a concise English entry to `[Unreleased]` in `CHANGELOG.md`; use the appropriate category. Skip routine refactors, tests, and formatting with no user-visible effect.
- Keep entries about behavior, compatibility, and limitations rather than commit history. Do not move or rewrite released entries for a normal change.
- Prepare releases on a separate branch and use a PR. Do not push directly to `main`, tag, or publish without authorization.

## Verification

- In one environment install `.[test]`, run `python -m pip check`, `python -m pytest -q -rs tests`, and `sh tests/public-check.sh`. Confirm that skipped tests really require an optional feature.
- In a separate environment install `.[test,store,telemetry]`, run the dependency and test checks again, then run `python bench/recovery.py`.
- For validation or dependency-index changes, run `python bench/differential.py` and `python bench/patch.py`. Report setup, evaluation, source reads, and journal writes separately when measuring performance.
- Document changes to behavior and installation in the README. Do not assign a new release number or publish without explicit direction.
