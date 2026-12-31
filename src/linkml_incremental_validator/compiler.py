from copy import deepcopy
from pathlib import Path

import yaml

from .engine import NUM, OPS, TYPES, pairs, re
from linkml.validator.validation_context import ValidationContext
from linkml_runtime.utils.formatutils import camelcase


class Strict(yaml.SafeLoader):
    pass


def mapping(loader, node):
    return pairs(loader.construct_pairs(node, deep=True))


Strict.add_constructor("tag:yaml.org,2002:map", mapping)


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def keys(d, allowed):
    require(isinstance(d, dict), "mapping required")
    require(
        not set(d) - set(allowed.split()),
        f"unsupported keys {set(d) - set(allowed.split())}",
    )


def load(path):
    return yaml.load(Path(path).read_text(), Loader=Strict)


def project(view, bindings, any_ranges):
    raw = {"classes": bindings, "types": view.all_types(), "enums": view.all_enums()}
    out = {}
    for cls in raw["classes"]:
        # A class expression cannot be evaluated on the normalized ID-edge model.
        # Check ancestors before layout can discard a flat document root.
        for base in view.class_ancestors(cls, reflexive=True):
            definition = view.get_class(base)
            for name in ("all_of", "any_of", "exactly_one_of", "none_of"):
                require(
                    not getattr(definition, name),
                    f"Unsupported class-level LinkML expression {base}.{name} (compiling {cls})",
                )
        extra = view.get_class(cls).extra_slots
        if extra and extra.range_expression:
            expression = extra.range_expression
            require(
                expression.range not in view.all_classes()
                and expression.equals_expression is None,
                f"Unsupported extra_slots on {cls}: dynamic keys need a scalar value schema",
            )
        specs = {}
        optional_equalities = set()
        scalar_reference_booleans = {}
        ids = []
        for slot in view.class_induced_slots(cls):
            p = bindings[cls][slot.name]
            require(
                slot.equals_expression is None,
                f"Unsupported equals_expression on slot {cls}.{p}",
            )
            t = str(slot.range or "string")
            many = bool(slot.multivalued)

            seen = set()
            while t not in TYPES and t in raw["types"]:
                require(t not in seen, "type cycle " + t)
                seen.add(t)
                base = view.get_type(t)

                t = str(base.typeof)
            lo = max(
                int(bool(slot.required or slot.identifier)),
                slot.minimum_cardinality or 0,
            )
            hi = slot.maximum_cardinality
            require(
                slot.minimum_cardinality is None or slot.minimum_cardinality >= 0,
                "negative cardinality",
            )
            if not many:
                require(hi in (None, 1, 0), "scalar max")
                hi = 1 if hi is None else hi
            require(hi is None or hi >= lo, "impossible cardinality " + p)
            s = dict(many=many, min=lo, max=hi, checks=[])
            if t in any_ranges:
                # Opaque JSON uses the original generated property and $defs.
                # It has no record identity, reference edge or scalar rule type.
                specs[p] = dict(s, type="json")
                continue
            if t in raw["classes"]:
                # Projecting the value to an ID would drop its range predicate.
                require(
                    slot.range_expression is None,
                    f"Unsupported range_expression on class-reference slot {cls}.{p}",
                )
                # Membership predicates on reference collections would be lost
                # when the generated property is replaced with an ID array.
                if many:
                    for operator in ("has_member", "all_members"):
                        require(
                            getattr(slot, operator) is None,
                            f"Unsupported {operator} on class-reference slot {cls}.{p}",
                        )
                boolean_keywords = {
                    keyword
                    for operator, keyword in (
                        ("any_of", "anyOf"),
                        ("all_of", "allOf"),
                        ("exactly_one_of", "oneOf"),
                        ("none_of", "not"),
                    )
                    if getattr(slot, operator)
                }
                if boolean_keywords:
                    require(
                        not many
                        and not view.is_inlined(slot)
                        and any(field.identifier for field in view.class_induced_slots(t)),
                        f"Unsupported boolean expression on class-reference slot {cls}.{p}: "
                        "expected a single non-inlined ID",
                    )
                    scalar_reference_booleans[p] = boolean_keywords
                s["ref"] = t
                t = "string"
            elif t in raw.get("enums", {}):
                enum = raw["enums"][t]
                # Preserve the existing conservative literal checks for composed
                # enums. An unenumerated, non-composed enum has no local whitelist.
                if enum.permissible_values or any(
                    getattr(enum, key) for key in ("inherits", "include", "minus", "is_a", "mixins", "apply_to")
                ):
                    s["values"] = list(enum.permissible_values)
                t = "string"
            require(t in TYPES, "unknown range " + t)
            s["type"] = t
            if slot.identifier:
                require(
                    t == "string" and not many and "ref" not in s,
                    "expected string identifier",
                )
                ids.append(p)
            if (
                not lo
                and not many
                and slot.value_presence is None
                and not slot.designates_type
                and (
                    slot.equals_string is not None
                    or slot.equals_number is not None
                    or slot.equals_string_in
                )
            ):
                optional_equalities.add(p)
            specs[p] = s
        if not ids:
            require("__liv_path" not in specs, "reserved field __liv_path")
            ids.append("__liv_path")
            specs[ids[0]] = dict(type="string", min=1, max=1, many=False, checks=[])
        require(len(ids) == 1, cls + " requires one identifier")
        # Use LinkML-generated field schemas. Class predicates are compiled once in native.py.
        source = (
            ValidationContext(view.schema, cls)
            .json_schema_validator(closed=True, include_range_class_descendants=True)
            .schema
        )
        props = dict(source.get("properties", {}))
        for name, field in bindings[cls].items():
            if field != name:
                require(field in props, f"Missing generated property {cls}.{field}")
        if ids[0] == "__liv_path":
            props[ids[0]] = {"type": "string"}
        for field, meta in specs.items():
            if field in scalar_reference_booleans:
                # This value was already an ID in the generated schema.
                prop = props.get(field, {})
                require(
                    prop.get("type") == "string"
                    and scalar_reference_booleans[field] <= prop.keys(),
                    f"Unsupported boolean expression on class-reference slot {cls}.{field}: "
                    "expected a generated string ID schema",
                )
            elif "ref" in meta:
                # Inline objects have become ID edges by this point.
                ref = {"type": "string"}
                if meta["many"]:
                    ref = {
                        "type": "array",
                        "items": ref,
                        **{
                            k: v
                            for k, v in props.get(field, {}).items()
                            if k in ("minItems", "maxItems")
                        },
                    }
                if not meta["min"]:
                    ref["type"] = [ref["type"], "null"]
                props[field] = ref
            elif field in optional_equalities:
                prop = props.get(field, {})
                field_type = prop.get("type")
                if isinstance(field_type, list) and "null" in field_type:
                    # LinkML 1.12.2 makes the type nullable but not its equality keywords.
                    equalities = {k: prop[k] for k in ("const", "enum") if k in prop}
                    if equalities:
                        normalized = {k: v for k, v in prop.items() if k not in equalities}
                        normalized["allOf"] = [
                            *prop.get("allOf", []),
                            {"if": {"not": {"type": "null"}}, "then": equalities},
                        ]
                        props[field] = normalized
        # LinkML 1.12.2 rebuilds a cached root with additionalProperties=False.
        # The class definition retains the explicit policy on both cache paths.
        additional = False
        if extra:
            definition = source.get("$defs", {}).get(camelcase(cls), {})
            require("additionalProperties" in definition, f"Missing extra_slots schema for {cls}")
            additional = definition["additionalProperties"]
        shape = {
            "type": "object",
            "properties": props,
            "additionalProperties": additional,
            "$defs": source.get("$defs", {}),
            "required": source.get("required", []),
        }
        out[cls] = dict(id=ids[0], fields=specs, shape=shape)
    return out


def lint(m, r, bindings):
    keys(r, "id target field message severity when assert unique")
    require(r["target"] in m, "unknown target")
    require(isinstance(r["message"], str) and r["message"].strip(), "message required")
    require(r.get("severity", "ERROR") in ("ERROR", "WARNING"), "bad severity")
    require(("assert" in r) ^ ("unique" in r), "choose assert or unique")

    def path(container, key, *, typed=True):
        # Bind only path operands. In particular, leave string literals alone.
        p = container[key]
        require(type(p) == str and 0 < len(p.split(".")) <= 8, "invalid path")
        cls = r["target"]
        many = False
        parts = []
        for k in p.split("."):
            k = bindings.get(cls, {}).get(k, k)
            parts.append(k)
            require(cls and k in m[cls]["fields"], "unknown path " + p)
            s = m[cls]["fields"][k]
            cls = s.get("ref")
            many |= s["many"]
        require(not typed or s["type"] != "json", "unsupported rule path to linkml:Any: " + p)
        container[key] = ".".join(parts)
        return s, many

    if "field" in r:
        path(r, "field", typed=False)

    def term(o):
        require(isinstance(o, dict) and len(o) == 1, "one operand required")
        k, v = next(iter(o.items()))
        if k == "count":
            path(o, k, typed=False)
            return {"type": "integer"}, False
        if k == "path":
            return path(o, k)
        require(k == "value" and type(v) in (int, float, str, bool), "bad literal")
        return None, False

    def expr(e, d=0):
        require(
            d < 16 and isinstance(e, dict) and len(e) == 1,
            "invalid expression or nesting",
        )
        op, a = next(iter(e.items()))
        if op in ("all", "any", "one"):
            require(type(a) == list and a, "empty group")
            for sub in a:
                expr(sub, d + 1)
        elif op == "matches":
            if isinstance(a, tuple):
                e[op] = a = list(a)
            spec, many = path(a, 0)
            require(not many and spec["type"] == "string", "pattern needs scalar text")
            re.compile(a[1])
        elif op == "not":
            expr(a, d + 1)
        elif op in ("exists", "distinct", "required_key"):
            _, many = path(e, op, typed=op == "distinct")
            require(op != "distinct" or many, "distinct needs list")
        else:
            require(
                op in set(OPS) | {"member_of"} and isinstance(a, list) and len(a) == 2,
                "unknown operator or arity " + str(op),
            )
            (l, lm), (b, bm) = map(term, a)
            require(
                l and not lm and bm == (op == "member_of"),
                "scalar left and correct right cardinality required",
            )
            t = l["type"]
            if b:
                require(
                    l.get("ref") == b.get("ref")
                    and (t == b["type"] or {t, b["type"]} <= NUM),
                    "type mismatch",
                )
            else:
                v = a[1]["value"]
                valid = (
                    type(v) == bool
                    if t == "boolean"
                    else type(v) == int
                    if t == "integer"
                    else type(v) in (float, int)
                    if t in NUM
                    else isinstance(v, str)
                )
                require(
                    valid and ("values" not in l or v in l["values"]), "invalid literal"
                )
            if op in ("le", "lt", "ge", "gt"):
                require(t in NUM, "numeric comparison only")

    if "when" in r:
        expr(r["when"])
    if "assert" in r:
        expr(r["assert"])
    else:
        require(isinstance(r["unique"], list) and r["unique"], "unique needs paths")
        for i in range(len(r["unique"])):
            require(not path(r["unique"], i)[1], "unique requires scalar")


def compile_rules(m, doc, bindings):
    keys(doc, "version rules")
    require(
        type(doc["version"]) == str and doc["version"] and type(doc["rules"]) == list,
        "version and rules required",
    )
    # A shared expression can bind to different aliases in different targets.
    doc = {**doc, "rules": [deepcopy(r) for r in doc["rules"]]}
    seen = set()
    for r in doc["rules"]:
        i = r["id"]
        require(
            type(i) == str
            and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]{0,127}", i)
            and i not in seen,
            "invalid or duplicate id",
        )
        seen.add(i)
        try:
            lint(m, r, bindings)
        except Exception as error:
            raise ValueError(f"{i}: {error}") from error
    return dict(format=1, model=m, **doc)
