# Full versus incremental LinkML validation

Run [the paired benchmark](../bench/change_matrix.py) on Linux from a checkout
with the base package installed:

```sh
python bench/change_matrix.py --sizes 1000 --percent 1 --rounds 20
```

For a larger sweep, run one size at a time with `--sizes 10000`, `100000`
or `1000000` and `--percent 0.01 0.1 1 10`. Check available memory first.
Counts round up to whole rows with a minimum of one. The generator uses
zero, one or two profile references per reading. It replaces temperature
values, appends records or removes rows in descending index order.

Each trial creates fresh gates and alternates execution order. A mismatch
in report, delta, action or approved snapshot stops the run. Timings cover
submission, including policy and patch handling. Setup is separate and
excludes fixture generation and schema compilation. There are no external
source reads or journal writes. CPU and setup are medians. Wall p95 uses
nearest rank. Linux RSS is a cumulative process high-water mark shared
across trials, unsuitable for comparing individual modes.

## Local sample

Python 3.12.16, 1,000 readings, 10 edits, 20 pairs per case.
[Raw measurements](../bench/change_matrix_sample.jsonl) include CPU,
setup, RSS and rule visits. All 180 pairs agreed.

| References | Edit | Full p50 (ms) | Incremental requested p50 (ms) | Actual strategy |
| ---: | --- | ---: | ---: | --- |
| 0 | replace | 15.89 | 6.82 | incremental |
| 0 | add | 15.79 | 22.35 | full |
| 0 | remove | 15.71 | 22.68 | full |
| 1 | replace | 21.02 | 11.72 | incremental |
| 1 | add | 21.97 | 33.87 | full |
| 1 | remove | 21.14 | 33.13 | full |
| 2 | replace | 27.57 | 15.51 | incremental |
| 2 | add | 27.97 | 45.11 | full |
| 2 | remove | 27.29 | 44.04 | full |

Leaf replacements reduced rule work here. Structural edits fell back to full
evaluation and can cost more than starting in full mode. Measure your own
reference fan-out and edit mix before selecting a strategy.
