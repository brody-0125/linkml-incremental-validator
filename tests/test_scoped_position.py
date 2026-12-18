import pytest

from linkml_incremental_validator import Monitor
from linkml_incremental_validator.local import SQLiteJournal
from test_operations import Memory


@pytest.mark.parametrize(
    ("positions", "reason"),
    [([1, 2, 2], "source_advanced"), ([1, 1, 2], "unstable_read")],
)
def test_scoped_refresh_holds_when_source_advances(tmp_path, positions, reason):
    source = Memory()
    source.scope = {"Reading": ["r1", "r2"]}
    sequence = iter([0, 0, *positions])

    def position():
        return next(sequence, source.n)

    with SQLiteJournal(tmp_path / "scope.sqlite") as journal:
        monitor = Monitor(source, position=position, journal=journal, stream="scope")
        before = monitor.history()
        assert len(before) == 1
        held = monitor.refresh({"Reading": ["r1"]}, previous=0, position=1)
        assert held["action"] == "hold"
        assert held["reason"] == reason
        assert held["scope"] == "reachable"
        assert (held["position"], held["revision"]) == (0, 1)
        assert monitor.history() == before

        source.n = 2
        sequence = iter(())
        assert monitor.reconcile()["position"] == 2
        source.n = 3
        refreshed = monitor.refresh({"Reading": ["r1"]}, previous=2, position=3)
        assert refreshed["strategy"] == "rebuild"
        assert refreshed["scope"] == "reachable"
        assert (refreshed["position"], refreshed["revision"]) == (3, 3)
        assert [record["position"] for record in monitor.history()] == [0, 2, 3]
