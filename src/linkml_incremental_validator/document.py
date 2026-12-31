"""Convert a bounded LinkML inline tree to class collections."""

from linkml_runtime.utils.formatutils import underscore

from .compiler import project

PATH = "__liv_path"


def layout(view, root):
    from collections import deque

    q = deque([root])
    edges = {}
    fields = {}
    bindings = {}
    any_ranges = set()
    while q:
        c = q.popleft()
        if c in fields:
            continue
        fields[c] = view.class_induced_slots(c)
        edges[c] = {}
        # Match the JSON Schema generator, including induced aliases. A rule
        # path must never identify two slots in the same class.
        names = {str(s.name): underscore(str(s.alias or s.name)) for s in fields[c]}
        bindings[c] = names
        seen = set()
        for s in fields[c]:
            field = names[s.name]
            if field in seen or (field != s.name and field in names):
                raise ValueError(f"Ambiguous serialized field {c}.{field}")
            if PATH in (field, s.name) or "." in field or "." in s.name or not field:
                raise ValueError(f"Invalid serialized field {c}.{field}")
            seen.add(field)
            dest = str(s.range)
            target = view.get_class(dest)
            # The pinned generator treats this exact class URI as a value, not
            # a child record. Its property schema must survive normalization.
            if target and target.class_uri == "linkml:Any":
                if (
                    s.identifier or s.key
                    or s.range_expression is not None
                    or s.has_member is not None or s.all_members is not None
                    or target.is_a or target.mixins or view.class_induced_slots(dest)
                    or target.rules or target.unique_keys
                    or any(getattr(target, op) for op in (
                        "all_of", "any_of", "exactly_one_of", "none_of"
                    ))
                ):
                    raise ValueError(
                        f"Unsupported linkml:Any range on {c}.{s.name}: "
                        "use an empty marker class without key or reference constraints"
                    )
                any_ranges.add(dest)
                continue
            if target:
                q.append(dest)
                anon = not any(t.identifier for t in view.class_induced_slots(dest))
                # LinkML uses local keys for dictionary layout, not for global identity.
                if anon and s.multivalued and not s.inlined_as_list and view.get_key_slot(dest):
                    raise ValueError(
                        f"Unsupported key-only inline map {c}.{s.name}: "
                        "use inlined_as_list: true with array data, "
                        "or validate the map with LinkML's built-in validator"
                    )
                if s.inlined or s.inlined_as_list or anon:
                    edges[c][field] = (
                        "one"
                        if not s.multivalued
                        else ("list" if s.inlined_as_list or anon else "map")
                    )
    model = project(view, bindings, any_ranges)
    mapping = {bindings[root][s.name]: str(s.range) for s in fields[root]}
    flat = (
        len(mapping) > 0
        and all(edges[root].get(p) == "list" for p in mapping)
        # The flat fast path drops the root row and cannot store dynamic keys.
        and model[root]["shape"]["additionalProperties"] is False
        and root not in mapping.values()
        and len(set(mapping.values())) == len(mapping)
        and not view.get_class(root).rules
        and not view.get_class(root).unique_keys
        and all(
            not s.required
            and not s.minimum_cardinality
            and s.maximum_cardinality is None
            for s in fields[root]
        )
        and all(not edges[c] and v["id"] != PATH for c, v in model.items() if c != root)
    )
    if flat:
        del model[root]
        return model, mapping, None, bindings
    return model, mapping, dict(root=str(root), edges=edges), bindings


def escape(s):
    return str(s).replace("~", "~0").replace("/", "~1")


def flatten(bundle, data, catalog=None, *, locations=None):
    layout = bundle["document"]
    model = bundle["model"]
    rows = {c: [] for c in model}

    def visit(cls, obj, path, depth=0):
        if depth > 64:
            raise ValueError("inline depth exceeded")
        if not isinstance(obj, dict):
            raise ValueError(f"{path}: expected {cls} object")
        spec = model[cls]
        key = spec["id"]
        row = dict(obj)
        if key == PATH:
            if PATH in obj:
                raise ValueError(f"{path}: reserved internal field")
            row[key] = path
        if not isinstance(row.get(key), str) or not row[key]:
            raise ValueError(f"{path}: missing or invalid {key}")
        rows[cls].append(row)
        if locations is not None and path.startswith("#"):
            locations[path[1:]] = (cls, row[key])
        for p, kind in layout["edges"][cls].items():
            if p not in row:
                continue
            dest = spec["fields"][p]["ref"]
            val = row[p]
            pointer = path + "/" + escape(p)
            if kind == "one":
                row[p] = visit(dest, val, pointer, depth + 1)
            elif kind == "list":
                if not isinstance(val, list):
                    raise ValueError(pointer + ": expected array")
                row[p] = [
                    visit(dest, item, pointer + "/" + str(i), depth + 1)
                    for i, item in enumerate(val)
                ]
            else:
                if not isinstance(val, dict):
                    raise ValueError(pointer + ": expected map")
                ids = []
                idfield = model[dest]["id"]
                for k, v in val.items():
                    if not isinstance(v, dict) or v.get(idfield, k) != k:
                        raise ValueError(pointer + ": key mismatch")
                    ids.append(
                        visit(
                            dest,
                            {**v, idfield: k},
                            pointer + "/" + escape(k),
                            depth + 1,
                        )
                    )
                row[p] = ids
        return row[key]

    visit(layout["root"], data, "#")
    for c, items in (catalog or {}).items():
        if c not in model or not isinstance(items, list) or model[c]["id"] == PATH:
            raise ValueError("invalid catalog class")
        for i, obj in enumerate(items):
            visit(c, obj, "@/" + escape(c) + "/" + str(i))
    return rows
