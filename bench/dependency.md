# Referenced-record rule-work benchmark

Run from the repository root after installing the base package:

    python bench/dependency.py --sizes 100 1000 --rounds 3 > dependency.jsonl

The synthetic dataset uses one shared profile referenced by one in four rows.
The cases edit one leaf, change the shared profile's maximum, add a row,
and remove a row. Full-mode and incremental-mode Gates must return identical
reports, deltas, decisions, and approved snapshots for each pair. The cold
variant has no prior Gate operation; the warm variant performs a no-op preview
outside the measured operation. Every case starts from the same approved
data. Mode ordering alternates by trial.

Setup and operation timings are separate. Measure peak traced Python
allocation in a separate run, including setup, not as process RSS. Rule counts
exclude non-rule work; JSON Patch structural additions and removals may fall
back to full evaluation even in incremental mode. These are synthetic local
observations, not service latency or a performance guarantee.
