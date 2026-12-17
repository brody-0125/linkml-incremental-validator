"""Operation-local counters that do not change validation reports."""

from contextlib import contextmanager
from contextvars import ContextVar

_current = ContextVar("validation_work", default=None)
_KEYS = ("ruleVisits", "predicateChecks", "ruleBodies")


def empty_work():
    return dict.fromkeys(_KEYS, 0)


@contextmanager
def measure_rule_work():
    """Count actual rule work in this scope, including nested scopes."""
    parent = _current.get()
    counts = empty_work()
    token = _current.set(counts)
    try:
        yield counts
    finally:
        _current.reset(token)
        if parent is not None:
            for key in _KEYS:
                parent[key] += counts[key]


def record_rule_visit(guarded):
    counters = _current.get()
    if counters is not None:
        counters["ruleVisits"] += 1
        counters["predicateChecks"] += int(guarded)


def record_rule_body():
    counters = _current.get()
    if counters is not None:
        counters["ruleBodies"] += 1
