import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from linkml.validator.validation_context import ValidationContext
from linkml_runtime.utils.schemaview import SchemaView

from linkml_incremental_validator import PatchSession, compile_schema


def write_schema(tmp_path, identity, as_list=None, inherited=False, inlined=True):
    slot = {"range": "string"}
    if identity:
        slot[identity] = True
    child = {"attributes": {"code": slot, "label": {"range": "string"}}}
    children = {"range": "Child", "multivalued": True}
    if inlined is not None:
        children["inlined"] = inlined
    if as_list is not None:
        children["inlined_as_list"] = as_list
    classes = {"Root": {"attributes": {"children": children}}, "Child": child}
    if inherited:
        classes["Parent"] = {"attributes": {"code": child["attributes"].pop("code")}}
        child["is_a"] = "Parent"
    schema = tmp_path / "schema.yaml"
    schema.write_text(yaml.safe_dump({
        "name": "inline_keys",
        "id": "https://example.org/inline_keys",
        "prefixes": {"linkml": "https://w3id.org/linkml/"},
        "imports": ["linkml:types"],
        "classes": classes,
    }), encoding="utf-8")
    return schema


def oracle(schema):
    return ValidationContext(SchemaView(str(schema)).schema, "Root").json_schema_validator(
        closed=True, include_range_class_descendants=True
    )


@pytest.mark.parametrize(("inherited", "inlined", "as_list"), [
    (False, True, None),
    (True, True, None),
    (False, False, None),
    (False, None, None),
    (False, None, False),
])
def test_key_only_dictionary_fails_at_compilation(tmp_path, inherited, inlined, as_list):
    schema = write_schema(tmp_path, "key", inherited=inherited, inlined=inlined, as_list=as_list)
    validate = oracle(schema)
    assert validate.is_valid({"children": {"A": {"label": "before"}}})
    assert not validate.is_valid({"children": [{"code": "A", "label": "before"}]})
    with pytest.raises(ValueError, match=r"key-only inline map Root\.children"):
        compile_schema(str(schema), "Root")


@pytest.mark.parametrize(("identity", "as_list", "children", "label_path"), [
    ("identifier", False, {"A": {"label": "before"}}, "/children/A/label"),
    ("key", True, [{"code": "A", "label": "before"}], "/children/0/label"),
    (None, False, [{"label": "before"}], "/children/0/label"),
])
def test_supported_inline_layouts_keep_full_and_incremental_parity(
    tmp_path, identity, as_list, children, label_path
):
    schema = write_schema(tmp_path, identity, as_list=as_list)
    document = {"children": children}
    assert oracle(schema).is_valid(document)
    bundle = compile_schema(str(schema), "Root")
    for strategy in ("full", "incremental"):
        session = PatchSession(bundle, document, mode=strategy)
        assert session.report()["conforms"]
        updated = session.apply(
            [{"op": "replace", "path": label_path, "value": "after"}],
            expected_revision=0,
        )
        assert updated["report"]["conforms"]
        assert updated["stats"]["strategy"] == strategy


def test_snapshot_cli_rejects_key_only_dictionary_schema(tmp_path):
    schema = write_schema(tmp_path, "key")
    config = tmp_path / "config.yaml"
    config.write_text(yaml.safe_dump({
        "schema": str(schema),
        "target_class": "Root",
        "plugins": {"linkml_incremental_validator.IncrementalValidationPlugin": {}},
    }), encoding="utf-8")
    instance = tmp_path / "wrong-shaped.yaml"
    instance.write_text("children: [{code: A, label: before}]\n", encoding="utf-8")
    executable = Path(sys.executable).with_name(
        "linkml.exe" if sys.platform == "win32" else "linkml"
    )
    run = subprocess.run(
        [str(executable), "validate", "--config", str(config), str(instance)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30,
    )
    assert run.returncode != 0, run.stdout
    assert "key-only inline map Root.children" in run.stdout
