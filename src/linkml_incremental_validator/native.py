"""Compile class-local LinkML conditions and unique keys into expressions."""

from pathlib import Path
import json
from linkml_runtime.utils.schemaview import SchemaView
from linkml_runtime.dumpers import json_dumper
from .compiler import compile_rules, load, keys, require


LOGICAL = {"all_of": "all", "any_of": "any", "none_of": "none", "exactly_one_of": "one"}


def condition(block, fields, slot=None, depth=0):
    require(depth < 10, "condition depth exceeded")
    parts = []
    keys(
        block,
        " ".join(LOGICAL)
        + (
            " slot_conditions"
            if slot is None
            else " name required equals_string equals_number minimum_value maximum_value pattern equals_string_in minimum_cardinality maximum_cardinality exact_cardinality value_presence"
        ),
    )
    for name, op in LOGICAL.items():
        if name in block:
            nested = [condition(b, fields, slot, depth + 1) for b in block[name]]
            require(nested, "empty boolean expression")
            parts.append({"not": {"any": nested}} if op == "none" else {op: nested})
    if slot is None:
        for field, spec in block.get("slot_conditions", {}).items():
            require(field in fields, "unknown field " + field)
            parts.append(condition(spec, fields, field, depth + 1))
    else:
        if "value_presence" in block:
            v = block["value_presence"]
            require(v in ("PRESENT", "ABSENT"), "unsupported presence")
            # LinkML 1.12.2 uses key presence and gives this condition precedence.
            key = {"required_key": slot}
            parts.append(key if v == "PRESENT" else {"not": key})
        elif "required" in block:
            require(block["required"] is True, "required:false unsupported")
            parts.append({"required_key": slot})
        if "pattern" in block:
            parts.append({"matches": [slot, block["pattern"]]})
        if "equals_string_in" in block:
            require(
                all(isinstance(x, str) for x in block["equals_string_in"]),
                "expected strings",
            )
            parts.append(
                {
                    "any": [
                        {"eq": [{"path": slot}, {"value": v}]}
                        for v in block["equals_string_in"]
                    ]
                }
            )
        for name, op in [
            ("equals_string", "eq"),
            ("equals_number", "eq"),
            ("minimum_value", "ge"),
            ("maximum_value", "le"),
            ("minimum_cardinality", "ge"),
            ("maximum_cardinality", "le"),
            ("exact_cardinality", "eq"),
        ]:
            if name not in block:
                continue
            value = block[name]
            count = name.endswith("_cardinality")
            require(
                isinstance(value, str)
                if name == "equals_string"
                else type(value) in (int, float),
                "literal type mismatch",
            )
            if count:
                require(type(value) == int and value >= 0, "invalid cardinality")
            parts.append({op: [{"count" if count else "path": slot}, {"value": value}]})
    require(parts, "empty condition")
    return parts[0] if len(parts) == 1 else {"all": parts}


def native_rules(view, model, bindings):
    out = {}
    for cls in model:
        fields = bindings[cls]
        for base in reversed(view.class_ancestors(cls, reflexive=True)):
            raw = json.loads(json_dumper.dumps(view.get_class(base)))
            for name, u in raw.get("unique_keys", {}).items():
                keys(u, "unique_key_name unique_key_slots consider_nulls_inequal")
                slots = u["unique_key_slots"]
                require(
                    slots and all(p in fields for p in slots),
                    "unknown unique slot",
                )
                item = dict(
                    target=cls, unique=slots, message=f"{cls}.{name} duplicate key"
                )
                if u.get("consider_nulls_inequal"):
                    item["when"] = {"all": [{"exists": p} for p in slots]}
                key = f"{cls}.unique_keys.{name}"
                require(key not in out, "ambiguous key " + key)
                out[key] = item
            for i, r in enumerate(raw.get("rules", [])):
                keys(
                    r,
                    "preconditions postconditions description elseconditions deactivated bidirectional open_world title",
                )
                if r.get("deactivated"):
                    continue
                require(not r.get("open_world"), "unsupported open_world")
                require("postconditions" in r, "postcondition required")
                require(
                    "preconditions" in r
                    or not (r.get("bidirectional") or "elseconditions" in r),
                    "missing precondition",
                )
                item = {
                    "target": cls,
                    "message": r.get("description") or f"{cls} rule {i + 1}",
                    "assert": condition(r["postconditions"], fields),
                }
                if "preconditions" in r:
                    item["when"] = condition(r["preconditions"], fields)
                if "elseconditions" in r or r.get("bidirectional"):
                    pre = item.pop("when")
                    post = item["assert"]
                    clauses = [{"any": [{"not": pre}, post]}]
                    if "elseconditions" in r:
                        clauses.append(
                            {
                                "any": [
                                    pre,
                                    condition(r["elseconditions"], fields),
                                ]
                            }
                        )
                    if r.get("bidirectional"):
                        clauses.append({"any": [{"not": post}, pre]})
                    item["assert"] = {"all": clauses}
                out[f"{cls}.rules.{base}.{i}"] = item
    return out


def prepare(view, root, rules=None):
    require(view.get_class(root) is not None, "unknown snapshot class")
    from .document import layout

    model, mapping, tree, bindings = layout(view, root)
    native = native_rules(view, model, bindings)
    doc = load(rules) if isinstance(rules, (str, Path)) else rules
    if doc is None:
        doc = {"rules": []}
    keys(doc, "version rules")
    items = []
    for r in doc["rules"]:
        if "native" not in r:
            items.append(r)
            continue
        keys(r, "native id message severity field")
        require(r["native"] in native, "unknown or repeated native binding")
        items.append(
            dict(
                native.pop(r["native"]), **{k: v for k, v in r.items() if k != "native"}
            )
        )
    for i, name in enumerate(sorted(native), 1):
        items.append(dict(native[name], id=f"NATIVE-{i:04d}"))
    bundle = compile_rules(
        model,
        dict(
            version=doc.get("version") or view.schema.version or "unversioned",
            rules=items,
        ),
        bindings,
    )
    bundle["collections"] = mapping
    if tree:
        bundle["document"] = tree
    return bundle, mapping


def compile_schema(schema, root="Snapshot", rules=None):
    """Return a portable bundle. Standalone Session rows are keyed by class name."""
    view = schema if isinstance(schema, SchemaView) else SchemaView(str(schema))
    return prepare(view, root, rules)[0]
