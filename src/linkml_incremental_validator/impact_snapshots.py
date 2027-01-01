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


class Link:
    """Names shared by both sides. A schema comparison supplies its own mapping."""

    altered = frozenset()

    def cls(self, name):
        """Return the earlier class of a current one, or None."""
        return name

    def rule(self, rid):
        """Return the earlier rule of a current one, or None."""
        return rid


def _signatures(session, fields=None):
    """Hash record content, following children that have only a document path.

    fields optionally maps (class, field) to the name used on the other side.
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
        if fields:
            row = {fields.get((cls, f), f): value for f, value in row.items()}
        text = json.dumps(row, sort_keys=True, default=repr)
        done[key] = sha256(text.encode()).hexdigest()
        return done[key]

    for key in session.rows:
        visit(key)
    return done


def _match(before, after, old, new, link):
    """Map each surviving record to its earlier key.

    Identifiers are authoritative. A record without one is located by array
    position, which shifts, so only unchanged content establishes identity.
    The document root is always the same record.
    """
    def positional(session):
        return lambda k: session.model[k[0]]["id"] == PATH and k[1] != "#"

    was, now = positional(before), positional(after)
    same = {}
    for key in after.rows:
        previous = link.cls(key[0]), key[1]
        if previous in before.rows and not was(previous) and not now(key):
            same[key] = previous
    spare = defaultdict(list)
    for key in sorted(filter(was, before.rows), key=before.order.get):
        spare[key[0], old[key]].append(key)
    waiting = []
    for key in sorted(filter(now, after.rows), key=after.order.get):
        previous = link.cls(key[0]), key[1]
        bucket = spare[previous[0], new[key]]
        if previous in bucket:
            bucket.remove(previous)
            same[key] = previous
        else:
            waiting.append(key)
    for key in waiting:
        bucket = spare[link.cls(key[0]), new[key]]
        if bucket:
            same[key] = bucket.pop(0)
    return same


def _classify(before, after, same, link):
    """Return introduced and persisting violations, plus the earlier ones matched."""
    introduced, persisting, matched = set(), set(), set()
    for rid, key in after.failed:
        if "unique" in after.rules[rid]:
            continue
        previous = (link.rule(rid), same.get(key))
        if previous in before.failed:
            persisting.add((rid, key))
            matched.add(previous)
        else:
            introduced.add((rid, key))
    for group, members in after.groups.items():
        if not isinstance(members, set) or len(members) < 2:
            continue
        rid, values = group
        earlier = link.rule(rid)
        # Members that already shared this key come first, in their old order.
        # Neither a row reorder nor a newcomer can then hide a new collision.
        retained = [
            k
            for k in members
            if before.membership.get((earlier, same.get(k))) == (earlier, values)
        ]
        retained.sort(key=lambda k: before.order[same[k]])
        joined = sorted(members.difference(retained), key=after.order.get)
        for key in retained[1:]:
            persisting.add((rid, key))
            matched.add((earlier, same[key]))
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
    return dict(result, **attribute(before.session, after.session))


def attribute(a, b, link=Link(), fields=None):
    """Classify the rule findings of two structurally valid sessions."""
    old, new = _signatures(a, fields), _signatures(b)
    same = _match(a, b, old, new, link)
    introduced, persisting, matched = _classify(a, b, same, link)
    survivors = set(same.values())
    added = {k for k in b.rows if k not in same}
    modified = {k for k, previous in same.items() if new[k] != old[previous]}
    edited = added | modified

    def cause(rid, key):
        if rid in link.altered:
            return "rule"
        return "edited" if key in edited else "dependency"

    def export(session, tokens, origin=False):
        rules = {rid: i for i, rid in enumerate(session.rules)}
        return [
            dict(
                session._finding(rid, key),
                **({"origin": cause(rid, key)} if origin else {}),
            )
            for rid, key in sorted(
                tokens, key=lambda t: (rules[t[0]], session.order[t[1]])
            )
        ]

    gone = a.failed - matched
    return dict(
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
