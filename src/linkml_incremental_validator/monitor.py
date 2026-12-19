"""Current-state monitor for a source exposing snapshot(), fetch() and bundle."""

from typing import Protocol
from .telemetry import measured
from .incremental import Session
from .operations import Ledger, Policy, presence
from .dependencies import changed_fields


class Source(Protocol):
    """One authorized domain partition, normalized class rows, stable string IDs."""

    bundle: dict

    def snapshot(self) -> dict[str, list[dict]]: ...
    def fetch(self, cls: str, ids: list[str]) -> dict[str, dict]: ...


class Monitor:
    def __init__(
        self,
        source: Source,
        *,
        position=None,
        policy=None,
        trusted_feed=False,
        journal=None,
        stream=None,
        checkpoint_interval=100,
        metrics=None,
    ):
        self.source = source
        self.metrics = metrics
        self.metric_errors = 0
        self.scope = "reachable" if hasattr(source, "scope") else "database"
        if self.scope == "reachable" and trusted_feed:
            raise ValueError("scoped mode requires closure verification")
        self.trusted_feed = trusted_feed is True
        self.position = position
        self.ledger = Ledger(policy or Policy("audit"), source.bundle)
        self._session = None
        self.revision = 0
        self.cursor = None
        self.dirty = True
        self.checkpoints = None
        self.poisoned = False
        if journal is not None:
            from .journal import Checkpoints

            self.checkpoints = Checkpoints(journal, stream, checkpoint_interval, self)
            self.checkpoints.restore(self)
        self.baseline = self.reconcile()

    def history(self):
        if not self.checkpoints:
            raise ValueError("journal disabled")
        return self.checkpoints.history()

    def _hold(self, reason, failed=False):
        self.dirty = True
        if self.poisoned:
            reason = "reopen_required"
        return dict(
            scope=self.scope,
            revision=self.revision,
            position=self.cursor,
            freshness="unverified",
            coverage="partial",
            action="hold",
            assessment="failed" if failed else "unknown",
            reason=reason,
            delta=None,
        )

    def _publish(self, s, *, cursor, ops=None, **details):
        r = self.ledger.evaluate(s.report(), presence(s))
        if self.checkpoints:
            self.poisoned = True
            self.checkpoints.save(self, s, r, ops, cursor)
            self.poisoned = False
        self.cursor = cursor
        self._session = s
        self.dirty = False
        self.revision += 1
        return dict(
            r,
            scope=self.scope,
            revision=self.revision,
            position=self.cursor,
            freshness="attested"
            if details.get("verification") == "feed"
            else "verified",
            **details,
        )

    def tick(self):
        """Explicit re-evaluation for expiry, even without a source change."""
        return self.reconcile()

    @measured
    def reconcile(self, *, stable_snapshot=False, _expected_position=None):
        """Rebuild independently. Without a cursor the caller must pin a snapshot."""
        if self.poisoned:
            return self._hold("reopen_required", True)
        if self.position is None and not stable_snapshot:
            return self._hold("snapshot_required")
        try:
            before = self.position() if self.position else None
            if _expected_position is not None and before != _expected_position:
                return self._hold("source_advanced")
            s = Session(self.source.bundle, self.source.snapshot())
            if self.position and (before is None or before != self.position()):
                return self._hold("unstable_read")
            previous = self._session
            drift = None
            if previous is not None:
                changed = changed_fields(previous.rows, s.rows)
                drift = sum(v is None or bool(v) for v in changed.values()) + len(
                    previous.rows.keys() - s.rows.keys()
                )
                # Preserve ownership of unique keys across backend row reordering.
                if any("unique" in r for r in s.rules.values()):
                    data = s.snapshot()
                    for c, rows in data.items():
                        field = s.model[c]["id"]
                        rows.sort(
                            key=lambda row: previous.order.get(
                                (c, row[field]), float("inf")
                            )
                        )
                    s = Session(self.source.bundle, data)
            if (
                self.checkpoints
                and not self.ledger.policy.waivers
                and self.dirty
                and previous
                and not drift
                and self.cursor == before
                and previous.report() == s.report()
            ):
                self.dirty = False
                return dict(
                    self.ledger.evaluate(s.report(), presence(s)),
                    revision=self.revision,
                    position=self.cursor,
                    strategy="restored",
                    freshness="verified",
                    scope=self.scope,
                    drift=0,
                )
            return self._publish(s, cursor=before, strategy="rebuild", drift=drift)
        except Exception as err:
            return self._hold(type(err).__name__, True)

    def _reconcile_batch(self, *, previous, position):
        if self.dirty or self.position is None:
            return self._hold("reconcile_required")
        if previous != self.cursor or position is None or position == previous:
            return self._hold("position_gap")
        return self.reconcile(_expected_position=position)

    @measured
    def refresh(self, changes, *, previous, position):
        """Caller supplies one complete committed batch and its predecessor token."""
        if self.dirty or self.position is None:
            return self._hold("reconcile_required")
        if previous != self.cursor or position is None or position == previous:
            return self._hold("position_gap")
        if not changes or any(
            not isinstance(ids, (list, tuple)) or not ids for ids in changes.values()
        ):
            return self._hold("missing_keys")
        try:
            if self.position() != position:
                return self._hold("source_advanced")
            s = self._session
            ops = []
            if self.scope == "reachable":
                # Re-evaluate membership when a reference moves. Never import unrelated keys.
                return self.reconcile(_expected_position=position)
            if self.trusted_feed:
                for c, ids in changes.items():
                    rows = self.source.fetch(c, ids)
                    id_field = s.model[c]["id"]
                    for x in dict.fromkeys(ids):
                        if x in rows:
                            row = rows[x]
                            if not isinstance(row, dict) or row.get(id_field) != x:
                                return self._hold("source_identity_mismatch", True)
                            ops.append({"class": c, "upsert": row})
                        elif (c, x) in s.rows:
                            ops.append({"class": c, "delete": x})
                        else:
                            return self._hold("unknown_deletion")
            else:
                # A cursor alone cannot prove the event contains every changed key.
                rows = {}
                for c, items in self.source.snapshot().items():
                    field = s.model[c]["id"]
                    for row in items:
                        key = (c, row[field])
                        if key in rows:
                            raise ValueError("duplicate key")
                        rows[key] = row
                announced = {(c, x) for c, ids in changes.items() for x in ids}
                diff = changed_fields(s.rows, rows)
                actual = {k for k, v in diff.items() if v is None or v} | (
                    s.rows.keys() - rows.keys()
                )
                if not actual.issubset(announced):
                    return self._hold("missing_change")
                for c, x in sorted(announced):
                    if (c, x) in rows:
                        ops.append({"class": c, "upsert": rows[c, x]})
                    elif (c, x) in s.rows:
                        ops.append({"class": c, "delete": x})
                    else:
                        return self._hold("unknown_deletion")
            if self.position() != position:
                return self._hold("unstable_read")
            out = s.apply(ops, expected_revision=s.rev, explain=True)
            return self._publish(
                s,
                cursor=position,
                ops=ops,
                strategy="incremental",
                verification="feed" if self.trusted_feed else "scan",
                stats=out["stats"],
                impact=out["impact"],
            )
        except Exception as err:
            return self._hold(type(err).__name__, True)
