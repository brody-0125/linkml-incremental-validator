"""Single-writer snapshot validator. Each batch commits one candidate revision."""

from .dependencies import compile_index, changed_fields, schedule
from collections import defaultdict
from copy import deepcopy
from .impact import Trace
from .engine import validators, inspect_fields, resolve, evaluate
from .metrics import record_rule_body, record_rule_visit


def issue(code, focus, path="", message="", severity="ERROR"):
    return dict(code=code, focus=focus, path=path, message=message, severity=severity)


def put(mapping, key, items):
    if items:
        mapping[key] = items
    else:
        mapping.pop(key, None)


class Session:
    def __init__(self, bundle, data):
        if bundle["format"] != 1 or not isinstance(data, dict) or not data:
            raise ValueError("expected compiled bundle and class arrays")
        self.bundle = bundle
        self.checks = validators(bundle)
        self.model = self.bundle["model"]
        self.rules = {r["id"]: r for r in self.bundle["rules"]}
        self.targets = defaultdict(list)
        for rid, r in self.rules.items():
            self.targets[r["target"]].append(rid)
        self.classes = dict.fromkeys(data)
        self.rows = {}
        self.order = {}
        self.seq = 0
        self.rev = 0
        self.forward = {}
        self.incoming = defaultdict(dict)
        self.class_sizes = defaultdict(int)
        self.deferred_causes = {}
        self.dependencies = compile_index(self.bundle)
        self.local = {}
        self.missing = {}
        self.pending = set()
        self.counts = dict.fromkeys(self.rules, 0)
        self.active = set()
        self.failed = set()
        self.groups = {}
        self.membership = {}
        for c, rows in data.items():
            if c not in self.model or not isinstance(rows, list):
                raise ValueError("unknown class or invalid collection")
            for row in rows:
                k = self.key(c, row)
                if k in self.rows:
                    raise ValueError("duplicate key " + str(k))
                self.store(k, deepcopy(row))
        self.refresh(
            set(self.rows), {(rid, k) for k in self.rows for rid in self.targets[k[0]]}
        )

    def fork(self):
        """Return an independent working copy at the current revision.

        Treat the compiled bundle and validators as read-only. Forking must
        not race with writes to the parent. There is no automatic adoption:
        re-submit selected edits with a revision check on the parent.
        """
        return deepcopy(self, {id(self.bundle): self.bundle, id(self.checks): self.checks})

    def key(self, c, row):
        if c not in self.model or not isinstance(row, dict):
            raise ValueError("invalid class or row")
        x = row.get(self.model[c]["id"])
        if type(x) != str or not x:
            raise ValueError("stable nonempty string ID required")
        return c, x

    def store(self, k, row):
        for loc, t in self.forward.pop(k, []):
            edge = (k[0], loc.split("[")[0])
            group = self.incoming.get(t)
            if group and edge in group:
                group[edge].discard(k)
                if not group[edge]:
                    del group[edge]
                if not group:
                    del self.incoming[t]
        self.local.pop(k, None)
        if row is None:
            self.class_sizes[k[0]] -= 1
            del self.rows[k], self.order[k]
            return
        if k not in self.rows:
            self.class_sizes[k[0]] += 1
            self.order[k] = self.seq
            self.seq += 1
        self.rows[k] = row
        c, x = k
        refs = []
        errors = []
        inspect_fields(
            self.model[c]["fields"],
            row,
            c + "/" + x,
            lambda *args: errors.append(issue(*args)),
            refs,
            self.checks[c],
        )
        put(self.local, k, errors)
        edges = [(p, (t, y)) for _, p, t, y in refs]
        put(self.forward, k, edges)
        for loc, t in edges:
            edge = (k[0], loc.split("[")[0])
            self.incoming[t].setdefault(edge, set()).add(k)

    def parents(self, key):
        for group in self.incoming.get(key, {}).values():
            yield from group

    def refresh(self, changed, affected):
        for k in changed:
            put(
                self.missing,
                k,
                [
                    issue("REFERENCE", "/".join(k), p, t[0])
                    for p, t in self.forward.get(k, ())
                    if t not in self.rows
                ],
            )
        self.pending.update(affected)
        self.stats = dict(
            affected=len({k for _, k in affected}),
            rechecked=0,
            ruleVisits=0,
            uniquePeers=0,
            visitsByRule={},
            structuralRows=len(changed),
        )
        if self.local or self.missing:
            return
        groups = set()
        self.stats["rechecked"] = len({k for _, k in self.pending if k in self.rows})
        for rid, k in self.pending:
            c, x = k
            token = rid, k
            self.failed.discard(token)
            if token in self.active:
                self.active.remove(token)
                self.counts[rid] -= 1
            if token in self.membership:
                g = self.membership.pop(token)
                bucket = self.groups[g]
                if isinstance(bucket, set):
                    bucket.remove(k)
                else:
                    self.groups[g] = None
                groups.add(g)
            if k not in self.rows:
                continue
            self.stats["ruleVisits"] += 1
            hits = self.stats["visitsByRule"]
            hits[rid] = hits.get(rid, 0) + 1
            rule = self.rules[rid]

            def get(path, present=False):
                if present:
                    return path in self.rows[k]
                return resolve(self.model, self.rows, c, self.rows[k], path)

            record_rule_visit("when" in rule)
            if "when" in rule and not evaluate(rule["when"], get):
                continue
            record_rule_body()
            if "when" in rule:
                self.active.add(token)
                self.counts[rid] += 1
            if "unique" in rule:
                g = rid, tuple(tuple(get(p)) for p in rule["unique"])
                bucket = self.groups.get(g)
                if bucket is None:
                    self.groups[g] = k
                elif isinstance(bucket, set):
                    bucket.add(k)
                else:
                    self.groups[g] = {bucket, k}
                self.membership[token] = g
                groups.add(g)
            elif not evaluate(rule["assert"], get):
                self.failed.add(token)
        # The first row in snapshot order owns each key, even after a deletion.
        for g in groups:
            members = self.groups[g]
            if not members:
                del self.groups[g]
                continue
            if not isinstance(members, set):
                members = (members,)
            elif len(members) == 1:
                self.groups[g] = next(iter(members))
            first = min(members, key=self.order.get)
            for k in members:
                if (g[0], k) not in self.pending:
                    self.stats["uniquePeers"] += 1
                if k == first:
                    self.failed.discard((g[0], k))
                else:
                    self.failed.add((g[0], k))
        self.pending.clear()

    def rank(self, k):
        return self.classrank[k[0]], self.order[k]

    def report(self):
        self.classrank = {c: i for i, c in enumerate(self.classes)}
        structural = bool(self.local or self.missing)
        errors = []
        if structural:
            for cache in (self.local, self.missing):
                for k in sorted(cache, key=self.rank):
                    errors.extend(deepcopy(cache[k]))
        else:
            pos = {rid: i for i, rid in enumerate(self.rules)}
            for rid, k in sorted(
                self.failed, key=lambda t: (pos[t[0]], self.order[t[1]])
            ):
                r = self.rules[rid]
                errors.append(
                    issue(
                        rid,
                        "/".join(k),
                        r.get("field", ""),
                        r["message"],
                        r.get("severity", "ERROR"),
                    )
                )
        return dict(
            version=self.bundle["version"],
            stage="structure" if structural else "complete",
            evaluated=dict.fromkeys(self.rules, 0)
            if structural
            else {
                rid: self.counts[rid] if "when" in r else self.class_sizes[r["target"]]
                for rid, r in self.rules.items()
            },
            conforms=not any(e["severity"] == "ERROR" for e in errors),
            results=errors,
        )

    def snapshot(self):
        out = {c: [] for c in self.classes}
        for k in sorted(self.rows, key=self.order.get):
            out[k[0]].append(deepcopy(self.rows[k]))
        return out

    def apply(self, ops, *, expected_revision, explain=False):
        if type(expected_revision) != int or expected_revision != self.rev:
            raise ValueError("stale revision")
        if not isinstance(ops, list) or not ops:
            raise ValueError("nonempty batch required")
        updates = {}
        for o in ops:
            c = o["class"]
            if set(o) == {"class", "upsert"}:
                row = deepcopy(o["upsert"])
                k = self.key(c, row)
            elif set(o) == {"class", "delete"}:
                row = None
                k = c, o["delete"]
                if k not in self.rows:
                    raise ValueError("unknown deletion")
            else:
                raise ValueError("invalid change")
            if k in updates:
                raise ValueError("multiple writes to same key")
            updates[k] = row
        changes = changed_fields(self.rows, updates)
        trace = Trace() if explain else None
        before = schedule(self, changes, trace)
        structural = set(updates)
        for key, fields in changes.items():
            if fields is None:
                structural.update(self.parents(key))
        old = {k: (self.rows.get(k), self.order.get(k)) for k in updates}
        classes = self.classes.copy()
        try:
            for k, row in updates.items():
                self.classes.setdefault(k[0], None)
                self.store(k, row)
            if trace:
                trace.phase = "after"
            after = schedule(self, changes, trace)
            for key, fields in changes.items():
                if fields is None:
                    structural.update(self.parents(key))
            self.refresh(structural, before | after)
            result = self.report()
            if trace:
                cause = trace.export(self.stats)
                for rid, previous in self.deferred_causes.items():
                    cause.setdefault(
                        rid,
                        {
                            "visits": self.stats["visitsByRule"].get(rid, 0),
                            "causes": [],
                        },
                    )["deferred"] = previous
                if self.pending:
                    for rid, item in cause.items():
                        if item["causes"]:
                            self.deferred_causes[rid] = item["causes"]
                else:
                    self.deferred_causes.clear()
            elif not self.pending:
                self.deferred_causes.clear()
        except Exception:
            # Exceptional path only. Reconstruct the previous candidate in stable order.
            for k, (row, rank) in old.items():
                if row is None:
                    self.rows.pop(k, None)
                    self.order.pop(k, None)
                else:
                    self.rows[k] = row
                    self.order[k] = rank
            self.classes = classes
            restored = Session(self.bundle, self.snapshot())
            restored.rev = self.rev
            self.__dict__.update(restored.__dict__)
            raise
        self.rev += 1
        return dict(
            revision=self.rev,
            stats=dict(self.stats, changed=len(updates), deferred=len(self.pending)),
            report=result,
            **({"impact": cause} if trace else {}),
        )
