"""Compare rule-work, elapsed time and traced allocation on synthetic references."""

import argparse
import json
import platform
import tracemalloc
from pathlib import Path
from time import perf_counter_ns

from linkml_incremental_validator import Gate, PatchSession, compile_schema, measure_rule_work


def case(size):
    return {
        "profiles": [dict(id="shared", min_c=2, max_c=8), dict(id="other", min_c=0, max_c=8)],
        "readings": [
            dict(id=f"r{i}", profile="shared" if i % 4 == 0 else "other", temperature=5)
            for i in range(size)
        ],
    }


CASES = {
    "leaf": [dict(op="replace", path="/readings/0/temperature", value=9)],
    "shared": [dict(op="replace", path="/profiles/0/max_c", value=4)],
    "add": [dict(op="add", path="/readings/-", value=dict(id="new", profile="other", temperature=9))],
    "remove": [dict(op="remove", path="/readings/0")],
}


def trial(bundle, data, ops, mode, warm, memory=False):
    if memory:
        tracemalloc.start()
    try:
        t0 = perf_counter_ns()
        with measure_rule_work() as baseline:
            gate = Gate(PatchSession(bundle, data, mode=mode))
        t1 = perf_counter_ns()
        if warm:
            gate.preview([], expected_revision=0)
        t2 = perf_counter_ns()
        result = gate.submit(ops, expected_revision=0)
        t3 = perf_counter_ns()
        record = dict(
            setup_ns=t1-t0, operation_ns=t3-t2, setup=baseline,
            cost=result["cost"], strategy=result["stats"]["strategy"],
        )
        if memory:
            record = {"peak_traced_bytes_including_setup": tracemalloc.get_traced_memory()[1]}
        return record, (result["report"], result["delta"], result["action"], gate.snapshot())
    finally:
        if memory:
            tracemalloc.stop()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--sizes", type=int, nargs="+", default=[100, 1000])
    p.add_argument("--rounds", type=int, default=3)
    a = p.parse_args()
    if min(a.sizes) < 1 or a.rounds < 1:
        p.error("sizes and rounds must be positive")
    here = Path(__file__).resolve().parent
    bundle = compile_schema(here.parent / "examples/cold-chain.yaml", rules=here / "dependency-rules.yaml")
    print(json.dumps({"python": platform.python_version(), "platform": platform.platform()}))
    for size in a.sizes:
        data = case(size)
        for name, ops in CASES.items():
            for warm in (False, True):
                for trial_id in range(a.rounds):
                    pair = {}
                    modes = ("full", "incremental") if trial_id % 2 else ("incremental", "full")
                    for mode in modes:
                        record, verdict = trial(bundle, data, ops, mode, warm)
                        mem, check = trial(bundle, data, ops, mode, warm, memory=True)
                        assert check == verdict
                        pair[mode] = verdict
                        print(json.dumps(dict(size=size, case=name, warm=warm, trial=trial_id, mode=mode, **record, **mem)))
                    assert pair["full"] == pair["incremental"], (size, name, warm)


if __name__ == "__main__":
    main()
