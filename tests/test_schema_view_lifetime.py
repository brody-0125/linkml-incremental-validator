"""Track the pinned upstream lifetime limitation without modifying shared caches."""

import json
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("mode", ["valid", "missing-root"])
def test_pinned_runtime_retains_compiler_views(mode):
    script = Path(__file__).resolve().parents[1] / "bench/schema_view_lifetime.py"
    process = subprocess.run(
        [sys.executable, str(script), "--mode", mode, "--count", "3"],
        check=True, capture_output=True, text=True, timeout=60,
    )
    result = json.loads(process.stdout)
    assert result["linkml_runtime"] == "1.12.2"
    assert result["direct_views_constructed"] == 3
    # Compatibility observation, not desired behavior: update on a supported
    # upstream release that fixes the cache lifetime.
    assert result["direct_views_retained_after_gc"] == 3
    assert result["caller_owned_view_unchanged"]
    assert result["expected_failures"] == (3 if mode == "missing-root" else 0)
    assert result["compiled_output_equal"] == (True if mode == "valid" else None)
