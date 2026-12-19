"""Path-local JSON Patch for record fields. Structural edits use full replay."""

from copy import deepcopy
import jsonpatch
from jsonpointer import JsonPointer
from .document import flatten, escape, PATH
from .engine import validators, validate
from .incremental import Session


def same(a, b):
    if type(a) != type(b) and (
        type(a) not in (float, int) or type(b) not in (float, int)
    ):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(v, b[k]) for k, v in a.items())
    return a == b


def apply_ops(value, ops):
    for op in ops:
        if op["op"] == "test":
            if "value" not in op or not same(
                JsonPointer(op["path"]).resolve(value), op["value"]
            ):
                raise jsonpatch.JsonPatchTestFailed(op["path"])
        else:
            value = jsonpatch.apply_patch(value, [op], in_place=True)
    return value


class PatchSession:
    def __init__(
        self, bundle, document, *, catalog=None, mode="auto", small=3, dense=0.40
    ):
        if (
            mode not in ("auto", "full", "incremental")
            or small < 0
            or not 0 < dense <= 1
        ):
            raise ValueError("invalid policy")
        self.bundle = bundle
        self.catalog = deepcopy(catalog)
        self.checks = validators(bundle)
        self.mode, self.small, self.dense = mode, small, dense
        self.rev = 0
        self._load(deepcopy(document))

    def _load(self, doc):
        loc = {}
        unknown = []
        invalid_rows = False
        if "document" in self.bundle:
            data = flatten(self.bundle, doc, self.catalog, locations=loc)
        else:
            if self.catalog:
                raise ValueError("include referenced rows in the flat document")
            data = {}
            if isinstance(doc, dict):
                for p, rows in doc.items():
                    c = self.bundle["collections"].get(p)
                    if c is None:
                        unknown.append(p)
                        continue
                    data[c] = rows
                    if not isinstance(rows, list):
                        invalid_rows = True
                        continue
                    id_field = self.bundle["model"][c]["id"]
                    ids = set()
                    for i, row in enumerate(rows):
                        key = row.get(id_field) if isinstance(row, dict) else None
                        if type(key) is not str or not key:
                            # Keep locations for valid siblings so Gate can defer their findings.
                            invalid_rows = True
                            continue
                        if key in ids:
                            invalid_rows = True
                        ids.add(key)
                        loc["/" + escape(p) + "/" + str(i)] = (c, key)
        n = len(loc)
        indexed = self.mode == "incremental" or self.mode == "auto" and n > self.small
        can_index = indexed and data and not (unknown or invalid_rows)
        session = Session(self.bundle, data) if can_index else None
        report = (
            session.report()
            if session
            else validate(self.bundle, data, _checks=self.checks, _unknown_collections=unknown)
        )
        self._doc, self.locations, self.session, self._report = (
            doc,
            loc,
            session,
            report,
        )

    def fork(self):
        """Copy approved state without rerunning validation.

        Compiled schemas and their read-only validators are reused; the
        document, reports, and every mutable index are isolated. Forking
        must not race with a parent write. There is no automatic adoption.
        """
        memo = {id(self.bundle): self.bundle, id(self.checks): self.checks}
        if self.session is not None:
            memo[id(self.session.checks)] = self.session.checks
        return deepcopy(self, memo)

    def snapshot(self):
        return deepcopy(self._doc)

    def report(self):
        return deepcopy(self._report)

    def _local(self, ops):
        # Group operations on direct fields. No document or sibling-array copy.
        updates = {}
        parents = {}
        for op in ops:
            if op["op"] not in ("replace", "add", "remove", "test"):
                return None
            path = op["path"]
            if not path:
                return None
            parent, _, token = path.rpartition("/")
            key = self.locations.get(parent)
            if not key:
                return None
            field = JsonPointer("/" + token).parts[0]
            cls = key[0]
            if field in (
                PATH,
                self.bundle["model"][cls]["id"],
            ) or field in self.bundle.get("document", {}).get("edges", {}).get(cls, {}):
                return None
            if key not in updates:
                updates[key] = dict(self.session.rows[key])
                parents[key] = (JsonPointer(parent).resolve(self._doc), set())
            row = updates[key]
            apply_ops(row, [dict(op, path="/" + token)])
            if op["op"] != "test":
                parents[key][1].add(field)
        return updates, parents

    def apply(self, ops, *, expected_revision, explain=True):
        if type(expected_revision) != int or expected_revision != self.rev:
            raise ValueError("stale revision")
        if not isinstance(ops, list):
            raise ValueError("expected JSON Patch array")
        ops = deepcopy(ops)
        for op in ops:
            if (
                not isinstance(op, dict)
                or not isinstance(op.get("path"), str)
                or "op" not in op
            ):
                raise ValueError("invalid patch")
            JsonPointer(op["path"])
        reason = "forced" if self.mode == "full" else "small"
        local = None
        if self.session and ops:
            reason = "structural"
            local = self._local(ops)
            if (
                local
                and self.mode == "auto"
                and len(local[0]) >= self.dense * len(self.locations)
            ):
                local = None
                reason = "dense"
        if not ops:
            result = dict(
                report=self.report(), stats=dict(strategy="noop", ruleVisits=0)
            )
        elif local is None:
            candidate = apply_ops(deepcopy(self._doc), ops)
            self._load(candidate)
            report = self.report()
            result = dict(
                report=report,
                stats=dict(strategy="full", reason=reason, scanned=len(self.locations)),
            )
            if explain:
                result["impact"] = {
                    r: dict(reason=reason, evaluated=n)
                    for r, n in report["evaluated"].items()
                }
        else:
            updates, parents = local
            result = self.session.apply(
                [{"class": k[0], "upsert": row} for k, row in updates.items()],
                expected_revision=self.session.rev,
                explain=explain,
            )
            for k, (obj, fields) in parents.items():
                for f in fields:
                    if f in updates[k]:
                        obj[f] = updates[k][f]
                    else:
                        obj.pop(f, None)
            result["stats"].update(strategy="incremental", scanned=len(updates))
            self._report = deepcopy(result["report"])
        self.rev += 1
        result["revision"] = self.rev
        return result
