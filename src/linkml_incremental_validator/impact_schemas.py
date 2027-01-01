"""Compare one dataset under two compiled schemas."""

from collections import Counter
import re

from .document import PATH
from .impact_snapshots import Link, attribute
from .incremental import issue
from .patch import PatchSession
from .repair import _rows, defects

# Positions in the generated list, not names. See native.prepare.
GENERATED = re.compile(r"NATIVE-\d{4,}")


class _SchemaLink(Link):
    """Correspondence of classes, fields and rules across two bundles."""

    def __init__(self, old, new, renames):
        renames = renames or {}
        if not isinstance(renames, dict) or set(renames) - {"classes", "fields"}:
            raise ValueError("renames accepts classes and fields")
        self.old, self.new = old["model"], new["model"]
        declared = dict(renames.get("classes", {}))
        for a, b in declared.items():
            if a not in self.old or (b is not None and b not in self.new):
                raise ValueError(f"unknown class rename {a}: {b}")
        # None states that a class has no successor, even if the name is reused.
        self.unrelated = {a for a, b in declared.items() if b is None}
        self.forward = {a: b for a, b in declared.items() if b is not None}
        if len(set(self.forward.values())) != len(self.forward):
            raise ValueError("two classes share one rename target")
        # Each bundle has one document root, so its name carries no information.
        self.roots = [b.get("document", {}).get("root") for b in (old, new)]
        a, b = self.roots
        if a and b and a not in declared and b not in self.forward.values():
            self.forward[a] = b
        taken = set(self.forward.values())
        for name in self.old:
            if name not in declared and name not in self.forward and name in self.new and name not in taken:
                self.forward[name] = name
        self.back = {b: a for a, b in self.forward.items()}

        self.fields = {}
        for path, b in renames.get("fields", {}).items():
            cls, _, a = path.partition(".")
            if (
                cls not in self.forward
                or a not in self.old[cls]["fields"]
                or b not in self.new[self.forward[cls]]["fields"]
            ):
                raise ValueError(f"unknown field rename {path}: {b}")
            self.fields[cls, a] = b
        for cls, target in self.forward.items():
            names = [self.field(cls, f) for f in self.old[cls]["fields"]]
            if len(set(names)) != len(names):
                raise ValueError(f"field renames collide on {target}")
        self._link_rules(old["rules"], new["rules"])

    def cls(self, name):
        return self.back.get(name)

    def rule(self, rid):
        return self.rules.get(rid)

    def field(self, cls, name):
        return self.fields.get((cls, name), name)

    def _path(self, cls, path):
        out = []
        for part in path.split("."):
            out.append(self.field(cls, part))
            cls = self.old[cls]["fields"][part].get("ref")
        return ".".join(out)

    def _expression(self, cls, expr):
        op, a = next(iter(expr.items()))
        if op in ("all", "any", "one"):
            return {op: [self._expression(cls, e) for e in a]}
        if op == "not":
            return {op: self._expression(cls, a)}
        if op == "matches":
            return {op: [self._path(cls, a[0]), a[1]]}
        if op in ("exists", "distinct", "required_key"):
            return {op: self._path(cls, a)}
        return {
            op: [
                {k: v if k == "value" else self._path(cls, v) for k, v in term.items()}
                for term in a
            ]
        }

    def _definition(self, rule):
        """Express an earlier rule in current names, without its label."""
        cls = rule["target"]
        out = dict(target=self.forward.get(cls), severity=rule.get("severity", "ERROR"))
        for name in ("when", "assert"):
            if name in rule:
                out[name] = self._expression(cls, rule[name])
        if "unique" in rule:
            out["unique"] = [self._path(cls, p) for p in rule["unique"]]
        return out

    def _link_rules(self, old, new):
        def current(rule):
            out = {k: rule[k] for k in ("target", "when", "assert", "unique") if k in rule}
            return dict(out, severity=rule.get("severity", "ERROR"))

        before = {r["id"]: self._definition(r) for r in old}
        after = {r["id"]: current(r) for r in new}
        self.rules = {}
        modified = set()
        for rid, rule in after.items():
            if GENERATED.fullmatch(rid) or rid not in before:
                continue
            modified.update([rid] if before[rid] != rule else [])
            # A finding that turns from a warning into an error is a new one.
            if before[rid]["severity"] == rule["severity"]:
                self.rules[rid] = rid
        named = {rid for rid in after if rid in before and not GENERATED.fullmatch(rid)}
        spare = [rid for rid in before if rid not in named]
        for rid, rule in after.items():
            if rid in named:
                continue
            # A generated number, or an author's new name for a generated rule,
            # says nothing about identity. Only the same definition does.
            match = next(
                (
                    s
                    for s in spare
                    if before[s] == rule
                    and (GENERATED.fullmatch(rid) or GENERATED.fullmatch(s))
                ),
                None,
            )
            if match is not None:
                spare.remove(match)
                self.rules[rid] = match
        added = {rid for rid in after if rid not in named and rid not in self.rules}
        self.altered = added | modified
        self.rule_changes = dict(
            added=sorted(added), modified=sorted(modified), removed=sorted(spare)
        )


def _constraints(shape, name):
    """Generated property schema without labels, references or nullability."""

    def visit(node, seen=()):
        if isinstance(node, list):
            return [visit(x, seen) for x in node]
        if not isinstance(node, dict):
            return node
        ref = node.get("$ref")
        if ref and ref not in seen:
            target = shape["$defs"].get(ref.rpartition("/")[2], {})
            return visit({**target, **{k: v for k, v in node.items() if k != "$ref"}}, (*seen, ref))
        out = {k: visit(v, seen) for k, v in node.items() if k not in ("title", "description")}
        kinds = out.get("type")
        if isinstance(kinds, list):
            kinds = [k for k in kinds if k != "null"]
            out["type"] = kinds[0] if len(kinds) == 1 else kinds
        return out

    return visit(shape["properties"].get(name, {}))


def _schema_changes(old, new, link):
    def describe(bundle, cls, field):
        spec = bundle["model"][cls]["fields"][field]
        shape = bundle["model"][cls]["shape"]
        target = spec.get("ref")
        if bundle is old and target:
            target = link.forward.get(target, target)
        return {
            "required": field in shape["required"],
            "range": target or spec["type"],
            "multivalued": spec["many"],
            "inlined": bundle.get("document", {}).get("edges", {}).get(cls, {}).get(field),
            "constraints": _constraints(shape, field),
        }

    def visible(model, cls):
        return [f for f in model[cls]["fields"] if f != PATH]

    classes = dict(
        added=sorted(new["model"].keys() - link.back.keys()),
        removed=sorted(old["model"].keys() - link.forward.keys()),
        renamed=sorted([a, b] for a, b in link.forward.items() if a != b),
        changed=[],
    )
    fields = dict(added=[], removed=[], renamed=[], changed=[])
    for cls, target in sorted(link.forward.items()):
        a, b = old["model"][cls], new["model"][target]
        ids = [None if m["id"] == PATH else m["id"] for m in (a, b)]
        extra = [m["shape"]["additionalProperties"] for m in (a, b)]
        change = {}
        if ids[0] != ids[1] and (None in ids or link.field(cls, ids[0]) != ids[1]):
            change["identifier"] = ids
        if extra[0] != extra[1]:
            change["extra_keys"] = extra
        if change:
            classes["changed"].append(dict({"class": target}, **change))
        names = {link.field(cls, f): f for f in visible(old["model"], cls)}
        for field in visible(new["model"], target):
            now = describe(new, target, field)
            label = f"{target}.{field}"
            if field not in names:
                fields["added"].append(dict(field=label, required=now["required"]))
                continue
            earlier = names.pop(field)
            if earlier != field:
                fields["renamed"].append([f"{cls}.{earlier}", label])
            was = describe(old, cls, earlier)
            differ = {k: [was[k], now[k]] for k in now if was[k] != now[k]}
            if differ:
                fields["changed"].append(dict({"field": label}, **differ))
        fields["removed"].extend(f"{cls}.{f}" for f in names.values())
    pairs = [
        {(name, link.forward.get(c) if bundle is old else c)
         for name, c in bundle["collections"].items()}
        for bundle in (old, new)
    ]
    return dict(
        classes=classes,
        fields=fields,
        collections=dict(
            added=sorted(name for name, _ in pairs[1] - pairs[0]),
            removed=sorted(name for name, _ in pairs[0] - pairs[1]),
        ),
        rules=link.rule_changes,
    )


def _untracked(before, after, link):
    """Find records whose earlier or later counterpart cannot be determined."""
    was = {cls for cls, _ in _rows(before)}
    now = {cls for cls, _ in _rows(after)}
    gone = was - link.forward.keys() - link.unrelated - {link.roots[0]}
    fresh = now - link.back.keys() - {link.roots[1]}
    removed, added = (set(gone), set(fresh)) if gone and fresh else (set(), set())
    for a, b in link.forward.items():
        if a in was and b in now:
            if (link.old[a]["id"] == PATH) != (link.new[b]["id"] == PATH):
                removed.add(a)
                added.add(b)
    return dict(before=sorted(removed), after=sorted(added)) if removed else None


def _structural(before, after, link):
    """Compare defects by place and kind. Messages restate the schema."""

    def count(session, earlier):
        found = Counter()
        for (code, focus, path, message), n in defects(session).items():
            cls, slash, x = focus.partition("/")
            head, sep, rest = path.partition("/")
            if earlier:
                if code == "REFERENCE":
                    target, _, y = message.removeprefix("missing ").partition("/")
                    message = f"missing {link.forward.get(target, target)}/{y}"
                head = link.field(cls, head)
                cls = link.forward.get(cls, cls)
            if code == "REQUIRED":
                name = re.match(r"'(.*)' is a required property", message)
                if name and not path:
                    head = name[1]
                    if earlier:
                        head = link.field(focus.partition("/")[0], head)
                    message = f"'{head}' is a required property"
            key = code, cls + slash + x, head + sep + rest, (
                message if code == "REFERENCE" else ""
            )
            found[key] += n
            samples[earlier].setdefault(key, message)
        return found

    samples = {True: {}, False: {}}
    old, new = count(before, True), count(after, False)

    def export(found, earlier):
        return [
            issue(*key[:3], samples[earlier][key]) for key in sorted(found.elements())
        ]

    return dict(
        introduced=export(new - old, False),
        persisting=export(new & old, False),
        resolved=export(old - new, True),
    )


def schema_impact(
    old, new, before, after=None, *, renames=None, catalog=None, new_catalog=None
):
    """Report what adopting a compiled schema does to an existing dataset.

    before is a document for the old bundle. after is its migrated version, or
    None to check the unchanged document. Names are never guessed: declare
    renames as {"classes": {"Old": "New"}, "fields": {"Old.slot": "slot2"}},
    and map a class to None when no record continues in the new schema.
    """
    link = _SchemaLink(old, new, renames)
    result = dict(changes=_schema_changes(old, new, link))
    a = PatchSession(old, before, catalog=catalog, mode="incremental")
    result.update(before_stage=a.report()["stage"])
    try:
        b = PatchSession(
            new,
            before if after is None else after,
            catalog=catalog if new_catalog is None else new_catalog,
            mode="incremental",
        )
    except ValueError as err:
        return dict(
            result, assessment="unknown", reason="document", message=str(err),
            after_stage=None, conforms=False, report=None,
        )
    report = b.report()
    result.update(
        after_stage=report["stage"], conforms=report["conforms"], report=report
    )
    untracked = _untracked(a, b, link)
    if untracked:
        return dict(result, assessment="unknown", reason="identity", untracked=untracked)
    result["structure"] = _structural(a, b, link)
    if result["before_stage"] != "complete" or report["stage"] != "complete":
        return dict(result, assessment="unknown", reason="structure")
    found = attribute(a.session, b.session, link, link.fields)
    return dict(result, records=found.pop("changes"), **found)
