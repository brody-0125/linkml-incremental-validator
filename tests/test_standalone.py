from copy import deepcopy
import subprocess
import sys
import pytest
from linkml_incremental_validator import Monitor
from linkml_incremental_validator.local import MappingSource, SQLiteJournal
from test_operations import B, D


def test_isolated_import():
    subprocess.run(
        [
            sys.executable,
            "-c",
            """import sys
from linkml_incremental_validator import Monitor, Gate, IncrementalValidationPlugin
from linkml_incremental_validator.local import SQLiteJournal
assert not {"linkml_store","duckdb","linkml_incremental_validator.store"} & sys.modules.keys()
""",
        ],
        check=True,
    )


def test_local_recovery(tmp_path):
    path = tmp_path / "local.sqlite"
    rows = deepcopy(D)
    src = MappingSource(B, rows)
    cursor = [0]

    def boot(j):
        return Monitor(
            src,
            position=lambda: cursor[0],
            journal=j,
            stream="scope",
            trusted_feed=True,
            checkpoint_interval=3,
        )

    for i, (temp, kind) in enumerate(
        [(12, "opened"), (6, "resolved"), (13, "reopened")], 1
    ):
        with SQLiteJournal(path) as j:
            m = boot(j)
            assert m.revision == i
            cursor[0] = i
            rows["Reading"][0]["temperature"] = temp
            r = m.refresh({"Reading": ["r1"]}, previous=i - 1, position=i)
            assert r["delta"][kind] and r["verification"] == "feed"
    with SQLiteJournal(path) as j:
        m = boot(j)
        assert m.revision == 4 and m.baseline["strategy"] == "restored"
        assert j.records("other") == []
        with j.db:
            j.db.execute("UPDATE liv_journal SET checksum='bad' WHERE seq=2")
        with pytest.raises(ValueError):
            boot(j)
