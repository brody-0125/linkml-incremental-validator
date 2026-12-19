"""One row per publication. Backends must atomically append in a single writer stream."""

from typing import Protocol
from hashlib import sha256
import json
from dataclasses import asdict
from time import time_ns
from .incremental import Session
from .operations import Ledger, presence


def encode(x):
    return json.dumps(x, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def digest(x):
    return sha256(encode(x).encode()).hexdigest()


def _tuple_paths(value, path=()):
    """Save tuple locations only; the position itself remains JSON-compatible."""
    if type(value) is tuple:
        yield list(path)
    if isinstance(value, (tuple, list)):
        for index, item in enumerate(value):
            yield from _tuple_paths(item, (*path, index))
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _tuple_paths(item, (*path, key))


def _restore_position(record):
    value = record["position"]
    if "position_tuple_paths" not in record:
        return value
    tuples = {tuple(path) for path in record["position_tuple_paths"]}

    def restore(value, path):
        if isinstance(value, (tuple, list)):
            items = [restore(item, (*path, index)) for index, item in enumerate(value)]
            return tuple(items) if path in tuples else items
        if isinstance(value, dict):
            return {key: restore(item, (*path, key)) for key, item in value.items()}
        return value

    return restore(value, ())


class Journal(Protocol):
    def records(self, stream: str) -> list[dict]: ...
    def append(self, stream: str, record: dict) -> None: ...


class Checkpoints:
    def __init__(self, backend, stream, interval, monitor):
        if not stream or type(stream) != str or type(interval) != int or interval < 1:
            raise ValueError(
                "explicit stream and positive checkpoint interval required"
            )
        self.backend, self.stream, self.interval = backend, stream, interval
        self.identity = digest(
            [
                stream,
                monitor.source.bundle,
                getattr(monitor.source, "scope", None),
                asdict(monitor.ledger.policy),
            ]
        )
        self.last = None

    def history(self):
        data = self.backend.records(self.stream)
        parent = None
        for i, r in enumerate(data, 1):
            if (
                r["seq"] != i
                or r["previous"] != parent
                or r["identity"] != self.identity
            ):
                raise ValueError(
                    "journal discontinuity or incompatible scope, rules or policy"
                )
            parent = digest(r)
        return data

    def save(self, m, s, result, ops, cursor):
        seq = m.revision + 1
        item = dict(
            seq=seq,
            previous=self.last,
            identity=self.identity,
            position=cursor,
            time_ns=time_ns(),
            delta=result["delta"],
            action=result["action"],
            assessment=result["assessment"],
            exceptions=result.get("excepted", []),
            report_hash=digest(result["report"]),
        )
        tuple_paths = list(_tuple_paths(cursor))
        if tuple_paths:
            item["position_tuple_paths"] = tuple_paths
        if ops is None or seq % self.interval == 0:
            item.update(
                snapshot=s.snapshot(),
                active=list(m.ledger.active.items()),
                closed=sorted(m.ledger.closed),
            )
        else:
            item["ops"] = ops
        checksum = digest(item)
        self.backend.append(self.stream, item)
        self.last = checksum

    def restore(self, m):
        data = self.history()
        if not data:
            return
        start = next((i for i in range(len(data) - 1, -1, -1)
                      if "snapshot" in data[i]), None)
        if start is None:
            raise ValueError("journal checkpoint missing")
        state = data[start]
        s = Session(m.source.bundle, state["snapshot"])
        ledger = Ledger(m.ledger.policy, m.source.bundle)
        ledger.active = {tuple(k): v for k, v in state["active"]}
        ledger.closed = set(map(tuple, state["closed"]))
        report = s.report()
        if digest(report) != state["report_hash"]:
            raise ValueError("validation replay mismatch")
        for r in data[start + 1:]:
            report = s.apply(r["ops"], expected_revision=s.rev)["report"]
            out = ledger.evaluate(report, presence(s))
            if out["delta"] != r["delta"]:
                raise ValueError("lifecycle replay mismatch")
            if digest(report) != r["report_hash"]:
                raise ValueError("validation replay mismatch")
        self.last = digest(data[-1])
        m.revision, m.cursor, m._session, m.ledger = (
            data[-1]["seq"], _restore_position(data[-1]), s, ledger
        )
