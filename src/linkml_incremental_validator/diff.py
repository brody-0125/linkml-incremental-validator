"""Deterministic normalized snapshot comparison."""

from copy import deepcopy


def _equal(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b))
    return a == b


def _index(bundle, snapshot):
    if not isinstance(snapshot, dict):
        raise ValueError("expected a normalized snapshot")
    indexed = {}
    for cls, rows in snapshot.items():
        model = bundle["model"].get(cls)
        if model is None or not isinstance(rows, list):
            raise ValueError(f"invalid snapshot class: {cls}")
        index = indexed[cls] = {}
        for row in rows:
            key = row.get(model["id"]) if isinstance(row, dict) else None
            if not isinstance(key, str) or not key:
                raise ValueError(f"missing or invalid identifier: {cls}")
            if key in index:
                raise ValueError(f"duplicate identifier: {cls}/{key}")
            index[key] = row
    return indexed


def diff_snapshots(bundle, before, after):
    """Return record changes and, when representable, one Session.apply batch.

    Operation order preserves the requested row order, not arbitrary sorting
    of new rows. A reorder or unrepresentable class membership change requires
    rebuilding the target rather than silently emitting an inexact patch.
    """
    a, b = _index(bundle, before), _index(bundle, after)
    result = dict(added=[], modified=[], removed=[])
    ops = []
    rebuild = bool(set(a) - set(b))
    for cls in sorted(set(a) | set(b)):
        old, new = a.get(cls, {}), b.get(cls, {})
        removed = sorted(old.keys() - new.keys())
        retained = [k for k in old if k in new]
        added = [k for k in new if k not in old]
        rebuild |= (cls not in a and not new) or retained + added != list(new)
        for k in removed:
            result["removed"].append((cls, k))
            ops.append({"class": cls, "delete": k})
        for k, row in new.items():
            if k not in old:
                result["added"].append((cls, k))
            elif not _equal(old[k], row):
                result["modified"].append((cls, k))
            else:
                continue
            ops.append({"class": cls, "upsert": deepcopy(row)})
    result["operations"] = None if rebuild else ops
    return result
