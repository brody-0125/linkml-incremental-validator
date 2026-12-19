from linkml_incremental_validator import Monitor
from linkml_incremental_validator.events import ChangeAdapter
from linkml_incremental_validator.local import SQLiteJournal
from test_operations import Memory


def test_replayed_event_holds_if_source_position_cannot_be_read(tmp_path):
    source = Memory()
    unavailable = False

    def position():
        if unavailable:
            raise OSError("source position unavailable")
        return source.n

    with SQLiteJournal(tmp_path / "events.sqlite") as journal:
        monitor = Monitor(source, position=position, journal=journal, stream="events")
        adapter = ChangeAdapter(monitor)
        source.n = 1
        event = {"position": 1, "previous": 0, "changes": {"Reading": ["r1"]}}
        assert adapter.deliver(event)["position"] == 1
        assert adapter.deliver(event)["action"] == "duplicate"
        before = monitor.history()
        unavailable = True
        result = adapter.deliver(event)
        assert result["action"] == "hold"
        assert result["assessment"] == "failed"
        assert result["reason"] == "OSError"
        assert (result["position"], result["revision"]) == (1, 2)
        assert monitor.history() == before
        assert monitor.dirty

        unavailable = False
        assert monitor.reconcile()["strategy"] == "restored"
        assert adapter.deliver(event)["action"] == "duplicate"
        assert monitor.history() == before
