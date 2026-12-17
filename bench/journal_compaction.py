"""Non-production archive/hot-suffix experiment; no live journal is modified."""

import argparse
import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from time import perf_counter_ns

from linkml_incremental_validator import Monitor, Session, compile_schema
from linkml_incremental_validator.journal import digest, encode
from linkml_incremental_validator.local import MappingSource
from linkml_incremental_validator.operations import Ledger, presence


class MemoryJournal:
    def __init__(self):
        self.rows = []

    def records(self, stream):
        return deepcopy(self.rows)

    def append(self, stream, record):
        self.rows.append(deepcopy(record))


def build(count, interval):
    examples = Path(__file__).resolve().parents[1] / "examples"
    bundle = compile_schema(examples / "cold-chain.yaml", rules=examples / "cold-rules.yaml")
    rows = {
        "StorageProfile": [dict(id="P", min_c=0, max_c=8)],
        "Reading": [dict(id="R", profile="P", temperature=5)],
    }
    journal = MemoryJournal()
    position = 0
    source = MappingSource(bundle, rows)
    monitor = Monitor(source, journal=journal, stream="synthetic", position=lambda: position,
                      trusted_feed=True, checkpoint_interval=interval)
    for i in range(1, count):
        position = i
        rows["Reading"][0]["temperature"] = 9 if i % 2 else 5
        result = monitor.refresh({"Reading": ["R"]}, previous=i-1, position=i)
        assert result["revision"] == i + 1 and result["action"] != "hold"
    return journal, source, monitor


def split(rows):
    start = max(i for i, row in enumerate(rows) if "snapshot" in row)
    cold, hot = deepcopy(rows[:start]), deepcopy(rows[start:])
    anchor = dict(
        first=hot[0]["seq"], previous=hot[0]["previous"],
        checkpoint=digest(hot[0]), head=digest(hot[-1]), identity=hot[0]["identity"],
        archive=digest(cold),
    )
    return cold, hot, anchor


class InterruptedPublication(RuntimeError):
    pass


class InMemoryPublication:
    """A model of the generation swap, not a durable storage adapter."""

    def __init__(self, current):
        self.current = current

    def publish(self, prepared, before_swap):
        before_swap()  # An exception must leave the previous generation visible.
        self.current = prepared


def interrupt():
    raise InterruptedPublication("before generation swap")


def recover_hot(bundle, policy, hot, anchor, expected_identity):
    if not hot or "snapshot" not in hot[0] or digest(hot[0]) != anchor["checkpoint"]:
        raise ValueError("invalid checkpoint")
    if anchor["identity"] != expected_identity:
        raise ValueError("incompatible checkpoint identity")
    previous = anchor["previous"]
    for i, row in enumerate(hot, anchor["first"]):
        if (row["seq"], row["previous"], row["identity"]) != (i, previous, expected_identity):
            raise ValueError("invalid suffix chain")
        previous = digest(row)
    if previous != anchor["head"]:
        raise ValueError("invalid suffix head")
    state = hot[0]
    session = Session(bundle, state["snapshot"])
    ledger = Ledger(policy, bundle)
    ledger.active = {tuple(k): v for k, v in state["active"]}
    ledger.closed = set(map(tuple, state["closed"]))
    report = session.report()
    for row in hot:
        if "ops" in row:
            report = session.apply(row["ops"], expected_revision=session.rev)["report"]
            if ledger.evaluate(report, presence(session))["delta"] != row["delta"]:
                raise ValueError("lifecycle replay mismatch")
        if digest(report) != row["report_hash"]:
            raise ValueError("validation replay mismatch")
    return session, ledger


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", type=int, nargs="+", default=[1000, 10000])
    parser.add_argument("--interval", type=int, default=100)
    args = parser.parse_args()
    if min(args.events) < 1 or args.interval < 1:
        parser.error("events and interval must be positive")
    for count in args.events:
        journal, source, monitor = build(count, args.interval)
        cp = monitor.checkpoints
        t0 = perf_counter_ns()
        verified = cp.history()
        cold, hot, anchor = split(verified)
        t1 = perf_counter_ns()
        publication = InMemoryPublication(verified)
        try:
            publication.publish((cold, hot, anchor), interrupt)
        except InterruptedPublication:
            assert publication.current == verified
            assert journal.records("synthetic") == verified
        else:
            raise AssertionError("publication interruption did not run")
        retried = split(verified)
        assert retried == (cold, hot, anchor)
        publication.publish(retried, lambda: None)
        archived, live, manifest = publication.current
        assert digest(archived) == manifest["archive"]
        assert archived + live == verified  # audit retains all transitions
        restore_target = SimpleNamespace(source=source, ledger=Ledger(monitor.ledger.policy, source.bundle))
        t2 = perf_counter_ns()
        cp.restore(restore_target)
        t3 = perf_counter_ns()
        candidate, ledger = recover_hot(source.bundle, monitor.ledger.policy, hot, anchor, cp.identity)
        t4 = perf_counter_ns()
        assert candidate.snapshot() == restore_target._session.snapshot()
        assert candidate.report() == restore_target._session.report()
        assert ledger.active == restore_target.ledger.active and ledger.closed == restore_target.ledger.closed
        assert (hot[-1]["seq"], hot[-1]["position"]) == (restore_target.revision, restore_target.cursor)
        for altered, manifest, identity in [
            ([dict(hot[0], snapshot={}), *hot[1:]], anchor, cp.identity),
            (hot, dict(anchor, head="wrong"), cp.identity),
            (hot, anchor, "wrong"),
        ]:
            try:
                recover_hot(source.bundle, monitor.ledger.policy, altered, manifest, identity)
            except ValueError:
                pass
            else:
                raise AssertionError("invalid compacted journal was accepted")
        size = lambda obj: len(encode(obj).encode())
        print(json.dumps(dict(
            events=count, hot_records=len(hot), original_bytes=size(verified),
            hot_bytes=size(hot), retained_archive_bytes=size(cold),
            manifest_bytes=size(anchor), compaction_ns=t1-t0,
            existing_restore_ns=t3-t2, hot_restore_ns=t4-t3,
        )))


if __name__ == "__main__":
    main()
