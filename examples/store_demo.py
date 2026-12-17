from linkml_incremental_validator.store import StoreSource
from linkml_store import Client
from linkml_runtime.utils.schemaview import SchemaView
from linkml_incremental_validator import compile_schema, read
import json

db = Client().attach_database(
    "duckdb:///:memory:", schema_view=SchemaView("commerce.yaml")
)
sample = read("sample.json")
for c, rows in sample.items():
    db.get_collection(c).insert(rows)
source = StoreSource(db, compile_schema("commerce.yaml", rules="rules.yaml"))
clock = [0]  # Simulation only. In production read an authoritative commit token.
s = source.watch(position=lambda: clock[0])
assert s.baseline["assessment"] == "valid"
# External writer. Store API remains the read path.
with db.engine.begin() as connection:
    connection.exec_driver_sql("UPDATE Product SET floor_price=135 WHERE id='A'")
clock[0] = 1
out = s.refresh({"Product": ["A"]}, previous=0, position=1)
assert [e["code"] for e in out["report"]["results"]] == ["SHOP-001"]
print(
    json.dumps(dict(reads=list(source.reads), result=out), ensure_ascii=False, indent=2)
)
