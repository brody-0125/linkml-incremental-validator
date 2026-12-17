"""Optional local adapters using only Python's standard library."""

from copy import deepcopy
import json
import sqlite3
from .journal import digest, encode


class MappingSource:
    """A live mapping of normalized class names to rows. Caller serializes mutations."""

    def __init__(self, bundle, rows):
        self.bundle = bundle
        self.rows = rows

    def snapshot(self):
        return deepcopy(self.rows)

    def fetch(self, cls, ids):
        key = self.bundle["model"][cls]["id"]
        wanted = set(ids)
        out = {}
        for row in self.rows.get(cls, []):
            x = row[key]
            if x in wanted:
                if x in out:
                    raise ValueError("duplicate source key")
                out[x] = deepcopy(row)
        return out


class SQLiteJournal:
    """Single-writer, transactional append-only Journal."""

    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS liv_journal(
            stream TEXT NOT NULL, seq INTEGER NOT NULL, payload TEXT NOT NULL,
            checksum TEXT NOT NULL, PRIMARY KEY(stream,seq))""")

    def append(self, stream, record):
        payload = encode(record)
        with self.db:
            self.db.execute(
                "INSERT INTO liv_journal VALUES (?,?,?,?)",
                (stream, record["seq"], payload, digest(record)),
            )

    def records(self, stream):
        rows = self.db.execute(
            "SELECT seq,payload,checksum FROM liv_journal WHERE stream=? ORDER BY seq",
            (stream,),
        )
        out = []
        for i, (seq, payload, checksum) in enumerate(rows, 1):
            item = json.loads(payload)
            if i != seq or item["seq"] != seq or digest(item) != checksum:
                raise ValueError("journal integrity failure")
            out.append(item)
        return out

    def __enter__(self):
        return self

    def close(self):
        self.db.close()

    def __exit__(self, *args):
        self.close()
