"""Compare full and incremental JSON Patch admission on Linux."""
import argparse
import json
import math
from pathlib import Path
import resource
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns

import yaml
from dependency import case
from linkml_incremental_validator import Gate, PatchSession, compile_schema


def fixture(size, refs):
    schema = yaml.safe_load((Path(__file__).resolve().parents[1] / "examples/cold-chain.yaml").read_text())
    fields = schema["classes"]["Reading"]["attributes"]
    data = case(size)
    if refs == 0:
        del fields["profile"]
        for row in data["readings"]:
            del row["profile"]
    if refs == 2:
        fields["backup"] = dict(fields["profile"])
        for row in data["readings"]:
            row["backup"] = "other" if row["profile"] == "shared" else "shared"
    rules = [{"id": "max", "target": "Reading", "message": "Too hot",
              "assert": {"le": [{"path": "temperature"}, {"path": "profile.max_c"} if refs else {"value": 8}]}}]
    if refs == 2:
        rules.append({"id": "min", "target": "Reading", "message": "Too cold",
                      "assert": {"ge": [{"path": "temperature"}, {"path": "backup.min_c"}]}})
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "schema.yaml"
        path.write_text(yaml.safe_dump(schema))
        return compile_schema(path, rules={"rules": rules}), data


def edits(data, count, op):
    changes = []
    for i in range(count):
        if op == "add":
            changes.append(dict(op=op, path="/readings/-",
                                value=dict(data["readings"][i], id=f"new{i}", temperature=10)))
        elif op == "remove":
            changes.append(dict(op=op, path=f"/readings/{count-i-1}"))
        else:
            changes.append(dict(op=op, path=f"/readings/{i}/temperature", value=10))
    return changes


def run(bundle, data, changes, mode):
    start = perf_counter_ns()
    gate = Gate(PatchSession(bundle, data, mode=mode))
    setup = perf_counter_ns() - start
    cpu = process_time_ns()
    start = perf_counter_ns()
    result = gate.submit(changes, expected_revision=0)
    elapsed = perf_counter_ns() - start
    cpu = process_time_ns() - cpu
    measurements = (setup, elapsed, cpu, result["cost"]["total"]["ruleVisits"])
    return measurements, result["stats"]["strategy"], (
        result["report"], result["delta"], result["action"], gate.snapshot()
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[1000])
    parser.add_argument("--percent", nargs="+", type=float, default=[1])
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    if min(args.sizes) < 1 or args.rounds < 1 or not all(0 < p <= 100 for p in args.percent):
        parser.error("positive sizes and rounds required, percentage in (0, 100]")
    for size in args.sizes:
        for refs in (0, 1, 2):
            bundle, data = fixture(size, refs)
            for percent in args.percent:
                count = max(1, math.ceil(size * percent / 100))
                for op in ("replace", "add", "remove"):
                    changes = edits(data, count, op)
                    pair = {"full": [], "incremental": []}
                    for trial in range(args.rounds):
                        previous = None
                        for mode in list(pair)[::1 if trial % 2 else -1]:
                            measures, strategy, verdict = run(bundle, data, changes, mode)
                            if previous is not None and verdict != previous:
                                raise RuntimeError((size, refs, count, op, trial))
                            previous = verdict
                            pair[mode].append((*measures, strategy))
                    for mode, rows in pair.items():
                        setup, wall, cpu, visits, strategies = zip(*rows)
                        print(json.dumps(dict(
                            size=size, refs=refs, percent=percent, count=count, op=op,
                            mode=mode, strategies=sorted(set(strategies)), rounds=args.rounds,
                            setup_ns=median(setup), p50_ns=median(wall),
                            p95_ns=sorted(wall)[math.ceil(.95 * len(wall)) - 1],
                            cpu_ns=median(cpu), visits=median(visits),
                            process_peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                        )), flush=True)


if __name__ == "__main__":
    main()
