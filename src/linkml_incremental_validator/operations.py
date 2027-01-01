"""Single writer. Every ledger belongs to exactly one dataset and rule bundle."""

from copy import deepcopy
from dataclasses import dataclass, asdict
from time import time
from math import isfinite
from .incremental import Session
from .patch import PatchSession
from .metrics import empty_work, measure_rule_work
from .repair import assess


@dataclass(frozen=True)
class Waiver:
    code: str
    focus: str
    approver: str
    reason: str
    expires_at: float

    def __post_init__(self):
        if (
            not all(
                isinstance(v, str) and v.strip()
                for v in (self.code, self.focus, self.approver, self.reason)
            )
            or type(self.expires_at) not in (float, int)
            or not isfinite(self.expires_at)
        ):
            raise ValueError("invalid waiver")


@dataclass(frozen=True)
class Policy:
    mode: str = "strict"
    block_warnings: bool = False
    always_block: tuple[str, ...] = ()
    waivers: tuple[Waiver, ...] = ()

    def __post_init__(self):
        if (
            type(self.waivers) != tuple
            or not all(isinstance(w, Waiver) for w in self.waivers)
            or len({(w.code, w.focus) for w in self.waivers}) != len(self.waivers)
            or self.mode not in ("strict", "no_new_errors", "repair", "audit")
            or type(self.block_warnings) is not bool
            or not isinstance(self.always_block, tuple)
            or not all(isinstance(k, str) and k for k in self.always_block)
        ):
            raise ValueError("invalid policy")

    def decide(self, report, delta, repair=None):
        if self.mode == "audit":
            return "notify" if report["results"] else "record"
        if any(e["code"] in self.always_block for e in report["results"]):
            return "reject"
        if repair is not None:
            # Rules were not evaluated before the edit. Findings that appear
            # with the last repair cannot be blamed on it.
            return "allow" if repair["fixed"] and not repair["introduced"] else "reject"
        if report["stage"] != "complete":
            return "reject"
        candidates = (
            report["results"]
            if self.mode == "strict"
            else delta["opened"] + delta["reopened"]
        )
        return (
            "reject"
            if any(self.block_warnings or e["severity"] == "ERROR" for e in candidates)
            else "allow"
        )


class Ledger:
    """Keep last known findings until a comparable evaluation supersedes them."""

    def __init__(self, policy, bundle):
        if (set(policy.always_block) | {w.code for w in policy.waivers}) - {
            rule["id"] for rule in bundle["rules"]
        }:
            raise ValueError("unknown blocking rule")
        if {w.code for w in policy.waivers} & set(policy.always_block):
            raise ValueError("mandatory rule cannot be waived")
        self.policy = policy
        self.active = {}
        self.closed = set()

    def evaluate(self, report, present, *, admission=False, preview=False, repair=None):
        structure = report["stage"] != "complete"
        current = {}
        delta = {
            k: []
            for k in (
                "opened",
                "reopened",
                "unchanged",
                "resolved",
                "retired",
                "deferred",
            )
        }
        for e in report["results"]:
            key = (
                report["stage"],
                e["code"],
                e["focus"],
                e["path"],
                e["message"] if structure else "",
            )
            if key in current:
                continue
            current[key] = e
            state = (
                "unchanged"
                if key in self.active
                else "reopened"
                if key in self.closed
                else "opened"
            )
            delta[state].append(e)
        ended = set()
        for key, e in self.active.items():
            if key in current:
                continue
            if not present(e["focus"]):
                state = "retired"
            elif structure and key[0] == "complete":
                state = "deferred"
                current[key] = e
            else:
                state = "resolved"
            delta[state].append(e)
            if state != "deferred":
                ended.add(key)
        decision_report, decision_delta = report, delta
        excepted = []
        if self.policy.waivers and not structure:
            now = time()
            approvals = {(w.code, w.focus): w for w in self.policy.waivers}

            def visible(e):
                w = approvals.get((e["code"], e["focus"]))
                return not w or now >= w.expires_at

            excepted = [
                asdict(approvals[e["code"], e["focus"]])
                for e in report["results"]
                if not visible(e)
            ]
            decision_report = dict(
                report, results=list(filter(visible, report["results"]))
            )
            decision_delta = {
                k: list(filter(visible, items)) for k, items in delta.items()
            }
            # Expired exceptions must not be grandfathered by no_new_errors.
            decision_delta["opened"] += [
                e
                for e in decision_delta["unchanged"]
                if (e["code"], e["focus"]) in approvals
            ]
        result = dict(
            excepted=excepted,
            report=report,
            delta=deepcopy(delta),
            coverage="partial" if structure else "complete",
            assessment="valid" if report["conforms"] else "invalid",
            action=self.policy.decide(decision_report, decision_delta, repair),
        )
        if repair is not None:
            result["repair"] = dict(
                repair, unattributed=[] if structure else deepcopy(report["results"])
            )
        if not preview and (not admission or result["action"] == "allow"):
            self.active = deepcopy(current)
            self.closed.update(ended)
            self.closed.difference_update(current)
        return result


def presence(session):
    if isinstance(session, Session):
        return lambda focus: tuple(focus.split("/", 1)) in session.rows
    keys = set(session.locations.values())
    if session.catalog:
        for c, rows in session.catalog.items():
            keys.update((c, r[session.bundle["model"][c]["id"]]) for r in rows)
    return lambda focus: tuple(focus.split("/", 1)) in keys


class Gate:
    """Local admission. The caller transfers exclusive session ownership."""

    def __init__(self, session, policy=Policy()):
        if not isinstance(session, (Session, PatchSession)):
            raise TypeError("expected Session or PatchSession")
        self._session = session
        self._shadow = None
        self._ledger = Ledger(policy, session.bundle)
        self.baseline = self._ledger.evaluate(session.report(), presence(session))

    @property
    def revision(self):
        return self._session.rev

    def snapshot(self):
        return self._session.snapshot()

    def baseline_decision(self, *, expected_revision):
        """Evaluate the current approved state without a patch or ledger write."""
        s = self._session
        if type(expected_revision) != int or expected_revision != s.rev:
            raise ValueError("stale revision")
        result = self._ledger.evaluate(
            s.report(), presence(s), admission=True, preview=True
        )
        return dict(result, revision=s.rev, committed=False, scope="local", freshness="local")

    def _evaluate(self, ops, expected_revision, submit):
        s = self._session
        if type(expected_revision) != int or expected_revision != s.rev:
            raise ValueError("stale revision")
        shadow, self._shadow = self._shadow, None
        with measure_rule_work() as construction:
            if type(s) is PatchSession:
                candidate = s.fork()
            elif isinstance(s, PatchSession):
                candidate = PatchSession(
                    s.bundle,
                    s.snapshot(),
                    catalog=s.catalog,
                    mode=s.mode,
                    small=s.small,
                    dense=s.dense,
                )
            else:
                candidate = (
                    shadow if shadow is not None else Session(s.bundle, s.snapshot())
                )
        with measure_rule_work() as evaluation:
            out = candidate.apply(ops, expected_revision=candidate.rev, explain=True)
        repair = None
        if self._ledger.policy.mode == "repair" and s.report()["stage"] != "complete":
            repair = assess(s, candidate)
        result = self._ledger.evaluate(
            out["report"],
            presence(candidate),
            admission=True,
            preview=not submit,
            repair=repair,
        )
        accepted = submit and result["action"] == "allow"
        if accepted:
            candidate.rev = s.rev + 1
            self._session = candidate
        # Reuse a private replica only when the original row order is preserved.
        # A failed update of that replica invalidates the cache, never the live state.
        restoration = empty_work()
        if (
            isinstance(s, Session)
            and s.report()["stage"] == "complete"
            and out["report"]["stage"] == "complete"
        ):
            replica = s if accepted else candidate
            try:
                if accepted:
                    replay = ops
                else:
                    replay = []
                    for op in ops:
                        c = op["class"]
                        if "upsert" not in op:
                            break
                        k = s.key(c, op["upsert"])
                        replay.append(
                            {"class": c, "upsert": s.rows[k]}
                            if k in s.rows
                            else {"class": c, "delete": k[1]}
                        )
                if len(replay) == len(ops):
                    with measure_rule_work() as restoration:
                        replica.apply(replay, expected_revision=replica.rev)
                    self._shadow = replica
            except Exception:
                self._shadow = None
        phases = dict(
            candidateInitialization=construction, candidateEvaluation=evaluation,
            shadowReplay=restoration if accepted else empty_work(),
            restoration=empty_work() if accepted else restoration,
        )
        total = {key: sum(p[key] for p in phases.values()) for key in construction}
        out["cost"] = dict(phases=phases, total=total)
        return dict(out, **result, committed=accepted) | dict(
            revision=self.revision, scope="local", freshness="local"
        )

    def preview(self, ops, *, expected_revision):
        return self._evaluate(ops, expected_revision, False)

    def submit(self, ops, *, expected_revision):
        return self._evaluate(ops, expected_revision, True)
