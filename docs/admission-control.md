# Preview a change before accepting it

Run `python -m linkml_incremental_validator.demo` from the installed checkout.
A reading of 7 °C references a profile whose maximum is 8 °C.

| Proposed maximum | Strict decision | Committed revision |
| --- | --- | --- |
| 5 °C | Reject because the reading exceeds the limit | 0 |
| 9 °C | Accept because the reading is in range | 1 |

See [the runnable implementation](../src/linkml_incremental_validator/demo.py).
Preview leaves the revision unchanged. Submit the same operations with the
same expected revision and inspect `committed`. After rejection the next
attempt still starts at zero. If another writer advanced the revision,
fetch the current state and reassess the edit. The host must coordinate
its own durable writes.
