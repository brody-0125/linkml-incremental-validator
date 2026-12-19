from copy import deepcopy
from types import SimpleNamespace

import pytest

from linkml_incremental_validator import Monitor
from linkml_incremental_validator.local import MappingSource, SQLiteJournal
from linkml_incremental_validator.store import StoreListener
from test_operations import B, D


@pytest.mark.parametrize("hints", ["empty", "incomplete", "trusted"])
@pytest.mark.parametrize("advanced", [False, True])
def test_listener_fallback_is_bound_to_announced_position(tmp_path, hints, advanced):
    source = MappingSource(B, deepcopy(D))
    p = [0]
    path = tmp_path / "batch.sqlite"
    with SQLiteJournal(path) as journal:
        m = Monitor(
            source, position=lambda: p[0], journal=journal, stream="readings",
            trusted_feed=hints == "trusted",
        )
        listener = StoreListener(m)
        row = dict(id="r3", profile="cold", temperature=14)
        source.rows["Reading"].append(row)
        if hints == "incomplete":
            listener.listener(SimpleNamespace(alias="Reading"), [])
        if hints == "trusted":
            listener.listener(SimpleNamespace(alias="Reading"), [dict(op="add", value=row)])
        p[0] = 2 if advanced else 1
        result = listener.flush(previous=0, position=1)
        assert not listener.keys and not listener.incomplete
        if advanced:
            assert (result["action"], result["reason"]) == ("hold", "source_advanced")
            assert (m.revision, m.cursor) == (1, 0)
        else:
            assert (result["strategy"], result["position"], result["revision"]) == ("rebuild", 1, 2)
            assert result["delta"]["opened"][0]["focus"] == "Reading/r3"
            again = listener.flush(previous=0, position=1)
            assert (again["action"], again["reason"]) == ("hold", "position_gap")
            assert (m.revision, m.cursor) == (2, 1)

    with SQLiteJournal(path) as journal:
        expected = [0] if advanced else [0, 1]
        assert [r["position"] for r in journal.records("readings")] == expected
        if advanced:
            p[0] = 0
            source.rows["Reading"].pop()
            m = Monitor(source, position=lambda: p[0], journal=journal, stream="readings")
            assert m.baseline["strategy"] == "restored"
            source.rows["Reading"].append(row)
            p[0] = 2
            assert m.reconcile()["position"] == 2


@pytest.mark.parametrize("scenario", ["unstable", "unreadable", "absent", "stale", "missing", "same"])
def test_listener_fallback_holds_without_a_matching_stable_batch(tmp_path, scenario):
    source = MappingSource(B, deepcopy(D))
    positions = iter([0, 0, 1, 2])
    read_failed = False

    def position():
        if read_failed:
            raise OSError("position unavailable")
        return next(positions)

    with SQLiteJournal(tmp_path / "batch.sqlite") as journal:
        get = None if scenario == "absent" else position
        monitor = Monitor(source, position=get, journal=journal, stream="readings")
        previous = -1 if scenario == "stale" else 0
        read_failed = scenario == "unreadable"
        revision = monitor.revision
        before = monitor.history()
        announced = {"missing": None, "same": 0}.get(scenario, 1)
        out = StoreListener(monitor).flush(previous=previous, position=announced)
        assert out["action"] == "hold"
        assert out["reason"] == {
            "unstable": "unstable_read", "unreadable": "OSError",
            "absent": "reconcile_required", "stale": "position_gap",
            "missing": "position_gap", "same": "position_gap",
        }[scenario]
        assert monitor.revision == revision and monitor.history() == before
