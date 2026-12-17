"""No linkml-store, database server, listener or telemetry SDK required."""

import sys
from linkml_incremental_validator import Monitor, compile_schema
from linkml_incremental_validator.local import MappingSource, SQLiteJournal

bundle = compile_schema("cold-chain.yaml", rules="cold-rules.yaml")
# Each invocation simulates a new process reading the latest committed snapshot.
position = int(sys.argv[1])
values = {0: 6, 1: 10, 2: 5, 3: 11}
rows = {
    "StorageProfile": [dict(id="p", min_c=2, max_c=8)],
    "Reading": [dict(id="r", profile="p", temperature=values[position])],
}
with SQLiteJournal(sys.argv[2]) as journal:
    monitor = Monitor(
        MappingSource(bundle, rows),
        position=lambda: position,
        journal=journal,
        stream="example",
        checkpoint_interval=3,
    )
    print(
        monitor.revision,
        monitor.baseline["assessment"],
        [k for entry in monitor.history() for k, v in entry["delta"].items() if v],
    )
