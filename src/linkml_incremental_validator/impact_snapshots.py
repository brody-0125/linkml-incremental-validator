"""Attribute findings to a change between two complete documents."""

from collections import defaultdict
from hashlib import sha256
import json

from .document import PATH
from .patch import PatchSession


def load_base(source):
    """Read one document the way the LinkML CLI reads its input.

    The default JSON loader drops null-valued keys. Reading both sides alike
    keeps that loss from appearing as an edit.
    """
    from linkml.validator.loaders import default_loader_for_file

    items = list(default_loader_for_file(source).iter_instances())
    if len(items) != 1:
        raise ValueError(f"expected one base document, found {len(items)}")
    return items[0]


def _signatures(session, names=None):
    """Hash record content, following children that have only a document path.

    names maps (class, field) to the name the field has on the other side.
    """
    model = session.model
    done = {}

    def visit(key):
        if key in done:
            return done[key]
        cls, _ = key
        row = dict(session.rows[key])
        if model[cls]["id"] == PATH:
            del row[PATH]
        for field, spec in model[cls]["fields"].items():
            target = spec.get("ref")
            if target and row.get(field) is not None and model[target]["id"] == PATH:
                value = row[field]
                row[field] = (
                    [visit((target, x)) for x in value]
                    if spec["many"]
                    else visit((target, value))
                )
        if names:
            renamed = {names[cls, f]: v for f, v in row.items() if (cls, f) in names}
            kept = {f: v for f, v in row.items() if (cls, f) not in names}
            # A dropped field may have had the name that a renamed one now uses.
            row = {("\0" + f if f in renamed else f): v for f, v in kept.items()}
            row.update(renamed)
        text = json.dumps(row, sort_keys=True, default=repr)
        done[key] = sha256(text.encode()).hexdigest()
        return done[key]

    for key in session.rows:
        visit(key)
    return done


def _match(before, after, old, new, classes=None):
    """Map each surviving record to its earlier key.

    classes maps earlier class names to current ones; by default they agree.

    Identifiers are authoritative. A record without one is located by array
    position, which shifts, so only unchanged content establishes identity.
    The document root is always the same record.
    """
    def positional(session):
        return sorted(
            (k for k in session.rows if session.model[k[0]]["id"] == PATH and k[1] != "#"),
            key=session.order.get,
        )

    if classes is None:
        classes = {c: c for c in before.model}
    earlier = {(classes[k[0]], k[1]): k for k in before.rows if k[0] in classes}
    paths = positional(after)
    same = {k: earlier[k] for k in after.rows.keys() - set(paths) if k in earlier}
    spare = defaultdict(list)
    for key in positional(before):
        if key[0] in classes:
            spare[classes[key[0]], old[key]].append(key)
    waiting = []
    for key in paths:
        bucket = spare[key[0], new[key]]
        if earlier.get(key) in bucket:
            bucket.remove(earlier[key])
            same[key] = earlier[key]
        else:
            waiting.append(key)
    for key in waiting:
        bucket = spare[key[0], new[key]]
        if bucket:
            same[key] = bucket.pop(0)
    return same


def _classify(before, after, same, rules=None):
    """Return introduced and persisting violations, plus the earlier ones matched.

    rules maps current rule ids to earlier ones; by default they agree.
    """
    if rules is None:
        rules = {rid: rid for rid in after.rules}
    introduced, persisting, matched = set(), set(), set()
    for rid, key in after.failed:
        if "unique" in after.rules[rid]:
            continue
        previous = (rules.get(rid), same.get(key))
        if previous in before.failed:
            persisting.add((rid, key))
            matched.add(previous)
        else:
            introduced.add((rid, key))
    for group, members in after.groups.items():
        if not isinstance(members, set) or len(members) < 2:
            continue
        rid = group[0]
        source = rules.get(rid)
        # Members that already shared this key come first, in their old order.
        # Neither a row reorder nor a newcomer can then hide a new collision.
        retained = [
            k
            for k in members
            if before.membership.get((source, same.get(k))) == (source, group[1])
        ]
        retained.sort(key=lambda k: before.order[same[k]])
        joined = sorted(members.difference(retained), key=after.order.get)
        for key in retained[1:]:
            persisting.add((rid, key))
            matched.add((source, same[key]))
        introduced.update((rid, k) for k in (joined if retained else joined[1:]))
    return introduced, persisting, matched


def compare(before, after):
    """Compare two indexed PatchSession objects without changing them."""
    a, b = before.report(), after.report()
    result = dict(
        before_stage=a["stage"], after_stage=b["stage"], conforms=b["conforms"], report=b
    )
    if a["stage"] != "complete" or b["stage"] != "complete":
        # Rules were not evaluated on one side, so nothing can be attributed.
        return dict(result, assessment="unknown")
    a, b = before.session, after.session
    old, new = _signatures(a), _signatures(b)
    same = _match(a, b, old, new)
    introduced, persisting, matched = _classify(a, b, same)
    survivors = set(same.values())
    added = {k for k in b.rows if k not in same}
    modified = {k for k, previous in same.items() if new[k] != old[previous]}
    edited = added | modified

    def export(session, tokens, origin=False):
        rules = {rid: i for i, rid in enumerate(session.rules)}
        return [
            dict(
                session._finding(rid, key),
                **({"origin": "edited" if key in edited else "dependency"} if origin else {}),
            )
            for rid, key in sorted(
                tokens, key=lambda t: (rules[t[0]], session.order[t[1]])
            )
        ]

    gone = a.failed - matched
    return dict(
        result,
        assessment="compared",
        changes=dict(
            added=sorted(added),
            modified=sorted(modified),
            removed=sorted(a.rows.keys() - survivors),
        ),
        introduced=export(b, introduced, True),
        persisting=export(b, persisting, True),
        resolved=export(a, {t for t in gone if t[1] in survivors}),
        retired=export(a, {t for t in gone if t[1] not in survivors}),
    )


def snapshot_impact(bundle, before, after, *, catalog=None):
    """Report which findings a change introduced, kept, resolved or retired.

    Both arguments are documents in the layout of the compiled root class.
    Each is fully evaluated; neither is modified. An "unknown" assessment
    means that structural findings on one side prevented rule evaluation.
    """
    return compare(
        PatchSession(bundle, before, catalog=catalog, mode="incremental"),
        PatchSession(bundle, after, catalog=catalog, mode="incremental"),
    )
