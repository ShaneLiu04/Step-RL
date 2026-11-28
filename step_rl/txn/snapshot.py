"""Business-state snapshots and field-level deltas (AR036).

A snapshot is ``collection -> primary key -> record``.  It is read from the
system of record (an API, a read-only database, an export) - never from the
page - so it sees the effects a browser executor cannot see.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Iterator, Mapping, Tuple

Record = Dict[str, Any]
Snapshot = Dict[str, Dict[str, Record]]


def normalize(raw: Mapping[str, Iterable[Mapping[str, Any]]], key: str = "id") -> Snapshot:
    """Turn ``{collection: [record, ...]}`` into ``{collection: {pk: record}}``."""

    snapshot: Snapshot = {}
    for collection, records in raw.items():
        table: Dict[str, Record] = {}
        for record in records:
            if key not in record:
                raise ValueError(f"record in {collection!r} has no {key!r} field: {dict(record)!r}")
            table[str(record[key])] = dict(record)
        snapshot[collection] = table
    return snapshot


def digest(snapshot: Snapshot) -> str:
    payload = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


@dataclass
class Delta:
    created: Dict[str, Dict[str, Record]] = field(default_factory=dict)
    deleted: Dict[str, Dict[str, Record]] = field(default_factory=dict)
    updated: Dict[str, Dict[str, Dict[str, Tuple[Any, Any]]]] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not (self.created or self.deleted or self.updated)

    def changes(self) -> Iterator[Tuple[str, str, str, Dict[str, Tuple[Any, Any]]]]:
        """Yield ``(kind, collection, pk, fields)`` for every change."""

        for collection, rows in self.created.items():
            for pk, record in rows.items():
                yield "created", collection, pk, {k: (None, v) for k, v in record.items()}
        for collection, rows in self.deleted.items():
            for pk, record in rows.items():
                yield "deleted", collection, pk, {k: (v, None) for k, v in record.items()}
        for collection, rows in self.updated.items():
            for pk, fields in rows.items():
                yield "updated", collection, pk, fields

    def summary(self) -> Dict[str, Any]:
        return {
            "created": {c: sorted(rows) for c, rows in self.created.items()},
            "deleted": {c: sorted(rows) for c, rows in self.deleted.items()},
            "updated": {
                c: {pk: {f: list(v) for f, v in fields.items()} for pk, fields in rows.items()}
                for c, rows in self.updated.items()
            },
        }


def diff(before: Snapshot, after: Snapshot, ignore: Iterable[str] = ()) -> Delta:
    ignored = set(ignore)
    delta = Delta()
    for collection in sorted(set(before) | set(after)):
        old_rows = before.get(collection, {})
        new_rows = after.get(collection, {})
        created = {pk: new_rows[pk] for pk in new_rows.keys() - old_rows.keys()}
        deleted = {pk: old_rows[pk] for pk in old_rows.keys() - new_rows.keys()}
        updated: Dict[str, Dict[str, Tuple[Any, Any]]] = {}
        for pk in old_rows.keys() & new_rows.keys():
            old, new = old_rows[pk], new_rows[pk]
            fields = {
                name: (old.get(name), new.get(name))
                for name in (old.keys() | new.keys()) - ignored
                if old.get(name) != new.get(name)
            }
            if fields:
                updated[pk] = fields
        if created:
            delta.created[collection] = created
        if deleted:
            delta.deleted[collection] = deleted
        if updated:
            delta.updated[collection] = updated
    return delta
