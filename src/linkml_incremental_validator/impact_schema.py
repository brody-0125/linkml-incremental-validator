"""Preview what a schema change does to existing data.

Names are the only evidence that two classes or fields are the same one. An
equal name matches; a new name must be declared. Removing one name while adding
another could be a rename, so it is reported as unknown instead of guessed.
"""

from collections import Counter
import re

from jsonpointer import JsonPointer

from .document import PATH
from .impact_snapshots import _classify, _match, _signatures
from .patch import PatchSession

ROOT = "#"
AUTO_ID = re.compile(r"NATIVE-\d{4,}")


# Schema correspondence


def _expand(schema, defs, seen=()):
    """Inline $ref and drop prose, so that only validation behavior is compared."""
    if isinstance(schema, list):
        return [_expand(x, defs, seen) for x in schema]
    if not isinstance(schema, dict):
        return schema
    out = {
        k: _expand(v, defs, seen)
        for k, v in schema.items()
        if k != "$ref" and not (k in ("title", "description") and isinstance(v, str))
    }
    name = str(schema.get("$ref", "")).rpartition("/")[2]
    if name in defs and name not in seen:
        out["$ref"] = _expand(defs[name], defs, (*seen, name))
    elif name:
        out["$ref"] = name
    return out


def _without_null(schema):
    """Undo the nullability that LinkML gives to optional slots."""
    out = dict(schema)
    kind = out.get("type")
    if isinstance(kind, list):
        kind = [t for t in kind if t != "null"]
        out["type"] = kind[0] if len(kind) == 1 else kind
    rest = []
    for part in out.pop("allOf", []):
        if part.get("if") == {"not": {"type": "null"}} and "then" in part:
            out.update(part["then"])
        else:
            rest.append(part)
    if rest:
        out["allOf"] = rest
    for name in ("anyOf", "oneOf"):
        options = [x for x in out.pop(name, []) if x != {"type": "null"}]
        if len(options) == 1:
            out.update(options[0])
        elif options:
            out[name] = options
    out.pop("minItems", None)
    return out


def _describe(bundle):
    """Return the root name and comparable class descriptions.

    A flat bundle has no root row or root name. Its collections still are root
    fields, so they are described under "#".
    """
    tree = bundle.get("document")
    out = {}
    for cls, spec in bundle["model"].items():
        shape = spec["shape"]
        fields = {}
        for name, meta in spec["fields"].items():
            if name == PATH:
                continue
            fields[name] = dict(
                required=max(meta["min"], int(name in shape["required"])),
                ref=meta.get("ref"),
                limits=(meta["type"], meta["many"], meta["max"], meta.get("values")),
                layout=(tree["edges"][cls].get(name) if tree else None),
                schema=_expand(shape["properties"].get(name, {}), shape["$defs"]),
            )
        out[cls] = dict(
            id=spec["id"],
            fields=fields,
            extra=_expand(shape["additionalProperties"], shape["$defs"]),
        )
    if tree:
        return tree["root"], out
    out[ROOT] = dict(
        id=PATH,
        extra=False,
        fields={
            p: dict(
                required=0, ref=c, limits=("string", True, None, None), layout="list", schema=None
            )
            for p, c in bundle["collections"].items()
        },
    )
    return ROOT, out


def _pair(old, new, declared, plausible=lambda a, b: True):
    """Pair names. Return pairs, removed, added, and problems as (old names, new names)."""
    pairs, removed, loose = {}, [], []
    for name in old:
        if name in declared:
            if declared[name] is None:
                removed.append(name)
            else:
                pairs[name] = declared[name]
        elif name in new:
            pairs[name] = name
        else:
            loose.append(name)
    problems = []
    for target, count in Counter(pairs.values()).items():
        if count > 1:
            sources = [k for k, v in pairs.items() if v == target]
            problems.append((sources, [target]))
            for name in sources:
                del pairs[name]
    taken = set(pairs.values()).union(*(p[1] for p in problems))
    added = [name for name in new if name not in taken]
    claimed = set()
    for name in loose:
        candidates = [x for x in added if plausible(name, x)]
        if candidates:
            problems.append(([name], candidates))
            claimed.update(candidates)
        else:
            removed.append(name)
    return pairs, removed, [x for x in added if x not in claimed], problems


def _declared(renames, a, b, root_a, root_b):
    """Validate the caller's renames against both schemas."""
    renames = renames or {}
    if set(renames) - {"classes", "fields"}:
        raise ValueError("renames accepts classes and fields")
    classes = {}
    for old, new in renames.get("classes", {}).items():
        old = root_a if old == ROOT else old
        new = root_b if new == ROOT else new
        if old not in a or (new is not None and new not in b):
            raise ValueError(f"unknown class rename: {old} to {new}")
        classes[old] = new
    fields = {}
    for path, new in renames.get("fields", {}).items():
        cls, _, field = path.rpartition(".")
        cls = root_a if cls == ROOT else cls
        if cls not in a or field not in a[cls]["fields"]:
            hint = "; write a flat root field as #.field" if root_a == ROOT else ""
            raise ValueError(f"unknown field in renames: {path}{hint}")
        fields.setdefault(cls, {})[field] = new
    return classes, fields


class _Mapping:
    """Correspondence between two bundles, and the differences found on the way."""

    def __init__(self, before, after, renames):
        self.before, self.after = before, after
        self.changes = []
        root_a, a = _describe(before)
        root_b, b = _describe(after)
        # An absent root row is a storage shortcut, not a schema difference.
        self.root_row_only = (root_a == ROOT) != (root_b == ROOT)
        classes, fields = _declared(renames, a, b, root_a, root_b)
        if root_a != root_b and (root_a not in b and root_b not in a):
            # The caller chose both roots when compiling.
            classes.setdefault(root_a, root_b)
        self.classes, removed, added, problems = _pair(a, b, classes)
        uncertain_old = {x for old, _ in problems for x in old}
        uncertain_new = {x for _, new in problems for x in new}
        for old, new in problems:
            self.unknown(old, new, "classes", "")
        if self.classes.get(root_a) != root_b and root_a not in uncertain_old:
            self.add("unknown", root_a, reason=f"document root changed from {root_a} to {root_b}")
        for name in removed:
            self.add("class_removed", name)
        for name in added:
            self.add("class_added", name)
        self.fields = {}
        for old, new in self.classes.items():
            if old != new and ROOT not in (old, new):
                self.add("class_renamed", new, previous=old)
            self._fields(old, new, a[old], b[new], fields.pop(old, {}), uncertain_old, uncertain_new)
        if fields:
            raise ValueError(f"field renames on a class without a counterpart: {sorted(fields)}")
        self.rules = {}
        self.changed_rules = set()
        self._rules()

    def add(self, kind, cls, field=None, **detail):
        item = dict(kind=kind, **{"class": cls})
        if field is not None:
            item["field"] = field
        self.changes.append(dict(item, **detail))

    def unknown(self, old, new, group, prefix, cls=None):
        names = ", ".join(prefix + x for x in old)
        if len(old) > 1:
            reason = f"{names} all map to {new[0]}; records cannot be told apart"
        else:
            reason = (
                f"{names} was removed while {', '.join(new)} was added; declare it in "
                f"renames[{group!r}] with its new name, or None if it is unrelated"
            )
        detail = dict(previous=old, candidates=new, reason=reason)
        self.add("unknown", cls, **detail)

    def _fields(self, old, new, a, b, declared, uncertain_old, uncertain_new):
        for target in declared.values():
            if target is not None and target not in b["fields"]:
                raise ValueError(f"unknown field rename target: {new}.{target}")

        def refs(x, y):
            """Tell whether two fields can hold the same records, or None if unsure."""
            p, q = a["fields"][x]["ref"], b["fields"][y]["ref"]
            if p in uncertain_old or q in uncertain_new:
                return None
            return (self.classes.get(p) if p else None) == q

        def plausible(x, y):
            both = a["fields"][x]["ref"] and b["fields"][y]["ref"]
            return not both or refs(x, y) is not False

        pairs, removed, added, problems = _pair(a["fields"], b["fields"], declared, plausible)
        for x, y in problems:
            self.unknown(x, y, "fields", old + ".", new)
        self.fields.update({(old, x): y for x, y in pairs.items()})
        uncertain = {x for xs, _ in problems for x in xs}
        ids = a["id"], b["id"]
        if PATH in ids:
            kept = ids[0] == ids[1]
        else:
            kept = pairs.get(ids[0]) == ids[1] or ids[0] in uncertain
        if not kept and ROOT not in (old, new):
            shown = ["no identifier" if x == PATH else x for x in ids]
            self.add("unknown", new, reason=f"identifier changed from {shown[0]} to {shown[1]}")
        for x in removed:
            self.add("field_removed", new, x)
        for y in added:
            kind = "required" if b["fields"][y]["required"] else "optional"
            self.add(f"{kind}_field_added", new, y)
        for x, y in pairs.items():
            p, q = a["fields"][x], b["fields"][y]
            if x != y:
                self.add("field_renamed", new, y, previous=x)
            if p["required"] != q["required"]:
                kind = "tightened" if p["required"] < q["required"] else "relaxed"
                self.add(f"requirement_{kind}", new, y, before=p["required"], after=q["required"])
            schemas = p["schema"], q["schema"]
            if None in schemas:
                schemas = None, None
            elif p["required"] != q["required"]:
                schemas = tuple(map(_without_null, schemas))
            # A flat bundle stores no inline layout for its leaf classes: they have none.
            if (
                refs(x, y) is False
                or p["limits"] != q["limits"]
                or p["layout"] != q["layout"]
                or schemas[0] != schemas[1]
            ):
                self.add("constraint_changed", new, y)
        if a["extra"] != b["extra"]:
            self.add("extra_fields_changed", new)

    # Rules

    def _path(self, cls, path):
        """Rewrite an earlier path. Return None if it no longer leads to the same place."""
        parts = []
        for field in path.split("."):
            target = self.classes.get(cls)
            name = self.fields.get((cls, field))
            if field == PATH and target:
                name = PATH
            # A flat bundle has no root row for a rule to read.
            fields = self.after["model"].get(target, {"fields": {}})["fields"]
            if name not in fields:
                return None
            ref = self.before["model"][cls]["fields"][field].get("ref")
            here = fields[name].get("ref")
            if (self.classes.get(ref) if ref else None) != here:
                return None
            parts.append(name)
            cls = ref
        return ".".join(parts)

    def _expr(self, cls, expr):
        op, a = next(iter(expr.items()))
        if op in ("all", "any", "one"):
            return {op: [self._expr(cls, x) for x in a]}
        if op == "not":
            return {op: self._expr(cls, a)}
        if op == "matches":
            return {op: [self._path(cls, a[0]), a[1]]}
        if op in ("exists", "distinct", "required_key"):
            return {op: self._path(cls, a)}
        return {
            op: [
                {k: v if k == "value" else self._path(cls, v) for k, v in operand.items()}
                for operand in a
            ]
        }

    def _translated(self, rule):
        cls = rule["target"]
        out = dict(rule, target=self.classes.get(cls))
        for name in ("when", "assert"):
            if name in rule:
                out[name] = self._expr(cls, rule[name])
        if "unique" in rule:
            out["unique"] = [self._path(cls, p) for p in rule["unique"]]
        if "field" in rule:
            out["field"] = self._path(cls, rule["field"])
        return out

    def _rules(self):
        old = {r["id"]: self._translated(r) for r in self.before["rules"]}
        new = {r["id"]: r for r in self.after["rules"]}

        def comparable(p, q):
            # A duplicate-key finding is identified by its key, so another key
            # is another rule even if the id was kept.
            return p["target"] == q["target"] and p.get("unique") == q.get("unique")

        def body(rule):
            # repr separates the literals 1, 1.0 and True, which compare equal.
            return repr([rule.get(k) for k in ("target", "when", "assert", "unique")])

        def link(x, y):
            self.rules[y] = x
            del left[x], right[y]
            p, q = old[x], new[y]
            tail = [(r.get("field"), r.get("severity", "ERROR")) for r in (p, q)]
            if body(p) != body(q) or tail[0] != tail[1]:
                self.changed_rules.add(y)
                self.add("rule_modified", q["target"], rule=y)

        left, right = dict(old), dict(new)
        # LinkML rules without an id are numbered by position. Adding one shifts
        # the rest, so those numbers say nothing about identity.
        for rid in old:
            if rid in new and not AUTO_ID.fullmatch(rid) and comparable(old[rid], new[rid]):
                link(rid, rid)
        for x in list(left):
            y = next((y for y, q in right.items() if body(q) == body(left[x])), None)
            if y is not None:
                link(x, y)
        unsure = set()
        for x, p in left.items():
            candidates = [y for y, q in right.items() if comparable(p, q)]
            if AUTO_ID.fullmatch(x) and candidates:
                unsure.update(candidates)
                self.add(
                    "unknown", p["target"], rule=x, candidates=candidates,
                    reason=f"rule {x} on {p['target']} may have become "
                    f"{', '.join(candidates)}; bind the LinkML rule to an id with "
                    "'native' in the rule files of both bundles",
                )
            else:
                self.add("rule_removed", self.before_target(x), rule=x)
        for y in right:
            self.changed_rules.add(y)
            if y not in unsure:
                self.add("rule_added", new[y]["target"], rule=y)

    def before_target(self, rid):
        return next(r["target"] for r in self.before["rules"] if r["id"] == rid)


# Findings


def _rows(patch):
    """Return records by key, including those of a document too broken to index."""
    if patch.session:
        return patch.session.rows
    return {
        key: JsonPointer(pointer).resolve(patch._doc)
        for pointer, key in patch.locations.items()
    }


def _structural(patch):
    """Return (record or None, token, finding) for each structural defect.

    The token holds what stays true when a message or a list position changes.
    """
    report = patch.report()
    if report["stage"] == "complete":
        return []
    rows = _rows(patch)
    out = []
    for e in report["results"]:
        cls, _, rid = e["focus"].partition("/")
        key = (cls, rid)
        code, path = e["code"], e["path"]
        if key not in rows:
            # A whole collection, or a row without a usable identifier.
            out.append((None, (code, e["focus"], path, None), e))
            continue
        row, fields = rows[key], patch.bundle["model"][cls]["fields"]
        if code == "UNKNOWN_FIELD" and not path:
            for name in sorted(set(map(str, row)) - set(fields)):
                message = f"Additional property {name!r} is not allowed"
                out.append((key, (code, name, "", None), dict(e, message=message)))
            continue
        detail = None
        if code == "REQUIRED" and not path:
            found = re.fullmatch(r"'(.*)' is a required property", e["message"])
            path = found[1] if found else path
        elif code == "REFERENCE":
            path, _, index = path.partition("[")
            detail = row[path][int(index[:-1])] if index else row[path]
        field, _, rest = path.partition("/")
        out.append((key, (code, field, rest, detail), e))
    return out


def _compare_structure(before, after, mapping, same, edited):
    later = {v: k for k, v in same.items()}
    old = []
    for key, token, e in _structural(before):
        if key is None:
            code, focus, path, _ = token
            cls, bracket, index = focus.partition("[")
            root = before.bundle.get("document", {}).get("root", ROOT)
            if bracket:
                cls = mapping.classes.get(cls, cls)
            else:
                cls = mapping.fields.get((root, cls), cls)
            token = (code, cls + bracket + index, path, None)
            old.append(((None, token), False, None, e))
            continue
        target = later.get(key)
        gone = token[1] in before.bundle["model"][key[0]]["fields"] and (
            (key[0], token[1]) not in mapping.fields
        )
        name = mapping.fields.get((key[0], token[1]), token[1])
        old.append(((target, (token[0], name, *token[2:])), target is None or gone, key, e))
    pool = Counter(x[0] for x in old)
    out = dict(introduced=[], persisting=[], resolved=[], retired=[])
    kept = Counter()
    for key, token, e in _structural(after):
        origin = "edited" if key in edited else "schema"
        if origin == "schema" and token[0] == "REFERENCE":
            # The unedited record lost its target, unless the range itself changed.
            if _same_reference(before, after, mapping, same[key], key, token[1]):
                origin = "dependency"
        status = "introduced"
        if kept[key, token] < pool[key, token]:
            kept[key, token] += 1
            status = "persisting"
        out[status].append(dict(e, origin=origin))
    for token, gone, key, e in old:
        if kept[token]:
            kept[token] -= 1
            continue
        out["retired" if gone else "resolved"].append(e)
    return out


def _same_reference(before, after, mapping, previous, key, field):
    """Tell whether a field pointed to the corresponding class before the change."""
    source = next(
        (x for (c, x), y in mapping.fields.items() if c == previous[0] and y == field), None
    )
    if source is None:
        return False  # the field is new
    ref = before.bundle["model"][previous[0]]["fields"][source].get("ref")
    return ref and mapping.classes.get(ref) == after.bundle["model"][key[0]]["fields"][field]["ref"]


def _compare_rules(a, b, mapping, same, edited):
    introduced, persisting, matched = _classify(a, b, same, mapping.rules)
    survivors = set(same.values())
    linked = set(mapping.rules.values())

    def origin(rid, key):
        if key in edited:
            return "edited"
        return "schema" if rid in mapping.changed_rules else "dependency"

    def export(session, tokens, label=None):
        rules = {rid: i for i, rid in enumerate(session.rules)}
        ordered = sorted(tokens, key=lambda t: (rules[t[0]], session.order[t[1]]))
        return [
            dict(session._finding(*t), **({"origin": label(*t)} if label else {}))
            for t in ordered
        ]

    # A violation is resolved only if its rule still checks its record.
    gone = a.failed - matched
    resolved = {t for t in gone if t[1] in survivors and t[0] in linked}
    return dict(
        introduced=export(b, introduced, origin),
        persisting=export(b, persisting, origin),
        resolved=export(a, resolved),
        retired=export(a, gone - resolved),
    )


def schema_impact(
    before_bundle, after_bundle, document, *,
    migrated=None, renames=None, catalog=None, migrated_catalog=None,
):
    """Report what a schema change does to a document.

    document is evaluated with before_bundle, and migrated (by default the same
    document) with after_bundle. Nothing is modified. Declare new names with
    renames={"classes": {"Old": "New"}, "fields": {"Old.field": "new_field"}};
    None instead of a name states that the old one was removed.

    An "unknown" assessment lists its reasons. Structural findings are still
    compared under "structure" when both schemas correspond.
    """
    mapping = _Mapping(before_bundle, after_bundle, renames)
    before = PatchSession(before_bundle, document, catalog=catalog, mode="incremental")
    old_rows = _rows(before)
    sizes = Counter(c for c, _ in old_rows)
    for change in mapping.changes:
        if change["kind"] == "class_removed":
            change["records"] = sizes[change["class"]]
    reasons = [c["reason"] for c in mapping.changes if c["kind"] == "unknown"]
    result = dict(
        assessment="unknown",
        reasons=reasons,
        schema_changes=mapping.changes,
        before_stage=before.report()["stage"],
        after_stage="unreadable",
        conforms=False,
        report=None,
    )
    try:
        after = PatchSession(
            after_bundle,
            document if migrated is None else migrated,
            catalog=catalog if migrated_catalog is None else migrated_catalog,
            mode="incremental",
        )
    except ValueError as error:
        reasons.append(f"the new schema cannot read the document: {error}")
        return result
    report = after.report()
    result.update(after_stage=report["stage"], conforms=report["conforms"], report=report)
    if reasons:
        return result

    a, b = before.session, after.session
    new_rows = _rows(after)
    if a and b:
        names = {k: v for k, v in mapping.fields.items() if k[1] != v}
        old, new = _signatures(a, names), _signatures(b)
        same = _match(a, b, old, new, mapping.classes)
        modified = {k for k, previous in same.items() if new[k] != old[previous]}
    else:
        # Only flat documents fail to index, and their records all have identifiers.
        earlier = {(mapping.classes.get(c), x): (c, x) for c, x in old_rows}
        same = {k: earlier[k] for k in new_rows if k in earlier}
        modified = {
            k
            for k, (cls, x) in same.items()
            if {mapping.fields.get((cls, f), f): v for f, v in old_rows[cls, x].items()}
            != new_rows[k]
        }
    added = new_rows.keys() - same.keys()
    removed = old_rows.keys() - set(same.values())
    if mapping.root_row_only:
        added = added - {after.locations.get("")}
        removed = removed - {before.locations.get("")}
    edited = added | modified
    result["changes"] = dict(
        added=sorted(added), modified=sorted(modified), removed=sorted(removed)
    )
    result["structure"] = _compare_structure(before, after, mapping, same, edited)
    for name in ("before", "after"):
        if result[f"{name}_stage"] != "complete":
            reasons.append(f"structural findings prevented rule evaluation {name} the change")
    if reasons:
        return result
    result.update(_compare_rules(a, b, mapping, same, edited), assessment="compared")
    return result
