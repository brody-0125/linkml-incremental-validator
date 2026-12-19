"""Shared evaluation on normalized LinkML records."""

import json
import operator
from pathlib import Path

import regex as re
from .metrics import record_rule_body, record_rule_visit

TYPES = [
    "string",
    "integer",
    "boolean",
    "float",
    "double",
    "decimal",
    "time",
    "date",
    "datetime",
    "date_or_datetime",
    "uriorcurie",
    "curie",
    "uri",
    "ncname",
    "objectidentifier",
    "nodeidentifier",
    "jsonpointer",
    "jsonpath",
    "sparqlpath",
]
NUM = set(["integer", "float", "double", "decimal"])


def pairs(items):
    d = {}
    for k, v in items:
        if k in d:
            raise ValueError("duplicate key " + k)
        d[k] = v
    return d


def read(path):
    return json.loads(
        Path(path).read_text(),
        object_pairs_hook=pairs,
        parse_constant=lambda s: (_ for _ in ()).throw(ValueError(s)),
    )


OPS = {k: getattr(operator, k) for k in ("eq", "ne", "lt", "le", "gt", "ge")}


def resolve(model, index, cls, row, path, *, present=False):
    # Structural and reference checks finish before rule evaluation.
    # A terminal path reads the stored ID itself, not the referenced object.
    if "." not in path:
        if present:
            return path in row
        if row.get(path) is None:
            return []
        val = row[path]
        if not isinstance(val, list):
            return [val]
        if len(val) > 100000:
            raise ValueError("path expansion exceeds 100000 values: " + path)
        return val
    rows = [row]
    parts = path.split(".")
    for i, part in enumerate(parts):
        if present and i == len(parts) - 1:
            # Do not dereference or inspect the value of the terminal key.
            return any(part in item for item in rows)
        spec = model[cls]["fields"][part]
        values = []
        for r in rows:
            if r.get(part) is not None:
                values.extend(r[part] if spec["many"] else [r[part]])
                if len(values) > 100000:
                    raise ValueError("path expansion exceeds 100000 values: " + path)
        if spec.get("ref"):
            cls = spec["ref"]
            rows = [index[cls, x] for x in values]
    return values


def evaluate(expr, get):
    op, a = next(iter(expr.items()))
    if op == "all":
        return all(evaluate(e, get) for e in a)
    if op == "any":
        return any(evaluate(e, get) for e in a)
    if op == "one":
        return sum(evaluate(e, get) for e in a) == 1
    if op == "matches":
        vals = get(a[0])
        return len(vals) == 1 and re.search(a[1], vals[0], timeout=0.05) is not None
    if op == "not":
        return not evaluate(a, get)
    if op == "required_key":
        return get(a, present=True)
    if op == "exists":
        return bool(get(a))
    if op == "distinct":
        v = get(a)
        return len(v) == len(set(v))

    def operand(o):
        if "value" in o:
            return [o["value"]]
        if "count" in o:
            return [len(get(o["count"]))]
        return get(o["path"])

    left, right = map(operand, a)
    if op == "member_of":
        return len(left) == 1 and left[0] in right
    return len(left) == len(right) == 1 and OPS[op](left[0], right[0])


from jsonschema import Draft201909Validator


def validators(bundle):
    return {
        c: Draft201909Validator(
            spec["shape"], format_checker=Draft201909Validator.FORMAT_CHECKER
        )
        for c, spec in bundle["model"].items()
    }


def inspect_fields(fields, row, node, issue, refs, validator):
    codes = {
        "type": "TYPE",
        "required": "REQUIRED",
        "enum": "ENUM",
        "minimum": "MIN",
        "maximum": "MAX",
        "pattern": "PATTERN",
        "minItems": "CARDINALITY",
        "maxItems": "CARDINALITY",
        "additionalProperties": "UNKNOWN_FIELD",
    }
    if validator:
        for error in validator.iter_errors(row):
            issue(
                "ENUM"
                if any(x.validator == "enum" for x in error.context)
                else codes.get(error.validator, "SCHEMA"),
                node,
                "/".join(map(str, error.path)),
                error.message,
            )
    for p, spec in fields.items():
        if "ref" not in spec or row.get(p) is None:
            continue
        many = spec["many"]
        if isinstance(row[p], list) != many:
            continue
        for i, x in enumerate(row[p] if many else [row[p]]):
            if type(x) == str:
                refs.append((node, f"{p}[{i}]" if many else p, spec["ref"], x))


def validate(bundle, data, *, _official_checked=False, _checks=None, _unknown_collections=()):
    if bundle["format"] != 1:
        raise ValueError("unknown format")
    m = bundle["model"]
    checks = {} if _official_checked else (_checks or validators(bundle))
    index = {}
    errors = []
    refs = []
    seen = {}
    evaluated = {rule["id"]: 0 for rule in bundle["rules"]}

    def issue(code, node, path="", message="", severity="ERROR"):
        errors.append(
            dict(code=code, focus=node, path=path, message=message, severity=severity)
        )

    def report(stage):
        return dict(
            version=bundle["version"],
            stage=stage,
            evaluated=evaluated,
            conforms=not any(e["severity"] == "ERROR" for e in errors),
            results=errors,
        )

    if not isinstance(data, dict) or (not data and not _unknown_collections):
        issue("DOCUMENT", "$")
        return report("structure")
    for collection in _unknown_collections:
        issue("COLLECTION", collection)
    for cls, rows in data.items():
        if cls not in m or not isinstance(rows, list):
            issue("COLLECTION", cls)
            continue
        fields = m[cls]["fields"]
        key = m[cls]["id"]
        for i, row in enumerate(rows):
            node = f"{cls}[{i}]"
            if not isinstance(row, dict):
                issue("OBJECT", node)
                continue
            if type(row.get(key)) == str and row[key]:
                node = f"{cls}/{row[key]}"
                if (cls, row[key]) in index:
                    issue("DUPLICATE_ID", node, key)
                index[cls, row[key]] = row
            elif _official_checked:
                issue("INVALID_ID", node, key)
            elif row.get(key) == "":
                issue("EMPTY_ID", node, key)
            inspect_fields(fields, row, node, issue, refs, checks.get(cls))
    for node, p, t, x in refs:
        if (t, x) not in index:
            issue("REFERENCE", node, p, t)
    if errors:
        return report("structure")
    for rule in bundle["rules"]:
        cls = rule["target"]
        for row in data.get(cls, []):

            def get(path, present=False):
                return resolve(m, index, cls, row, path, present=present)

            record_rule_visit("when" in rule)
            if "when" in rule and not evaluate(rule["when"], get):
                continue
            record_rule_body()
            evaluated[rule["id"]] += 1
            if "unique" in rule:
                key = tuple(tuple(get(p)) for p in rule["unique"])
                ok = (rule["id"], key) not in seen
                seen[rule["id"], key] = True
            else:
                ok = evaluate(rule["assert"], get)
            if not ok:
                issue(
                    rule["id"],
                    cls + "/" + row[m[cls]["id"]],
                    rule.get("field", ""),
                    rule["message"],
                    rule.get("severity", "ERROR"),
                )
    return report("complete")
