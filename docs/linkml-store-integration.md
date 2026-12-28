# Refresh changed records from LinkML Store

From the checkout in a separate Python environment, run:

```sh
python -m pip install '.[store]'
(cd examples && python store_demo.py)
```

The [DuckDB example](../examples/store_demo.py) changes product A outside
the monitor and refreshes its ID through `StoreSource`. Look for
`SHOP-001` in the returned report and inspect the recorded reads.
The in-memory clock only simulates a commit position.

In production, obtain a position from the committed source transaction.
Keep the previous acknowledged position until journal persistence succeeds.
If the source moves during a fallback scan, reconcile it before advancing
the checkpoint. See [operations](../README.md#operations-and-integrations).
