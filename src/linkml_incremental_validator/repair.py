"""Decide whether an edit only removes structural defects."""

from collections import Counter

from .document import PATH, flatten
from .engine import inspect_fields
from .incremental import Session, issue


def _rows(session):
    """Yield normalized rows, including ones the indexes cannot hold."""
    indexed = session if isinstance(session, Session) else session.session
    if indexed is not None:
        for (cls, _), row in indexed.rows.items():
            yield cls, row
        return
    bundle, doc = session.bundle, session._doc
    if "document" in bundle:
        data = flatten(bundle, doc, session.catalog)
    else:
        data = {
            bundle["collections"][name]: rows
            for name, rows in (doc.items() if isinstance(doc, dict) else ())
            if name in bundle["collections"] and isinstance(rows, list)
        }
    for cls, rows in data.items():
        for row in rows:
            if isinstance(row, dict):
                yield cls, row


def defects(session):
    """Count structural defects by identity rather than by report position.

    A report names list positions, summarizes unknown fields in one message
    and omits the target of a missing reference. Those details change, or stay
    the same, for reasons unrelated to which defects exist.
    """
    model = session.bundle["model"]

    def place(cls, x):
        positional = model[cls]["id"] == PATH and x != "#"
        return f"{cls}/{x}" if type(x) is str and x and not positional else cls

    found = Counter()
    present = set()
    refs = []
    for cls, row in _rows(session):
        spec = model[cls]
        x = row.get(spec["id"])
        if type(x) is str and x:
            present.add((cls, x))
        inspect_fields(spec["fields"], row, place(cls, x), None, refs, None)
        if spec["shape"]["additionalProperties"] is False:
            for field in row.keys() - spec["shape"]["properties"].keys():
                found["UNKNOWN_FIELD", place(cls, x), str(field), "unexpected"] += 1
    for focus, loc, cls, x in refs:
        if (cls, x) not in present:
            found["REFERENCE", focus, loc.split("[")[0], f"missing {cls}/{x}"] += 1
    for e in session.report()["results"]:
        if e["code"] == "REFERENCE" or e["code"] == "UNKNOWN_FIELD" and not e["path"]:
            continue
        cls, _, x = e["focus"].partition("/")
        # Rows without an identifier are reported as Class[index].
        focus = place(cls, x) if x and cls in model else cls.split("[")[0]
        head, *tail = e["path"].split("/")
        path = "/".join([head, *(part for part in tail if not part.isdecimal())])
        found[e["code"], focus, path, e["message"]] += 1
    return found


def assess(before, after):
    """Compare a structurally invalid session with its candidate."""
    complete = after.report()["stage"] == "complete"
    old, new = defects(before), Counter() if complete else defects(after)
    introduced = new - old
    return dict(
        fixed=(old - new).total(),
        remaining=new.total(),
        introduced=[issue(*key) for key in sorted(introduced.elements())],
    )
