import pytest, subprocess, sys, yaml
from pathlib import Path
from linkml.validator import Validator
from linkml.validator.loaders import JsonLoader
from linkml_incremental_validator import (
    Session,
    compile_schema,
    read,
    IncrementalValidationPlugin as Plugin,
)

R = Path(__file__).resolve().parents[1]
E = R / "examples"


def make(mode="snapshot", structural="strict"):
    p = Plugin(
        mode=mode,
        structural=structural,
        base=None if mode == "snapshot" else E / "sample.json",
        rules=E / "rules.yaml",
    )
    return Validator(str(E / "commerce.yaml"), validation_plugins=[p])


@pytest.mark.parametrize("kind", ["strict", "official"])
def test_snapshot(kind):
    v = make(structural=kind)
    d = read(E / "sample.json")
    assert not v.validate(d).results
    d["Product"][1]["active"] = False
    assert v.validate(d).results[0].severity.value == "WARN"
    d["Store"][0]["warehouse"] = "?"
    assert [x.type for x in v.validate(d).results] == ["REFERENCE"]
    d["OrderLine"][0]["price"] = -1
    a = v.validate(d).results
    if kind == "official":
        assert len(a) == 1 and a[0].type == "jsonschema validation"
    else:
        assert a[0].type == "MIN"


def test_events():
    v = make("events")
    for _ in range(2):
        r = v.validate_source(JsonLoader(str(E / "changes.json")), "Snapshot")
        assert [x.instance_index for x in r.results] == [1, 2, 2, 2]
    with pytest.raises(ValueError, match="stale"):
        v.validate(read(E / "changes.json")[1])


def test_native():
    b = compile_schema(E / "native.yaml")
    p = dict(id="A", kind="paid", code="a", shop="s")
    data = [p, dict(p, id="B", kind="new")]
    r = Validator(str(E / "native.yaml"), validation_plugins=[Plugin()]).validate(
        {"purchases": data}
    )
    assert [x.type for x in r.results] == ["NATIVE-0001", "NATIVE-0002"]
    s = Session(b, {"Purchase": data})
    assert not s.report()["conforms"]
    a = s.apply(
        [{"class": "Purchase", "upsert": dict(p, receipt="y", code="b")}],
        expected_revision=0,
    )
    assert a["report"]["conforms"]


def test_unsupported(tmp_path):
    d = yaml.safe_load((E / "native.yaml").read_text())
    d["classes"]["Purchase"]["rules"][0]["open_world"] = True
    p = tmp_path / "x.yaml"
    p.write_text(yaml.safe_dump(d))
    with pytest.raises(ValueError, match="unsupported"):
        compile_schema(p)


@pytest.mark.parametrize("file", ["tutorial03", "tutorial06", "tutorial07"])
def test_public(file):
    schema = str(R / f"tests/public/{file}.yaml")
    v = Validator(schema, validation_plugins=[Plugin()])
    p = dict(id="ORCID:1", full_name="Test", age=31)
    if file == "tutorial06":
        p["status"] = "ALIVE"
    d = {"persons": [p]}
    if file == "tutorial07":
        d["organizations"] = [dict(id="G", full_name="Team", aliases=["T"])]
    assert not v.validate(d, "Container").results
    p["age"] = 201
    assert [r.type for r in v.validate(d, "Container").results] == ["MAX"]
    p["age"] = 21
    if file == "tutorial06":
        p["status"] = "bad"
        assert v.validate(d, "Container").results[0].type == "ENUM"
        p["status"] = "ALIVE"
    d["persons"].append(dict(p))
    assert v.validate(d, "Container").results[0].type == "DUPLICATE_ID"


@pytest.mark.parametrize(
    "cfg,data,rc",
    [
        ("snapshot", "sample", 0),
        ("snapshot", "bad", 1),
        ("events", "changes", 1),
        ("patch", "patch", 1),
    ],
)
def test_cli(cfg, data, rc):
    r = subprocess.run(
        [
            str(Path(sys.executable).parent / "linkml"),
            "validate",
            "--config",
            cfg + ".yaml",
            data + ".json",
        ],
        cwd=E,
        capture_output=True,
        text=True,
    )
    print(cfg, data, r.returncode, r.stdout)
    assert r.returncode == rc and ("SHOP-001" if rc else "No issues found") in r.stdout
