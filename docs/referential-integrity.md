# Check references after a LinkML update

In the [commerce rules](../examples/rules.yaml), `SHOP-001` reads both
`OrderLine.price` and `product.floor_price`. Validating just the updated
product misses the dependent order line. Try the [price change](json-patch-validation.md)
and inspect the reported object identifier.

Before deleting a referenced record, preview the removal against a complete
snapshot. Removing an array element can shift later paths, so build the next
patch against the new revision. Re-read any missing dependencies before
approving a change. A clean result over a subset cannot establish global
integrity. The [admission policy](admission-control.md) and the host's
storage transaction have separate responsibilities.
