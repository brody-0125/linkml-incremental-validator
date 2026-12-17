"""Compare recovery with report reuse against legacy and genesis replay."""

import json
import platform
import tracemalloc
from time import perf_counter_ns

from journal_compaction import build
from linkml_incremental_validator import Session
from linkml_incremental_validator.journal import digest
from linkml_incremental_validator.operations import Ledger, presence
from types import SimpleNamespace


def target(m):
    return SimpleNamespace(
        source=m.source, ledger=Ledger(m.ledger.policy, m.source.bundle),
        revision=0, cursor=None, _session=None,
    )


def reference(checkpoints, m, genesis=False):
    rows = checkpoints.history()
    start = 0 if genesis else max(i for i, r in enumerate(rows) if "snapshot" in r)
    for r in rows[start:]:
        if "snapshot" in r:
            s = Session(m.source.bundle, r["snapshot"])
            m.ledger.active = {tuple(k): v for k, v in r["active"]}
            m.ledger.closed = set(map(tuple, r["closed"]))
        else:
            s.apply(r["ops"], expected_revision=s.rev)
            result = m.ledger.evaluate(s.report(), presence(s))
            assert result["delta"] == r["delta"]
        assert digest(s.report()) == r["report_hash"]
    m._session, m.revision, m.cursor = s, rows[-1]["seq"], rows[-1]["position"]


def result(m):
    return m._session.snapshot(), m._session.report(), m.revision, m.cursor, m.ledger.active, m.ledger.closed


def main():
    print(json.dumps({"python": platform.python_version(), "platform": platform.platform()}))
    for count in (1000, 1025, 1099):
        journal, _, monitor = build(count, 100)
        cp = monitor.checkpoints
        expected = result(monitor)
        history = cp.history()
        for run in range(3):
            methods = [
                ("legacy", lambda m: reference(cp, m), count % 100),
                ("reused", cp.restore, count % 100),
                ("from_genesis", lambda m: reference(cp, m, genesis=True),
                 sum("ops" in row for row in history)),
            ]
            if run % 2:
                methods.reverse()
            for name, fn, replayed in methods:
                m = target(monitor)
                started = perf_counter_ns()
                fn(m)
                elapsed = perf_counter_ns() - started
                assert result(m) == expected and journal.records("synthetic") == history
                m2 = target(monitor)
                tracemalloc.start()
                try:
                    fn(m2)
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                assert result(m2) == expected
                print(json.dumps(dict(
                    records=count, run=run, method=name, replayed_entries=replayed,
                    startup_ns=elapsed, peak_traced_bytes=peak,
                )))


if __name__ == "__main__":
    main()
