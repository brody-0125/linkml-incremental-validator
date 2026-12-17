# Checkpoint recovery profiling

    python bench/checkpoint_recovery.py > checkpoint-recovery.jsonl

Compare the original report-recomputation path, report reuse, and replay
starting at the first snapshot. All use the same synthetic 100-entry
checkpoint interval. Verify identical recovered records, findings, active
and closed ledger entries, revision, source position, and retained history.
Measure elapsed time and peak traced Python allocation on separate runs.
This does not measure database startup, file-cache effects or physical crash
durability. All journal records still undergo integrity checks. A failed
recovery is not published to the in-memory monitor state.

The genesis reference reads every entry and replays each stored operation.
Checkpoint entries store snapshots instead of operations, so the reference
restores those snapshots and verifies their report hashes; it cannot
reconstruct omitted source operations.
