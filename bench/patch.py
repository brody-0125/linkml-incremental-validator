import os, yaml, json, time, statistics, random
from copy import deepcopy
from pathlib import Path
import jsonpatch
from linkml_incremental_validator import (
    PatchSession,
    compile_schema,
    read,
    flatten,
    validate,
)
from linkml_incremental_validator.engine import validators

os.chdir(Path(__file__).resolve().parents[1])
p = Path("tests/public")
d = yaml.safe_load((p / "book02.yaml").read_text())
b = compile_schema(p / "models.yaml", "shop", "examples/reviews.yaml")
cat = read("examples/countries.json")
path = "/all_book_series/0/books/0/reviews/1/rating"
checks = validators(b)
for size in [2, 100, 5000]:
    data = deepcopy(d)
    reviews = data["all_book_series"][0]["books"][0]["reviews"]
    reviews.extend({"rating": 3} for _ in range(size - 2))
    for mode in ["auto", "incremental", "full"]:
        start = time.perf_counter_ns()
        s = PatchSession(b, data, catalog=cat, mode=mode)
        init = (time.perf_counter_ns() - start) / 1e6
        t = []
        for i in range(21):
            op = [dict(op="replace", path=path, value=3 if i % 2 else 9)]
            start = time.perf_counter_ns()
            out = s.apply(op, expected_revision=i)
            if i:
                t.append((time.perf_counter_ns() - start) / 1e6)
            assert out["report"]["conforms"] == bool(i % 2)
        print(
            json.dumps(
                dict(
                    size=size,
                    mode=mode,
                    init=init,
                    median=statistics.median(t),
                    stats=out["stats"],
                )
            ),
            flush=True,
        )
rng = random.Random(144)
s = PatchSession(b, d, catalog=cat, mode="incremental")
strategies = {}
for i in range(1000):
    k = rng.randrange(10)
    base = "/all_book_series/0/books/0/reviews/"
    op = [dict(op="replace", path=path, value=rng.randrange(9))]
    if k == 0:
        op = [{"op": "move", "from": base + "0", "path": base + "1"}]
    if k == 1:
        op = [
            dict(
                op="replace",
                path="/all_book_series/0/creator/from_country",
                value=rng.choice(["USA", "Missing"]),
            )
        ]
    if k == 2:
        op = [
            dict(
                op="replace",
                path="/all_book_series/0/books/0/price",
                value=rng.choice([8.5, "bad"]),
            )
        ]
    d = jsonpatch.apply_patch(d, op)
    result = s.apply(op, expected_revision=i)
    m = result["stats"]["strategy"]
    strategies[m] = strategies.get(m, 0) + 1
    assert s.snapshot() == d and result["report"] == validate(
        b, flatten(b, d, cat), _checks=checks
    ), i
print(json.dumps(dict(batches=1000, strategies=strategies, mismatches=0)))
