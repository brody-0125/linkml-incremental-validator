from linkml_incremental_validator.store import StoreJournal, StoreSource
"""Run each phase in a separate interpreter, using a real on-disk LinkML Store."""

import os, json, sys, subprocess, tempfile
from pathlib import Path


def worker(path, phase):
    from linkml_store import Client
    from linkml_incremental_validator import Monitor, compile_schema
    from linkml_runtime.utils.schemaview import SchemaView

    os.chdir(Path(__file__).resolve().parents[1] / "examples")
    client = Client()
    db = client.attach_database(
        "duckdb:///" + path + "/data.db",
        alias="data",
        schema_view=SchemaView("cold-chain.yaml"),
    )
    state = client.attach_database("duckdb:///" + path + "/state.db", alias="state")
    if phase == "initial":
        db.get_collection("StorageProfile").insert([dict(id="S", min_c=2, max_c=8)])
        db.get_collection("Reading").insert([dict(id="R", temperature=6, profile="S")])

    class Crash(StoreJournal):
        def append(self, stream, record):
            if phase == "before":
                os._exit(81)
            super().append(stream, record)
            if phase == "after":
                os._exit(82)

    def cursor():
        return db.get_collection("Reading").find({}, limit=1).rows[0]["temperature"]

    src = StoreSource(db, compile_schema("cold-chain.yaml", rules="cold-rules.yaml"))
    journal = Crash(state)
    with journal:
        m = Monitor(
            src,
            position=cursor,
            journal=journal,
            stream="tenant",
            checkpoint_interval=3,
        )
        if phase in ("before", "after", "reopen"):
            v = {"before": 10, "after": 5, "reopen": 11}[phase]
            with db.engine.begin() as cx:
                cx.exec_driver_sql(f"UPDATE Reading SET temperature={v}")
            m.refresh({"Reading": ["R"]}, previous=m.cursor, position=v)
        from linkml_incremental_validator import Session

        assert m._session.report() == Session(src.bundle, src.snapshot()).report()
        hist = m.history()
        names = [name for item in hist for name, rows in item["delta"].items() if rows]
        print(
            json.dumps(
                dict(
                    phase=phase,
                    pid=os.getpid(),
                    revision=m.revision,
                    cursor=m.cursor,
                    history=names,
                    assessment=m._session.report()["conforms"],
                    strategy=m.baseline["strategy"],
                )
            ),
            flush=True,
        )


if __name__ == "__main__":
    if len(sys.argv) > 1:
        worker(*sys.argv[1:])
    else:
        with tempfile.TemporaryDirectory() as path:
            for p, n in [
                ("initial", 1),
                ("before", 81),
                ("recover_before", 2),
                ("after", 82),
                ("recover_after", 3),
                ("reopen", 4),
                ("restart", 4),
            ]:
                proc = subprocess.run(
                    [sys.executable, __file__, path, p], capture_output=True, text=True
                )
                assert proc.returncode == (n if n > 80 else 0), proc.stderr
                if n > 80:
                    print(json.dumps(dict(phase=p, forced_exit=n)), flush=True)
                else:
                    result = json.loads(proc.stdout.strip().splitlines()[-1])
                    print(json.dumps(result), flush=True)
                    assert (
                        result["revision"] == n
                        and result["history"]
                        == ["opened", "resolved", "reopened"][: n - 1]
                    )
