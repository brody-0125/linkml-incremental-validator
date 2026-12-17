from linkml_incremental_validator.store import StoreJournal, StoreSource
"""Run from examples. Restart with the same folder to re-check the journal."""

from pathlib import Path
from linkml_store import Client
from linkml_incremental_validator import (
    Metrics,
    compile_schema,
)
from linkml_runtime.utils.schemaview import SchemaView

client = Client()
db = client.attach_database(
    "duckdb:///:memory:", alias="sample", schema_view=SchemaView("cold-chain.yaml")
)
state = client.attach_database(
    "duckdb:///" + str(Path("liv-state.db").resolve()), alias="state"
)
db.get_collection("StorageProfile").insert([dict(id="p", min_c=2, max_c=8)])
db.get_collection("Reading").insert([dict(id="r", profile="p", temperature=11)])
source = StoreSource(db, compile_schema("cold-chain.yaml", rules="cold-rules.yaml"))
metrics = Metrics()
with StoreJournal(state) as journal:
    # This fixture is immutable. Use a source commit token for writable datasets.
    monitor = source.watch(
        position=lambda: "frozen-fixture",
        journal=journal,
        stream="sample",
        metrics=metrics,
    )
    print(
        monitor.baseline["strategy"], monitor.baseline["assessment"], monitor.revision
    )
    print(metrics.prometheus())
    assert monitor.revision == 1 and len(monitor.history()) == 1
