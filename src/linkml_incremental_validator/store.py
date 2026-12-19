"""Read-through adapter. The caller owns Store transactions and event ordering."""

import json
from .journal import digest, encode
from collections import defaultdict, deque


class StoreSource:
    def __init__(self, database, bundle, *, aliases=None, page_size=250):
        self.db = database
        self.bundle = bundle
        self.aliases = aliases or {}
        self.page_size = page_size
        if page_size < 1:
            raise ValueError("invalid page size")
        self.reads = deque(maxlen=128)

    def _normalize(self, cls, obj):
        fields = self.bundle["model"][cls]["fields"]
        row = {}
        for p, v in obj.items():
            if v is None:
                continue
            if (
                fields.get(p, {}).get("type") == "boolean"
                and isinstance(v, str)
                and v.lower() in ("true", "false")
            ):
                v = v.lower() == "true"
            row[p] = v
        return row

    def fetch(self, cls, ids):
        key = self.bundle["model"][cls]["id"]
        coll = self.db.get_collection(
            self.aliases.get(cls, cls), create_if_not_exists=False
        )
        ids = sorted(set(ids))
        found = {}
        for start in range(0, len(ids), self.page_size):
            chunk = ids[start : start + self.page_size]
            result = coll.find({key: {"$in": chunk}}, limit=len(chunk) + 1)
            self.reads.append((cls, len(chunk), len(result.rows)))
            for obj in result.rows:
                if obj[key] not in chunk or obj[key] in found:
                    raise ValueError("unexpected Store key")
                found[obj[key]] = self._normalize(cls, obj)
        return found

    def hydrate(self, local, cached=()):
        """Complete missing reachable references in breadth-first, class-batched reads."""
        data = {c: list(rows) for c, rows in local.items()}
        ids = {c: spec["id"] for c, spec in self.bundle["model"].items()}
        seen = {(c, r[ids[c]]) for c, rows in data.items() for r in rows}
        todo = [(c, r) for c, rows in data.items() for r in rows]
        while todo:
            requests = defaultdict(set)
            for c, row in todo:
                for p, s in self.bundle["model"][c]["fields"].items():
                    if "ref" not in s or row.get(p) is None:
                        continue
                    vs = row[p] if s["many"] else [row[p]]
                    if not isinstance(vs, list):
                        continue
                    for x in vs:
                        if (
                            type(x) == str
                            and (s["ref"], x) not in seen
                            and (s["ref"], x) not in cached
                        ):
                            seen.add((s["ref"], x))
                            requests[s["ref"]].add(x)
            todo = []
            for c, keys in requests.items():
                for row in self.fetch(c, keys).values():
                    data.setdefault(c, []).append(row)
                    todo.append((c, row))
        return data

    def scan(self, cls):
        """A stable view and deterministic pagination are required from the backend."""
        coll = self.db.get_collection(
            self.aliases.get(cls, cls), create_if_not_exists=False
        )
        count = coll.size()
        rows = {}
        key = self.bundle["model"][cls]["id"]
        while len(rows) < count:
            page = coll.find({}, offset=len(rows), limit=self.page_size)
            self.reads.append((cls, self.page_size, len(page.rows)))
            if not page.rows:
                raise ValueError("incomplete page")
            for row in page.rows:
                if row[key] in rows:
                    raise ValueError("unstable pagination or duplicate id")
                rows[row[key]] = self._normalize(cls, row)
        if len(rows) != count or coll.size() != count:
            raise ValueError("collection changed")
        return rows

    def snapshot(self):
        return {c: list(self.scan(c).values()) for c in self.bundle["model"]}

    def reverse(self, cls, ids):
        """Direct incoming references, including list slots. Portable scan fallback."""
        targets = set(ids)
        found = defaultdict(set)
        for c, spec in self.bundle["model"].items():
            slots = [
                (p, f["many"]) for p, f in spec["fields"].items() if f.get("ref") == cls
            ]
            if slots:
                for x, row in self.scan(c).items():
                    for p, many in slots:
                        if p not in row:
                            continue
                        if many and not isinstance(row[p], list):
                            raise ValueError("invalid reference list")
                        if targets.intersection(row[p] if many else [row[p]]):
                            found[c].add(x)
        return {c: sorted(keys) for c, keys in found.items()}

    def watch(self, *, position=None, policy=None, trusted_feed=False, **options):
        from .monitor import Monitor

        return Monitor(
            self, position=position, policy=policy, trusted_feed=trusted_feed, **options
        )

    def scoped(self, roots):
        return RootSource(self, roots)


class RootSource:
    """Fixed roots and their outgoing closure. No global uniqueness claim."""

    def __init__(self, source, roots):
        if not roots or any(
            c not in source.bundle["model"]
            or not isinstance(ids, (list, tuple))
            or not ids
            or not all(type(x) == str and x for x in ids)
            for c, ids in roots.items()
        ):
            raise ValueError("nonempty roots required")
        self.parent = source
        self.bundle = source.bundle
        self.aliases = source.aliases
        self.scope = {c: sorted(set(roots[c])) for c in sorted(roots)}

    def snapshot(self):
        data = {}
        for c, ids in self.scope.items():
            rows = self.parent.fetch(c, ids)
            if rows.keys() != set(ids):
                raise ValueError("missing required root")
            data[c] = [rows[k] for k in ids]
        return self.parent.hydrate(data)

    def fetch(self, cls, ids):
        raise ValueError("scoped validation requires closure refresh")

    def watch(self, **options):
        from .monitor import Monitor

        return Monitor(self, **options)


class StoreJournal:
    """Dedicated LinkML Store database. One writer per stream, no concurrent append."""

    def __init__(self, database, collection="liv_journal"):
        self.db = database
        self.collection = collection
        self._connection = None
        self._indexed = False

    def __enter__(self):
        """Pin a DuckDB file handle. All record I/O still goes through Store."""
        if self._connection is not None:
            raise RuntimeError("already open")
        if self.db.engine.dialect.name != "duckdb":
            raise ValueError("pinned mode requires DuckDB")
        self._connection = self.db.engine.connect()
        try:
            if self.collection in self.db.list_collection_names():
                self._index()
        except Exception:
            self.close()
            raise
        return self

    def _index(self):
        q = self.db.engine.dialect.identifier_preparer.quote_identifier
        with self.db.engine.begin() as cx:
            cx.exec_driver_sql(
                f"CREATE UNIQUE INDEX IF NOT EXISTS {q(self.collection + '_key')} ON {q(self.collection)} (stream,seq)"
            )
        self._indexed = True

    def close(self):
        if self._connection is not None:
            self._connection.close()
            self._connection = None
            self._indexed = False

    def __exit__(self, *args):
        self.close()

    def records(self, stream):
        if self.collection not in self.db.list_collection_names():
            return []
        c = self.db.get_collection(self.collection, create_if_not_exists=False)
        result = c.find({"stream": digest(stream)}, limit=-1)
        if len(result.rows) != result.num_rows:
            raise ValueError("incomplete journal")
        out = []
        for i, row in enumerate(sorted(result.rows, key=lambda r: r["seq"]), 1):
            item = json.loads(row["payload"])
            if row["seq"] != i or item["seq"] != i or row["checksum"] != digest(item):
                raise ValueError("journal integrity failure")
            out.append(item)
        return out

    def append(self, stream, record):
        key = digest(stream)
        c = self.db.get_collection(self.collection)
        if (
            not self._indexed
            and self.collection in self.db.list_collection_names()
            and c.size()
        ):
            if c.find({"stream": key, "seq": record["seq"]}, limit=1).rows:
                raise ValueError("stale writer")
        c.insert(
            [
                dict(
                    stream=key,
                    seq=record["seq"],
                    payload=encode(record),
                    checksum=digest(record),
                )
            ]
        )
        if self._connection is not None and not self._indexed:
            self._index()


class StoreListener:
    def __init__(self, monitor):
        self.monitor = monitor
        self.keys = defaultdict(set)
        self.incomplete = False

    def listener(self, collection, patches):
        """Collect hints only. Flush outside the transaction after commit."""
        src = self.monitor.source
        cls = next(
            (
                c
                for c in src.bundle["model"]
                if getattr(src, "aliases", {}).get(c, c) == collection.alias
            ),
            None,
        )
        if not cls or not patches:
            self.incomplete = True
            return
        field = src.bundle["model"][cls]["id"]
        for p in patches:
            value = p.get("value")
            if (
                p.get("op") != "add"
                or not isinstance(value, dict)
                or not isinstance(value.get(field), str)
            ):
                self.incomplete = True
            else:
                self.keys[cls].add(value[field])

    def flush(self, *, previous, position):
        """Process only the announced committed batch; use reconcile to catch up."""
        try:
            if self.incomplete or not self.keys or self.monitor.trusted_feed:
                return self.monitor._reconcile_batch(previous=previous, position=position)
            return self.monitor.refresh(
                {c: sorted(ids) for c, ids in self.keys.items()},
                previous=previous,
                position=position,
            )
        finally:
            self.keys.clear()
            self.incomplete = False
