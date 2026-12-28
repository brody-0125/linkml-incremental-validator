import subprocess
import sys
from pathlib import Path

import linkml_incremental_validator.demo as demo


def test_installed_demo(tmp_path):
    for name in ("cold-chain.yaml", "cold-rules.yaml"):
        source = Path(__file__).resolve().parents[1] / "examples" / name
        assert Path(demo.__file__).with_name(name).read_bytes() == source.read_bytes()
    result = subprocess.run(
        [sys.executable, "-m", demo.__name__],
        cwd=tmp_path, capture_output=True, text=True, check=True,
    )
    assert result.stdout.splitlines() == [
        "max_c=5 rejected revision=0",
        "max_c=9 accepted revision=1",
    ]
    assert not list(tmp_path.iterdir())
