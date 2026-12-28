# Validate JSON Patch against a LinkML snapshot

From a checkout with the package installed, run:

```sh
cd examples
linkml validate --config patch.yaml --include-context patch.json
```

The [patch](../examples/patch.json) raises the first product's minimum
price to 125. The [configuration](../examples/patch.yaml) supplies the
initial snapshot and incremental strategy. Expect exit code 1 and
`SHOP-001` on an order line referencing that product. The line itself
was never edited.

For repeated edits, create a [stateful session](validate-changed-records.md).
Use [admission](admission-control.md) to prevent invalid edits from committing.
