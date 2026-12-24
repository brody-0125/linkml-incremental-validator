"""Measure temporary SchemaView retention in an isolated Python process."""

import argparse
import gc
import json
import sys
import tracemalloc
import weakref
from importlib.metadata import version
from pathlib import Path

from linkml_runtime.utils.schemaview import SchemaView

from linkml_incremental_validator import compile_schema


def measure(schema, mode, count):
    # Keep an independent caller-owned view alive, outside the observation window.
    control = SchemaView(str(schema))
    control_class = control.get_class("Snapshot")
    expected = compile_schema(control)
    original_init = SchemaView.__init__
    observed = []
    direct = []

    def observe(view, *args, **kwargs):
        original_init(view, *args, **kwargs)
        ref = weakref.ref(view)
        observed.append(ref)
        # Other runtime helpers may construct their own views. Count separately.
        if sys._getframe(1).f_code is compile_schema.__code__:
            direct.append(ref)

    failures = 0
    unchanged = True
    gc.collect()
    tracemalloc.start()
    before = tracemalloc.get_traced_memory()[0]
    SchemaView.__init__ = observe
    try:
        for _ in range(count):
            if mode == "valid":
                unchanged &= compile_schema(schema) == expected
            else:
                try:
                    compile_schema(schema, root="MissingRoot")
                except ValueError as exc:
                    if str(exc) != "unknown snapshot class":
                        raise
                    failures += 1
                else:
                    raise AssertionError("missing root unexpectedly accepted")
    finally:
        SchemaView.__init__ = original_init
    gc.collect()
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "linkml_runtime": version("linkml-runtime"),
        "mode": mode,
        "calls": count,
        "direct_views_constructed": len(direct),
        "direct_views_retained_after_gc": sum(ref() is not None for ref in direct),
        "all_views_constructed": len(observed),
        "all_views_retained_after_gc": sum(ref() is not None for ref in observed),
        "expected_failures": failures,
        "compiled_output_equal": unchanged if mode == "valid" else None,
        "caller_owned_view_unchanged": (
            control.get_class("Snapshot") is control_class
            and compile_schema(control) == expected
        ),
        "traced_current_delta_bytes": current - before,
        "traced_peak_delta_bytes": peak - before,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("valid", "missing-root"), required=True)
    parser.add_argument("--count", type=int, choices=range(1, 101), default=10, metavar="1..100")
    args = parser.parse_args()
    schema = Path(__file__).resolve().parents[1] / "examples/cold-chain.yaml"
    print(json.dumps(measure(schema, args.mode, args.count), sort_keys=True))
