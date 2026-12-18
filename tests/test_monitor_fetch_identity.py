from linkml_incremental_validator import Monitor
from linkml_incremental_validator.local import MappingSource, SQLiteJournal

from test_operations import Memory


def test_mismatched_fetch_identity_holds_without_publishing(tmp_path, monkeypatch):
    example = Memory()
    source = MappingSource(example.bundle, example.d)
    with SQLiteJournal(tmp_path / "monitor.sqlite") as journal:
        monitor = Monitor(
            source, position=lambda: example.n, trusted_feed=True,
            journal=journal, stream="cold",
        )
        before = monitor.history()
        assert len(before) == 1
        first = example.n
        example.d["Reading"][0]["temperature"] = 11
        example.n += 1

        original = source.fetch
        monkeypatch.setattr(
            source, "fetch",
            lambda cls, ids: {"r1": example.d["Reading"][1]},
        )
        held = monitor.refresh({"Reading": ["r1"]}, previous=first, position=example.n)
        assert held["action"] == "hold"
        assert held["reason"] == "source_identity_mismatch"
        assert held["position"] == first and held["revision"] == 1
        assert monitor.history() == before
        assert monitor.dirty

        monkeypatch.setattr(source, "fetch", original)
        recovered = monitor.reconcile()
        assert recovered["position"] == example.n
        assert recovered["assessment"] == "invalid"
        assert len(monitor.history()) == 2
