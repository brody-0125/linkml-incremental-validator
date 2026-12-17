from pathlib import Path
from copy import deepcopy
import yaml, pytest
from linkml.validator import Validator
from linkml_incremental_validator import (
    IncrementalValidationPlugin as Plugin,
    Session,
    PatchSession,
    compile_schema,
    flatten,
    read,
    validate,
)

R = Path(__file__).resolve().parents[1]
P = R / "tests/public"
E = R / "examples"


def data(name):
    return yaml.safe_load((P / (name + ".yaml")).read_text())


CAT = read(E / "countries.json")


def test_anonymous():
    d = data("tutdata")
    b = compile_schema(P / "tutorial02.yaml", "Container")
    d["persons"].append(deepcopy(d["persons"][0]))
    s = PatchSession(b, d, mode="incremental")
    assert s.session.report()["conforms"]
    assert len({r["__liv_path"] for r in s.session.snapshot()["Person"]}) == 3
    d["persons"][0]["age"] = 5
    assert (
        s.apply([dict(op="replace", path="", value=d)], expected_revision=0)["report"][
            "results"
        ][0]["code"]
        == "TYPE"
    )
    d["persons"].pop(0)
    assert s.apply([dict(op="replace", path="", value=d)], expected_revision=1)[
        "report"
    ]["conforms"]
    d["persons"][0]["__liv_path"] = "hack"
    with pytest.raises(ValueError):
        s.apply([dict(op="replace", path="", value=d)], expected_revision=2)
    assert s.rev == 2


@pytest.mark.parametrize("fixture", ["book01", "book02"])
def test_book(fixture):
    d = data(fixture)

    def run(cat):
        return (
            Validator(str(P / "models.yaml"), validation_plugins=[Plugin(catalog=cat)])
            .validate(d, "shop")
            .results
        )

    assert [e.type for e in run(None)] == ["REFERENCE"] * 5
    assert not run(CAT)
    first = d["all_book_series"][0]
    first["books"][0]["price"] = "5.99"
    assert run(CAT)[0].type == "TYPE"
    first["books"][0]["price"] = 5.99
    first["books"][0]["genres"] = ["invalid"]
    assert run(CAT)[0].type == "ENUM"
    first["books"][0]["genres"] = ["fantasy"]
    first["books"][0]["id"] = first["books"][1]["id"]
    assert run(CAT)[0].type == "DUPLICATE_ID"
    first["books"] = 123
    assert run(CAT)[0].type == "DOCUMENT"


def test_documents():
    d = data("book02")
    b = compile_schema(P / "models.yaml", "shop", E / "reviews.yaml")
    s = PatchSession(b, d, catalog=CAT, mode="incremental")
    patch = [
        dict(op="replace", path="/all_book_series/0/books/0/reviews/1/rating", value=8)
    ]
    a = s.apply(patch, expected_revision=0)
    assert a["stats"]["ruleVisits"] == 1 and a["stats"]["scanned"] == 1
    assert a["report"] == validate(b, flatten(b, s.snapshot(), CAT))
    v = Validator(
        str(P / "models.yaml"),
        validation_plugins=[
            Plugin(mode="patch", base=d, catalog=CAT, rules=E / "reviews.yaml")
        ],
    )
    assert (
        v.validate(dict(revision=0, patch=patch), "shop").results[0].type
        == "REVIEW-001"
    )
    assert (
        s.apply(
            [
                dict(
                    op="move",
                    path="/all_book_series/0",
                    **{"from": "/all_book_series/1"},
                )
            ],
            expected_revision=1,
        )["stats"]["strategy"]
        == "full"
    )
    assert s.report() == validate(b, flatten(b, s.snapshot(), CAT))


def test_map_and_singleton(tmp_path):
    schema = data("tutorial03")
    attrs = schema["classes"]["Container"]["attributes"]
    attrs["persons"].update(inlined=True, inlined_as_list=False)
    attrs["lead"] = {"range": "Person", "inlined": True}
    attrs["label"] = {"range": "string", "required": True}
    p = tmp_path / "map.yaml"
    p.write_text(yaml.safe_dump(schema))
    b = compile_schema(p, "Container")
    d = {
        "persons": {"P1": {"full_name": "one"}},
        "lead": {"id": "P2", "full_name": "two"},
        "label": "People",
    }
    assert validate(b, flatten(b, d))["conforms"]
    d["persons"]["P1"]["id"] = "P3"
    with pytest.raises(ValueError):
        flatten(b, d)


@pytest.mark.parametrize(
    "row,failed",
    [
        (dict(kind="pending"), []),
        (dict(kind="paid", receipt="R-8", tags=["a"]), []),
        (dict(kind="paid", receipt="X", tags=["a"]), [1]),
        (dict(kind="paid", receipt="R-1", tags=["a", "b", "c"]), [1, 4]),
        (dict(kind="returned", receipt="R-9", tags=["a"]), [2]),
        (dict(kind="returned", receipt="R-9", tags=["a"], permit="OK"), []),
        (dict(kind="pending", permit="OK"), [2]),
        (dict(kind="pending", receipt="R-1"), [1]),
        (dict(kind="unknown"), [3]),
    ],
)
def test_advanced(row, failed):
    b = compile_schema(E / "advanced.yaml")
    s = Session(b, {"Purchase": [dict(id="A", kind="pending")]})
    a = s.apply(
        [{"class": "Purchase", "upsert": dict(id="A", **row)}], expected_revision=0
    )
    assert a["report"] == validate(b, s.snapshot())
    assert [r["code"] for r in a["report"]["results"]] == [
        f"NATIVE-{i:04}" for i in failed
    ]
