import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from jsonpatch import InvalidJsonPatch

from linkml_incremental_validator import PatchSession, compile_schema


@pytest.fixture
def inputs(tmp_path):
    schema = tmp_path / "schema.yaml"
    schema.write_text(
        """\
name: presence
id: https://example.org/presence
prefixes:
  linkml: https://w3id.org/linkml/
imports: [linkml:types]
classes:
  Thing:
    attributes:
      id: {identifier: true, range: string}
      gate: {range: string}
      probe: {range: string}
    rules:
      - preconditions:
          slot_conditions:
            gate: {equals_string: 'on', required: true}
        postconditions:
          slot_conditions:
            probe: {value_presence: ABSENT}
""",
        encoding="utf-8",
    )
    base = {"id": "T", "gate": "on"}
    base_path = tmp_path / "base.json"
    base_path.write_text(json.dumps(base), encoding="utf-8")

    def cli(mode, extension, data):
        config = tmp_path / "config.yaml"
        plugin = {"mode": mode}
        if mode == "patch":
            plugin["base"] = str(base_path)
        config.write_text(
            yaml.safe_dump({
                "schema": str(schema),
                "target_class": "Thing",
                "plugins": {"linkml_incremental_validator.IncrementalValidationPlugin": plugin},
            }),
            encoding="utf-8",
        )
        instance = tmp_path / ("input." + extension)
        dump = json.dumps if extension == "json" else yaml.safe_dump
        instance.write_text(dump(data), encoding="utf-8")
        executable = Path(sys.executable).with_name(
            "linkml.exe" if sys.platform == "win32" else "linkml"
        )
        return subprocess.run(
            [str(executable), "validate", "--config", str(config), str(instance)],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30,
        )

    return base, schema, cli


def test_pinned_json_cli_drops_snapshot_null_before_validation(inputs):
    base, _, cli = inputs
    snapshot = {**base, "probe": None}
    json_result = cli("snapshot", "json", snapshot)
    yaml_result = cli("snapshot", "yaml", snapshot)
    assert json_result.returncode == 0, json_result.stdout
    assert yaml_result.returncode == 1, yaml_result.stdout
    assert "NATIVE-0001" in yaml_result.stdout


def test_pinned_patch_cli_null_and_missing_value(inputs):
    base, schema, cli = inputs
    missing_value = {"op": "add", "path": "/probe"}
    explicit_null = {**missing_value, "value": None}

    for operation, extension in (
        (explicit_null, "json"), (missing_value, "json"), (missing_value, "yaml"),
    ):
        result = cli("patch", extension, {"revision": 0, "patch": [operation]})
        assert result.returncode == 1, result.stdout
        assert "InvalidJsonPatch" in result.stdout
        assert "value" in result.stdout

    result = cli("patch", "yaml", {"revision": 0, "patch": [explicit_null]})
    assert result.returncode == 1, result.stdout
    assert "NATIVE-0001" in result.stdout
    assert "InvalidJsonPatch" not in result.stdout

    session = PatchSession(compile_schema(str(schema), "Thing"), base)
    with pytest.raises(InvalidJsonPatch):
        session.apply([missing_value], expected_revision=0)
    findings = session.apply([explicit_null], expected_revision=0)["report"]["results"]
    assert [finding["code"] for finding in findings] == ["NATIVE-0001"]
