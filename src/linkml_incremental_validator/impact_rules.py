from .incremental import Session
from .dependencies import compile_index


def rule_impact(session, candidate):
    """Side-effect-free preflight against the same normalized records."""
    old = session.bundle
    if any(
        old.get(k) != candidate.get(k) for k in ("model", "collections", "document")
    ):
        raise ValueError("schema change requires data migration and a fresh baseline")
    before = session.rules
    after = {r["id"]: r for r in candidate["rules"]}
    added = after.keys() - before.keys()
    removed = before.keys() - after.keys()
    modified = {k for k in before.keys() & after.keys() if before[k] != after[k]}
    targets = added | removed | modified
    fields = sorted(
        {
            f"{c}.{p}"
            for b in (old, candidate)
            for (c, p), edges in compile_index(b).items()
            if any(r in targets for r, _ in edges)
        }
    )
    classes = {
        rules[r]["target"] for rules in (before, after) for r in targets & rules.keys()
    }
    impact = dict(
        added=sorted(added),
        removed=sorted(removed),
        modified=sorted(modified),
        fields=fields,
        candidate_rows=sum(session.class_sizes.get(c, 0) for c in classes),
    )
    a = session.report()
    b = Session(candidate, session.snapshot()).report()
    if a["stage"] != "complete" or b["stage"] != "complete":
        return dict(impact, assessment="unknown")

    def findings(report):
        return {
            (e["code"], e["focus"], e["path"], e["severity"]) for e in report["results"]
        }

    return dict(
        impact,
        assessment="compared",
        introduced=sorted(findings(b) - findings(a)),
        disappeared=sorted(findings(a) - findings(b)),
    )
