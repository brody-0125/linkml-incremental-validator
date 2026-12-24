# SchemaView lifetime probe

This probe observes the installed LinkML Runtime through the public
`compile_schema(path)` entry point. It does not modify runtime caches or
assert a stable memory budget. Run each case in a fresh Python process
from the repository root (or the matching extracted source distribution):

```sh
python -m pip install '.[test]'
for count in 1 10 50; do
  python bench/schema_view_lifetime.py --mode valid --count "$count"
  python bench/schema_view_lifetime.py --mode missing-root --count "$count"
done
```

The probe uses the existing synthetic `examples/cold-chain.yaml` schema
for both modes. It compiles an already constructed caller-owned view to
establish a reference bundle, then observes newly constructed views via
weak references only. It distinguishes direct creations by the public
compiler from additional runtime helper views. The invalid-root case
catches the expected exception without storing its traceback. The
constructor is restored before garbage collection, and no cache is cleared.
The probe verifies equivalent successful bundles and a usable caller-owned
view after the observation. It uses Python stack-frame inspection to identify
the direct constructor call and was tested on CPython.

## Observations

On Linux x86-64, CPython 3.12.16, LinkML and Runtime 1.12.2, PyYAML 6.0.5;
downstream base a09994b plus the diagnostic only. Each row is one fresh
process with explicit garbage collection after the calls. The traced
current delta is Python allocations tracked by tracemalloc after collection,
relative to the warmed control; it is not process RSS or an estimate for
production data. Tracemalloc and the weak-reference list have overhead.

| Mode | Calls | Direct views retained / constructed | All views retained / constructed | Current traced delta (bytes) |
| --- | ---: | ---: | ---: | ---: |
| Valid | 1 | 1 / 1 | 5 / 5 | 944775 |
| Valid | 10 | 10 / 10 | 50 / 50 | 9408795 |
| Valid | 50 | 50 / 50 | 250 / 250 | 46871961 |
| Missing root | 1 | 1 / 1 | 1 / 1 | 222859 |
| Missing root | 10 | 10 / 10 | 10 / 10 | 2220102 |
| Missing root | 50 | 50 / 50 | 50 / 50 | 11093914 |

The [raw JSONL measurements](schema_view_lifetime.jsonl) include peak traced
allocations. Every successful compile returned the same bundle; every missing-root
call raised the expected error. The caller-owned view remained usable in
all six runs. These observations reproduce a retention path at the pinned
dependency, not a repaired dependency.

The compatibility test runs each mode with three calls in a subprocess.
It records the known pinned behavior rather than making retained views a
desired contract. Reassess the expectation when upgrading to a released
upstream fix; in addition, verify caller-owned views, mutation and held
method behavior, and the optional Store lane before announcing support.
The proposed upstream change is not installed or benchmarked here.
