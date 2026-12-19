import pytest

from linkml_incremental_validator import Monitor
from linkml_incremental_validator.local import SQLiteJournal
from test_operations import Memory


def build(path, position, journal_type=SQLiteJournal):
    with journal_type(path) as journal:
        monitor = Monitor(
            Memory(), position=lambda: position, journal=journal, stream="tokens",
        )
        return monitor.revision, monitor.baseline["strategy"], monitor.cursor, monitor.history()


@pytest.mark.parametrize(
    "token",
    [
        (1, 2), (), ("epoch", {"parts": [(1,), [2]]}), [1, 2],
        {"parts": [1, 2]}, "1:2", 12,
    ],
)
def test_sqlite_reopen_preserves_stable_position(tmp_path, token):
    path = tmp_path / "records.sqlite"
    before = build(path, token)
    for _ in range(2):
        after = build(path, token)
        assert after[:3] == (1, "restored", token)
        assert after[3] == before[3]


def test_distinguishes_tuple_from_list(tmp_path):
    path = tmp_path / "records.sqlite"
    build(path, (1, 2))
    assert build(path, [1, 2])[:3] == (2, "rebuild", [1, 2])
    assert build(path, [1, 2])[:3] == (2, "restored", [1, 2])


def test_unmarked_legacy_records_remain_readable(tmp_path):
    class OldSQLiteJournal(SQLiteJournal):
        def append(self, stream, record):
            super().append(stream, {k: v for k, v in record.items()
                                    if k != "position_tuple_paths"})

    path = tmp_path / "legacy.sqlite"
    legacy = build(path, (1, 2), OldSQLiteJournal)[3]
    assert "position_tuple_paths" not in legacy[0]
    upgraded = build(path, (1, 2))
    assert upgraded[:3] == (2, "rebuild", (1, 2))
    assert upgraded[3][:1] == legacy
    assert build(path, (1, 2))[:3] == (2, "restored", (1, 2))


def test_tuple_position_restores_from_last_delta(tmp_path):
    path = tmp_path / "delta.sqlite"
    source = Memory()
    current = (1, 2)

    def load(journal):
        return Monitor(source, position=lambda: current, journal=journal, stream="tokens")

    with SQLiteJournal(path) as journal:
        monitor = load(journal)
        source.d["Reading"][0]["temperature"] = 11
        current = (1, 3)
        change = monitor.refresh({"Reading": ["r1"]}, previous=(1, 2), position=current)
        assert change["revision"] == 2
        expected = monitor.history()
        assert "ops" in expected[-1]

    with SQLiteJournal(path) as journal:
        recovered = load(journal)
        assert recovered.baseline["strategy"] == "restored"
        assert recovered.baseline["assessment"] == "invalid"
        assert recovered.cursor == current
        assert recovered.history() == expected
