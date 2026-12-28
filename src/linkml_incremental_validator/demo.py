"""Try strict admission with the bundled cold-chain example."""

from pathlib import Path

from . import Gate, PatchSession, Policy, compile_schema


def main():
    here = Path(__file__).parent
    bundle = compile_schema(here / "cold-chain.yaml", rules=here / "cold-rules.yaml")
    data = {
        "profiles": [{"id": "chilled", "min_c": 2, "max_c": 8}],
        "readings": [{"id": "sensor1", "temperature": 7, "profile": "chilled"}],
    }
    gate = Gate(PatchSession(bundle, data), Policy("strict"))
    for limit in (5, 9):
        patch = [{"op": "replace", "path": "/profiles/0/max_c", "value": limit}]
        preview = gate.preview(patch, expected_revision=0)
        result = gate.submit(patch, expected_revision=0)
        if preview["action"] != result["action"]:
            raise RuntimeError("Preview disagrees with submission")
        status = "accepted" if result["committed"] else "rejected"
        print(f"max_c={limit} {status} revision={result['revision']}")


if __name__ == "__main__":
    main()
