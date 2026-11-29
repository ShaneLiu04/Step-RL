"""Draft a contract from one recorded run (AR038, ``step-rl txn record``).

Writing a contract by hand means knowing the system's data model.  Recording
one correct run - a human doing the task once in the browser while the shell
reads state before and after and logs every write request - gives almost
everything a contract needs:

* the diff names the effects and which record they touched;
* the before-snapshot shows which business fields identify that record
  uniquely (the precondition) and which fields point at it (foreign keys
  become :class:`Ref`);
* fields that change on every save (timestamps, versions) become ``ignore``;
* the recorded write requests become fence ``Write`` templates.

The draft is checked against the recording itself before it is shown: it
must verify the recorded change and its fence must let the recorded writes
through.  It is still a draft: the notes say what a human should review
(literal texts that are task parameters, keys picked by heuristics).
"""

from __future__ import annotations

import json
import keyword
import re
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import parse_qsl, urlsplit

from .contract import Contract, Created, Deleted, Exists, Ref, Scope, Updated, Write
from .fence import SAFE_METHODS, WriteFence
from .snapshot import Record, Snapshot, diff

NOISE = re.compile(r"(^|_)(modified|updated|changed|timestamp|mtime|version|etag|revision|rev|"
                   r"updated_at|modified_at|last_modified|last_updated|seen|synced)$", re.I)
# A time-valued field is bookkeeping only when its name says so: ``due_date``
# is business data even though it holds a timestamp.
STAMP_NAME = re.compile(r"(_at|_ts)$|^(ts|time|date|datetime)$", re.I)
ISO_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
SCALAR = (str, int, float, bool)
KEY_PREFERENCE = ("title", "name", "subject", "code", "number", "email", "key", "slug", "label")


@dataclass
class RecordedRequest:
    method: str
    url: str
    fields: Tuple[str, ...] = ()  # form / JSON field names, never their values

    @property
    def path(self) -> str:
        return urlsplit(self.url).path

    def to_dict(self) -> Dict[str, Any]:
        return {"method": self.method, "url": self.url, "fields": list(self.fields)}


class RequestRecorder:
    """Logs the mutating requests a browser context sends to ``origin``.
    Duck-typed on Playwright's ``context.on("request", ...)``."""

    def __init__(self, origin: str) -> None:
        self.origin = origin.rstrip("/")
        self.requests: List[RecordedRequest] = []

    def attach(self, context: Any) -> None:
        context.on("request", self.observe)

    def observe(self, request: Any) -> None:
        method = request.method.upper()
        if method in SAFE_METHODS or not request.url.startswith(self.origin):
            return
        if getattr(request, "resource_type", "") not in ("", "document", "fetch", "xhr", "other"):
            return
        body = ""
        try:
            body = request.post_data or ""
        except Exception:
            pass
        self.requests.append(RecordedRequest(method, request.url, field_names(body)))


def field_names(body: str) -> Tuple[str, ...]:
    body = body.strip()
    if body.startswith("{"):
        try:
            return tuple(sorted(json.loads(body)))
        except ValueError:
            return ()
    return tuple(sorted({k for k, _v in parse_qsl(body, keep_blank_values=True)} - {"csrfmiddlewaretoken"}))


@dataclass
class Draft:
    contract: Contract
    notes: List[str]
    checks: Dict[str, bool] = field(default_factory=dict)
    source: str = ""

    @property
    def ok(self) -> bool:
        return all(self.checks.values())


def _singular(collection: str) -> str:
    name = re.sub(r"[^0-9a-zA-Z_]", "_", collection).strip("_") or "record"
    if name[0].isdigit():
        name = "r_" + name
    if name.endswith("ies"):
        name = name[:-3] + "y"
    elif name.endswith("s") and not name.endswith("ss"):
        name = name[:-1]
    return name + "_" if keyword.iskeyword(name) else name


def _noisy(name: str, values: Iterable[Any]) -> bool:
    if NOISE.search(name):
        return True
    values = list(values)
    return bool(STAMP_NAME.search(name)) and bool(values) and all(
        isinstance(v, str) and ISO_TIME.match(v) for v in values)


def _pk_field(record: Record, pk: str) -> Optional[str]:
    if str(record.get("id")) == pk:
        return "id"
    for name, value in record.items():
        if isinstance(value, SCALAR) and not isinstance(value, bool) and str(value) == pk:
            return name
    return None


def _identity(rows: Mapping[str, Record], pk: str, avoid: Iterable[str]) -> Optional[Dict[str, Any]]:
    """Smallest set of stable, human-meaningful fields that picks ``pk`` alone."""

    record = rows[pk]
    skip = set(avoid)
    usable = [k for k, v in record.items()
              if k not in skip and isinstance(v, SCALAR) and not isinstance(v, bool) and v not in ("", None)
              and not _noisy(k, [v]) and not (isinstance(v, str) and ISO_TIME.match(v)) and str(v) != pk]
    rank = {name: i for i, name in enumerate(KEY_PREFERENCE)}
    usable.sort(key=lambda k: (min((rank[p] for p in rank if p in k.lower()), default=len(rank)),
                               not isinstance(record[k], str), k))
    for size in (1, 2, 3):
        for names in combinations(usable[:8], size):
            if sum(1 for r in rows.values() if all(r.get(n) == record[n] for n in names)) == 1:
                return {n: record[n] for n in names}
    return None


class _Binder:
    def __init__(self, before: Snapshot, changed: Mapping[str, Iterable[str]]) -> None:
        self.before = before
        self.changed = changed
        self.names: Dict[Tuple[str, str], str] = {}
        self.require: List[Exists] = []
        self.notes: List[str] = []

    def bind(self, collection: str, pk: str) -> str:
        key = (collection, pk)
        if key in self.names:
            return self.names[key]
        base = _singular(collection)
        name = base
        n = 2
        while name in self.names.values():
            name, n = f"{base}{n}", n + 1
        self.names[key] = name
        rows = self.before.get(collection, {})
        where = _identity(rows, pk, self.changed.get(collection, ())) if pk in rows else None
        if where is None:
            pk_field = _pk_field(rows.get(pk, {}), pk) or "id"
            where = {pk_field: rows.get(pk, {}).get(pk_field, pk)}
            self.notes.append(f"{collection} {pk}: no unique business key found; the precondition pins it by "
                              f"{pk_field}, which only fits this one record - replace it with what the task names")
        else:
            self.notes.append(f"{collection} {pk} is identified by {sorted(where)} (unique in the recording) - "
                              "these are task parameters")
        self.require.append(Exists(collection, where, bind=name))
        return name


def draft_contract(before: Snapshot, after: Snapshot, requests: Sequence[RecordedRequest] = (), *,
                   intent: str = "", ignore: Sequence[str] = ()) -> Draft:
    raw = diff(before, after)
    notes: List[str] = []
    noise = set(ignore)
    for kind, _collection, _pk, fields in raw.changes():
        if kind == "updated":
            noise.update(name for name, (old, new) in fields.items() if _noisy(name, [old, new]))
    if noise - set(ignore):
        notes.append(f"ignored as bookkeeping (changes on every save): {sorted(noise - set(ignore))}")
    delta = diff(before, after, sorted(noise))
    changed = {c: {f for fields in rows.values() for f in fields} for c, rows in delta.updated.items()}
    binder = _Binder(before, changed)
    effects: List[Any] = []

    for collection, rows in sorted(delta.updated.items()):
        for pk, fields in sorted(rows.items()):
            name = binder.bind(collection, pk)
            pk_field = _pk_field(before[collection][pk], pk) or "id"
            effects.append(Updated(collection, {pk_field: Ref(name)}, {f: new for f, (_old, new) in sorted(fields.items())}))
    for collection, rows in sorted(delta.deleted.items()):
        for pk in sorted(rows):
            name = binder.bind(collection, pk)
            effects.append(Deleted(collection, {(_pk_field(rows[pk], pk) or "id"): Ref(name)}))

    scope: Dict[Tuple[str, str, str], Scope] = {}
    created: Dict[Tuple[str, Tuple], int] = {}
    created_where: Dict[Tuple[str, Tuple], Dict[str, Any]] = {}
    for collection, rows in sorted(delta.created.items()):
        for pk, record in sorted(rows.items()):
            where: Dict[str, Any] = {}
            for fname, value in sorted(record.items()):
                if fname == _pk_field(record, pk) or value is None or fname in noise:
                    continue
                if not isinstance(value, SCALAR) or (isinstance(value, str) and ISO_TIME.match(value)):
                    continue
                parent = _parent(before, fname, value, collection)
                if parent is not None:
                    ref = binder.bind(*parent)
                    where[fname] = Ref(ref)
                    scope[(collection, fname, ref)] = Scope(collection, {fname: Ref(ref)})
                elif not _identifier_like(fname, value, before.get(collection, {})):
                    where[fname] = value
            key = (collection, tuple(sorted((k, repr(v)) for k, v in where.items())))
            created[key] = created.get(key, 0) + 1
            created_where[key] = where
    for key, count in created.items():
        effects.append(Created(key[0], created_where[key], count=count))
        if not any(isinstance(v, Ref) for v in created_where[key].values()):
            notes.append(f"created {key[0]} has no link to a bound record; it is matched by its values alone")

    for (collection, pk), name in binder.names.items():
        pk_field = _pk_field(before.get(collection, {}).get(pk, {}), pk) or "id"
        scope.setdefault((collection, pk_field, name), Scope(collection, {pk_field: Ref(name)}))
        for child, fname in _children(before, after, collection):
            scope.setdefault((child, fname, name), Scope(child, {fname: Ref(name)}))

    empty = sorted(c for c in set(before) | set(after) if not before.get(c) and not after.get(c))
    if empty:
        notes.append(f"{empty} had no records in the recording, so links into them are unknown: if they can "
                     "reference a bound record, add a Scope for them")
    bound = {name: pk for (collection, pk), name in binder.names.items()}
    writes: Dict[Tuple[str, str], int] = {}
    for request in requests:
        path = request.path
        for name, pk in sorted(bound.items(), key=lambda item: -len(item[1])):
            path = re.sub(rf"(?<=/){re.escape(pk)}(?=/|$)", "{" + name + "}", path)
        writes[(request.method.upper(), path)] = writes.get((request.method.upper(), path), 0) + 1
        if "{" not in path and bound:
            notes.append(f"write {request.method} {request.path} names no bound record; the fence allows it as is")
    strings = [v for e in effects for v in getattr(e, "set", {}).values() if isinstance(v, str) and len(v) > 12]
    strings += [v for e in effects if isinstance(e, Created) for v in e.where.values()
                if isinstance(v, str) and len(v) > 12]
    if strings:
        notes.append(f"{len(strings)} literal text(s) came from this run (e.g. {strings[0][:40]!r}): "
                     "make them parameters of the task")

    contract = Contract(
        intent=intent or "recorded task",
        require=binder.require,
        effects=effects,
        ignore=tuple(sorted(noise)),
        scope=list(scope.values()),
        writes=[Write(path, method, count) for (method, path), count in sorted(writes.items())],
    )
    draft = Draft(contract, binder.notes + notes)
    draft.checks = self_check(contract, before, after, requests)
    draft.source = to_python(contract, draft.notes)
    return draft


def _identifier_like(name: str, value: Any, rows: Mapping[str, Record]) -> bool:
    """Values minted per record (message ids, uuids) cannot be declared up front."""

    if isinstance(value, str) and re.fullmatch(r"[<\[]?[0-9a-f-]{16,}[@>\]]?.*", value, re.I):
        return True
    return bool(re.search(r"(^|_)(uuid|guid|message_id|token|hash)$", name, re.I))


def _parent(before: Snapshot, fname: str, value: Any, own: str) -> Optional[Tuple[str, str]]:
    """A foreign key: the field is named after another collection (``item`` /
    ``item_id`` for ``items``) and holds one of its primary keys.  Matching on
    the value alone would turn ``user: 2`` into a link to record 2."""

    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value)
    stem = re.sub(r"(_id|_pk|id)$", "", fname, flags=re.I).lower()
    for collection, rows in before.items():
        if collection != own and text in rows and stem and stem in (_singular(collection).lower(), collection.lower()):
            return collection, text
    return None


def _children(before: Snapshot, after: Snapshot, parent: str) -> List[Tuple[str, str]]:
    """``(collection, field)`` pairs whose field is a foreign key to ``parent``:
    the frame must watch them too, or a stray child record would look foreign."""

    keys = set(before.get(parent, {})) | set(after.get(parent, {}))
    names = (_singular(parent).lower(), parent.lower())
    found = []
    for collection in sorted(set(before) | set(after)):
        if collection == parent:
            continue
        rows = list(before.get(collection, {}).values()) + list(after.get(collection, {}).values())
        fields = sorted({f for r in rows for f in r})
        for fname in fields:
            stem = re.sub(r"(_id|_pk|id)$", "", fname, flags=re.I).lower()
            if stem in names and any(str(r.get(fname)) in keys for r in rows if r.get(fname) is not None):
                found.append((collection, fname))
    return found


def self_check(contract: Contract, before: Snapshot, after: Snapshot,
               requests: Sequence[RecordedRequest]) -> Dict[str, bool]:
    fence = WriteFence("")
    fence.arm(contract.writes, contract.bindings(before))
    allowed = all(fence.decide(r.method, r.path)[0] for r in requests)
    return {
        "the recording changed business data": not diff(before, after, contract.ignore).empty,
        "preconditions resolve on the recording": not contract.check_preconditions(before),
        "contract verifies the recorded change": contract.verify(before, after).ok,
        "fence allows the recorded writes": allowed,
    }


def to_python(contract: Contract, notes: Sequence[str] = ()) -> str:
    """Source for a module defining ``contract()``; review before use."""

    refs = sorted({r.bind for r in contract.require if r.bind})

    def value(v: Any) -> str:
        return v.name if isinstance(v, Ref) else repr(v)

    def where(w: Mapping[str, Any]) -> str:
        return "{" + ", ".join(f"{k!r}: {value(v)}" for k, v in w.items()) + "}"

    lines = ['"""Contract drafted by `step-rl txn record` - review before use.', ""]
    lines += [f"* {n}" for n in notes] or ["(no notes)"]
    lines += ['"""', "", "from step_rl.txn import Contract, Created, Deleted, Exists, Ref, Scope, Updated, Write", "",
              "", "def contract() -> Contract:"]
    lines += [f"    {r} = Ref({r!r})" for r in refs]
    lines += ["    return Contract(", f"        intent={contract.intent!r},", "        require=["]
    lines += [f"            Exists({r.collection!r}, {where(r.where)}" + (f", count={r.count}" if r.count != 1 else "")
              + (f", bind={r.bind!r}" if r.bind else "") + ")," for r in contract.require]
    lines += ["        ],", "        effects=["]
    for e in contract.effects:
        if isinstance(e, Updated):
            lines.append(f"            Updated({e.collection!r}, {where(e.where)}, {where(e.set)}),")
        elif isinstance(e, Created):
            lines.append(f"            Created({e.collection!r}, {where(e.where)}"
                         + (f", count={e.count}" if e.count != 1 else "") + "),")
        else:
            lines.append(f"            Deleted({e.collection!r}, {where(e.where)}),")
    lines += ["        ],", f"        ignore={tuple(contract.ignore)!r},", "        scope=["]
    lines += [f"            Scope({s.collection!r}, {where(s.where)})," for s in contract.scope]
    lines += ["        ],", "        writes=["]
    lines += [f"            Write({w.path!r}, {w.method!r}" + (f", count={w.count}" if w.count != 1 else "") + "),"
              for w in contract.writes]
    lines += ["        ],", "    )", ""]
    return "\n".join(lines)
