from linkml_incremental_validator.store import StoreSource
from pathlib import Path
from copy import deepcopy
import pytest
from linkml_incremental_validator import (
    PatchSession,
    Session,
    read,
    compile_schema,
    validate,
    IncrementalValidationPlugin,
)
from linkml.validator import Validator
from linkml_runtime.utils.schemaview import SchemaView
from jsonpatch import JsonPatchException

E = Path(__file__).resolve().parents[1] / "examples"
B = compile_schema(E / "commerce.yaml", rules=E / "rules.yaml")
D = read(E / "sample.json")


def test_atomic():
    s = PatchSession(B, D, mode="incremental")
    with pytest.raises(JsonPatchException):
        s.apply(
            [
                dict(op="remove", path="/Product/0/title"),
                dict(op="test", path="/Product/0/active", value=1),
            ],
            expected_revision=0,
        )
    assert s.rev == 0 and s.snapshot() == D
    with pytest.raises(ValueError):
        s.apply([], expected_revision=2)
    assert s.apply([], expected_revision=0)["stats"]["strategy"] == "noop"


def test_impact():
    s = PatchSession(B, D, mode="incremental")
    a = s.apply(
        [dict(op="replace", path="/Product/1/floor_price", value=120)],
        expected_revision=0,
    )
    assert set(a["impact"]) == {"SHOP-001", "SHOP-007"}
    assert a["impact"]["SHOP-007"]["causes"][0]["reverse"] == ["OrderLine.substitute"]
    assert a["stats"]["scanned"] == 1
    assert a["report"] == validate(B, s.snapshot())
    a = s.apply(
        [dict(op="replace", path="/Warehouse/0/products", value=["B"])],
        expected_revision=1,
    )
    assert a["impact"]["SHOP-002"]["causes"][0]["reverse"] == [
        "Store.warehouse",
        "OrderLine.store",
    ]


def test_adaptive():
    for kwargs, reason in [
        ({"small": 32}, "small"),
        ({"small": 0, "dense": 0.1}, "dense"),
        ({"mode": "full"}, "forced"),
    ]:
        a = PatchSession(B, D, **kwargs).apply(
            [dict(op="replace", path="/Product/1/title", value="x")],
            expected_revision=0,
        )
        assert a["stats"]["reason"] == reason


def test_extended():
    s = PatchSession(B, D, mode="incremental")
    ops = [
        {"op": "copy", "from": "/Product/0/title", "path": "/OrderLine/0/note"},
        dict(op="test", path="/OrderLine/0/note", value="Tea"),
        dict(op="add", path="/OrderLine/0/a~1b~0c", value=1),
        dict(op="remove", path="/OrderLine/0/a~1b~0c"),
    ]
    assert s.apply(ops, expected_revision=0)["report"]["conforms"]
    assert s.snapshot()["OrderLine"][0]["note"] == "Tea"


def test_native_null():
    b = compile_schema(E / "native.yaml")
    d = {"Purchase": [dict(id="a", shop="1", code="1", kind="paid", receipt=None)]}
    assert Session(b, d).report()["conforms"]


def test_store():
    client = pytest.importorskip("linkml_store").Client()
    db = client.attach_database(
        "duckdb:///:memory:", schema_view=SchemaView(str(E / "commerce.yaml"))
    )
    for c, rows in D.items():
        db.get_collection(c).insert(rows)
    source = StoreSource(db, B, page_size=1)
    clock = [0]
    s = source.watch(position=lambda: clock[0], trusted_feed=True)
    assert s.baseline["assessment"] == "valid" and source.reverse("Product", ["A"])[
        "OrderLine"
    ] == ["L1"]
    v = Validator(
        str(E / "commerce.yaml"),
        validation_plugins=[
            IncrementalValidationPlugin(hydrate=source.hydrate, rules=E / "rules.yaml")
        ],
    )
    assert not v.validate({"OrderLine": D["OrderLine"]}).results
    with db.engine.begin() as con:
        con.exec_driver_sql("UPDATE Product SET floor_price=135 WHERE id='A'")
    clock[0] = 1
    assert s.refresh({"Product": ["A"]}, previous=0, position=1)["stats"][
        "visitsByRule"
    ] == {"SHOP-001": 1}
    with db.engine.begin() as con:
        con.exec_driver_sql("DELETE FROM Product WHERE id='A'")
    clock[0] = 2
    assert (
        s.refresh({"Product": ["A"]}, previous=1, position=2)["report"]["stage"]
        == "structure"
    )
    db.get_collection("Product").insert([D["Product"][0]])
    clock[0] = 3
    assert s.refresh({"Product": ["A"]}, previous=2, position=3)["report"]["conforms"]
