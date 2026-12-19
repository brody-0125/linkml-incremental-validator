"""Bounded labels. Pass opentelemetry.metrics.get_meter(...) if desired."""

from collections import Counter
from time import perf_counter
from functools import wraps


class Metrics:
    def __init__(self, meter=None):
        self.values = Counter()
        self.otel = {}
        if meter is not None:
            for name in ("calls", "visits", "holds", "drift"):
                self.otel[name] = meter.create_counter("liv." + name)
            self.otel["seconds"] = meter.create_histogram("liv.duration", unit="s")

    def record(self, operation, result, elapsed):
        labels = (operation, result.get("assessment", "failed"))
        amounts = dict(
            calls=1,
            holds=int(result.get("action") == "hold"),
            seconds=elapsed,
            visits=result.get("stats", {}).get("ruleVisits", 0),
            drift=result.get("drift") or 0,
        )
        # Local counters remain complete even if an optional instrument fails.
        for name, x in amounts.items():
            self.values[(name, *labels)] += x
        for name, x in amounts.items():
            if name in self.otel:
                instrument = self.otel[name]
                fn = instrument.record if name == "seconds" else instrument.add
                fn(x, {"operation": labels[0], "assessment": labels[1]})

    def prometheus(self):
        return "".join(
            f'liv_{n}_total{{operation="{op}",assessment="{a}"}} {v}\n'
            for (n, op, a), v in sorted(self.values.items())
        )


def measured(fn):
    @wraps(fn)
    def wrapper(self, *a, **kw):
        if self.metrics is None:
            return fn(self, *a, **kw)
        start = perf_counter()
        out = {}
        try:
            out = fn(self, *a, **kw)
            return out
        finally:
            try:
                self.metrics.record(fn.__name__, out, perf_counter() - start)
            except Exception:
                self.metric_errors += 1

    return wrapper
