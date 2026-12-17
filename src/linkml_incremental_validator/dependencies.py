"""Static read sets for the closed expression grammar."""

from collections import defaultdict


def paths(expr):
    op, a = next(iter(expr.items()))
    if op in ("all", "any", "one"):
        for item in a:
            yield from paths(item)
    elif op == "matches":
        yield a[0]
    elif op == "not":
        yield from paths(a)
    elif op in ("exists", "distinct", "required_key"):
        yield a
    elif op in ("eq", "ne", "lt", "gt", "ge", "le", "member_of"):
        for operand in a:
            for kind, value in operand.items():
                if kind in ("path", "count"):
                    yield value
                elif kind != "value":
                    raise ValueError(kind)
    else:
        raise ValueError("unsupported operator " + op)


def compile_index(bundle):
    if any("[" in f for spec in bundle["model"].values() for f in spec["fields"]):
        raise ValueError("field names cannot contain [ in indexed mode")
    result = defaultdict(set)
    for rule in bundle["rules"]:
        reads = set(rule.get("unique", []))
        for name in ("when", "assert"):
            if name in rule:
                reads.update(paths(rule[name]))
        for path in sorted(reads):
            cls = rule["target"]
            route = ()
            for field in path.split("."):
                result[cls, field].add((rule["id"], route))
                route = ((cls, field),) + route
                cls = bundle["model"][cls]["fields"][field].get("ref")
    return dict(result)


def equal(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
    return a == b


def changed_fields(rows, updates):
    changes = {}
    for k, new in updates.items():
        old = rows.get(k)
        if old is None or new is None:
            changes[k] = None
        else:
            changes[k] = {
                f
                for f in old.keys() | new.keys()
                if f not in old or f not in new or not equal(old[f], new[f])
            }
    return changes


def schedule(session, changes, trace=None):
    tasks = set()
    for k, fields in changes.items():
        if fields is None:
            tasks.update((rid, k) for rid in session.targets[k[0]])
            if trace is not None:
                for rid in session.targets[k[0]]:
                    trace.record(rid, k, "*", (), (k,))
            fields = session.model[k[0]]["fields"]
        for f in fields:
            for rid, route in session.dependencies.get((k[0], f), ()):
                frontier = (k,)
                for edge in route:
                    frontier = {
                        p
                        for dest in frontier
                        for p in session.incoming.get(dest, {}).get(edge, ())
                    }
                    if not frontier:
                        break
                tasks.update((rid, p) for p in frontier)
                if frontier and trace is not None:
                    trace.record(rid, k, f, route, frontier)
    return tasks
