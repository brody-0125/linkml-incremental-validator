from linkml_incremental_validator.store import StoreSource
"""Measure Store reads separately from gate candidate evaluation."""

import os, json, statistics, time
from pathlib import Path
from linkml_store import Client
from linkml_runtime.utils.schemaview import SchemaView
from linkml_incremental_validator import Gate, Session, compile_schema

os.chdir(Path(__file__).resolve().parents[1] / "examples")
b = compile_schema("cold-chain.yaml", rules="cold-rules.yaml")
db = Client().attach_database(
    "duckdb:///:memory:", schema_view=SchemaView("cold-chain.yaml")
)
d = {
    "StorageProfile": [dict(id="cold", min_c=2, max_c=8)],
    "Reading": [dict(id=f"r{i}", profile="cold", temperature=6) for i in range(1000)],
}
for c, rows in d.items():
    db.get_collection(c).insert(rows)
src = StoreSource(db, b, page_size=250)
pos = [0]
for name in ["scan", "feed", "gate"]:
    start = time.perf_counter_ns()
    if name == "gate":
        g = Gate(Session(b, d))
    else:
        m = src.watch(position=lambda: pos[0], trusted_feed=name == "feed")
        assert m.baseline["assessment"] == "valid", m.baseline
    init = (time.perf_counter_ns() - start) / 1e6
    ms = []
    for i in range(11):
        temp = 7 - i % 2
        if name != "gate":
            with db.engine.begin() as cx:
                cx.exec_driver_sql(
                    f"UPDATE Reading SET temperature={temp} WHERE id='r0'"
                )
            pos[0] += 1
        src.reads.clear()
        start = time.perf_counter_ns()
        if name == "gate":
            v = g.preview(
                [
                    {
                        "class": "Reading",
                        "upsert": dict(d["Reading"][0], temperature=temp),
                    }
                ],
                expected_revision=0,
            )
        else:
            v = m.refresh({"Reading": ["r0"]}, previous=pos[0] - 1, position=pos[0])
        if i:
            ms.append((time.perf_counter_ns() - start) / 1e6)
        assert v["assessment"] == "valid", v
    print(
        json.dumps(
            dict(
                mode=name,
                init_ms=init,
                median_ms=statistics.median(ms),
                read_rows=sum(x[2] for x in src.reads),
                samples=ms,
            )
        )
    )
