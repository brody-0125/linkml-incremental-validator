"""One and three purchases. Measure session creation separately from reuse."""
import os, time, statistics, json
from pathlib import Path
from linkml_incremental_validator import compile_schema, PatchSession

os.chdir(Path(__file__).resolve().parents[1] / "examples")
bundle = compile_schema("native.yaml")
for n in (1, 3, 4):
    data = {"purchases": [dict(id=str(i), kind="new", shop="S", code=str(i)) for i in range(n)]}
    for mode in ("auto", "incremental", "full"):
        costs = []
        for j in range(31):
            start = time.perf_counter_ns()
            s = PatchSession(bundle, data, mode=mode)
            mid = time.perf_counter_ns()
            r = s.apply([dict(op="replace", path="/purchases/0/kind", value="paid")], expected_revision=0)
            end = time.perf_counter_ns()
            assert not r["report"]["conforms"]
            if j:
                costs.append(((mid-start)/1e6, (end-mid)/1e6, (end-start)/1e6))
        print(json.dumps(dict(n=n, mode=mode, strategy=r["stats"]["strategy"],
                              medians=list(map(statistics.median, zip(*costs))))))
