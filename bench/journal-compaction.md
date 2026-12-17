# Hot journal suffix and preserved archive experiment

    python bench/journal_compaction.py --events 1000 10000 --interval 100

This experiment does not change production journals. It partitions an
already verified stream at its latest checkpoint into a hot suffix and an
immutable audit archive. It retains original sequence numbers, position
tokens, lifecycle deltas, reports and digest links. History still joins
archive and suffix; a complete audit must verify both. Startup can check
just the suffix only if the generation manifest is already trusted and
durably bound to the authoritative head. Plain hashes do not authenticate an
attacker-writable manifest, and a missing archive is an audit incident.

Production acceptance would require a single-writer, compare-and-swap
publication step for (archive ID, suffix ID, manifest), durable writes before
publishing, and keeping the old generation until publication is durable.
Retries should use stable generation identifiers; interrupted publication
must leave one readable generation. The benchmark models the publication
boundary in memory; it does not claim physical crash durability, reclaimed
disk space, or support for any specific storage backend.

The sample timings report one local run, cold archive plus hot suffix bytes
are retained, and the comparison is against existing checkpoint-based
recovery that reads the full journal, not replay from genesis.
