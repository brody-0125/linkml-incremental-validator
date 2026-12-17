"""Bounded evidence: source property, reverse path and a sample of affected roots."""

from itertools import islice


class Trace:
    def __init__(self):
        self.phase = "before"
        self.causes = {}

    def record(self, rid, key, field, route, frontier):
        group = self.causes.setdefault(rid, {})
        token = (key, field, route)
        if len(group) >= 16 and token not in group:
            group["truncated"] = True
            return
        item = group.setdefault(
            token,
            dict(
                source="/".join(key), field=field, reverse=[".".join(p) for p in route]
            ),
        )
        item[self.phase] = dict(
            count=len(frontier), sample=["/".join(x) for x in islice(frontier, 3)]
        )

    def export(self, stats):
        return {
            rid: dict(
                visits=stats.get("visitsByRule", {}).get(rid, 0),
                causes=[v for k, v in data.items() if k != "truncated"],
                truncated=bool(data.get("truncated")),
            )
            for rid, data in self.causes.items()
        }
