"""Declarative, domain-free write contracts with frame conditions (AR036).

A contract says what a write must do *and*, implicitly, that nothing else may
change.  Verification diffs the before/after snapshots: every change must be
explained by a declared effect, otherwise it is collateral damage.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Sequence, Set, Tuple, Union

from .snapshot import Delta, Record, Snapshot, diff

Where = Mapping[str, Any]


@dataclass(frozen=True)
class Ref:
    """Placeholder for the primary key an ``Exists(bind=...)`` resolved on the backend."""

    name: str


def _bind(where: Where, bindings: Mapping[str, str]) -> Dict[str, Any]:
    resolved = {}
    for key, value in where.items():
        if isinstance(value, Ref):
            # An unresolved reference matches nothing rather than everything.
            value = bindings.get(value.name, object())
        resolved[key] = value
    return resolved


def matches(record: Record, where: Where) -> bool:
    for name, expected in where.items():
        value = record.get(name)
        if callable(expected):
            if not expected(value):
                return False
        elif value != expected:
            return False
    return True


def select(snapshot: Snapshot, collection: str, where: Where) -> List[str]:
    rows = snapshot.get(collection, {})
    return sorted(pk for pk, record in rows.items() if matches(record, where))


@dataclass(frozen=True)
class Exists:
    """Precondition: exactly ``count`` records match - otherwise do nothing."""

    collection: str
    where: Where
    count: int = 1
    bind: str = ""


@dataclass(frozen=True)
class Created:
    collection: str
    where: Where = field(default_factory=dict)
    count: int = 1


@dataclass(frozen=True)
class Updated:
    collection: str
    where: Where
    set: Mapping[str, Any]
    count: int = 1


@dataclass(frozen=True)
class Deleted:
    collection: str
    where: Where
    count: int = 1


Effect = Union[Created, Updated, Deleted]


@dataclass(frozen=True)
class Write:
    """A mutating request the executor may send: ``path`` is a template over the
    bindings (``/items/{item}/update/``) and may be used ``count`` times."""

    path: str
    method: str = "POST"
    count: int = 1


@dataclass(frozen=True)
class Scope:
    """Records the frame condition watches.  Changes elsewhere are *foreign*:
    reported, never treated as ours and never compensated (other writers exist)."""

    collection: str
    where: Where = field(default_factory=dict)


@dataclass(frozen=True)
class Violation:
    kind: str  # precondition · missing · collateral · duplicate
    collection: str
    pk: str = ""
    detail: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {"kind": self.kind, "collection": self.collection, "pk": self.pk, "detail": self.detail}


@dataclass
class Verdict:
    ok: bool
    satisfied: List[str]
    violations: List[Violation]
    delta: Delta
    foreign: Delta = field(default_factory=Delta)
    excess: Delta = field(default_factory=Delta)  # changes no effect explains (incl. duplicates)

    def kinds(self) -> Set[str]:
        return {v.kind for v in self.violations}


def _describe(effect: Effect) -> str:
    name = type(effect).__name__.lower()
    where = ",".join(
        f"{k}=${v.name}" if isinstance(v, Ref) else f"{k}={v}"
        for k, v in effect.where.items()
        if not callable(v)
    )
    extra = ""
    if isinstance(effect, Updated):
        extra = " set " + ",".join(f"{k}={v}" for k, v in effect.set.items())
    return f"{name} {effect.collection}[{where}]{extra}"


@dataclass
class Contract:
    intent: str
    require: Sequence[Exists] = ()
    effects: Sequence[Effect] = ()
    ignore: Sequence[str] = ()
    strict_frame: bool = True
    scope: Sequence[Scope] = ()  # empty: the whole snapshot is ours
    writes: Sequence[Write] = ()  # what a WriteFence lets through; empty: no fence

    def split(self, before: Snapshot, after: Snapshot) -> Tuple[Delta, Delta]:
        """``(watched, foreign)`` changes between two snapshots."""

        full = diff(before, after, self.ignore)
        if not self.scope:
            return full, Delta()
        bound = self.bindings(before)
        rules = [(s.collection, _bind(s.where, bound)) for s in self.scope]
        watched, foreign = Delta(), Delta()

        def mine(collection: str, pk: str) -> bool:
            records = [snap.get(collection, {}).get(pk) for snap in (before, after)]
            return any(c == collection and any(r is not None and matches(r, w) for r in records)
                       for c, w in rules)

        for kind, collection, pk, fields in full.changes():
            target = watched if mine(collection, pk) else foreign
            if kind == "updated":
                target.updated.setdefault(collection, {})[pk] = fields
            else:
                source = full.created if kind == "created" else full.deleted
                getattr(target, kind).setdefault(collection, {})[pk] = source[collection][pk]
        return watched, foreign

    def check_preconditions(self, before: Snapshot) -> List[Violation]:
        violations = []
        for rule in self.require:
            found = select(before, rule.collection, _bind(rule.where, self.bindings(before)))
            if len(found) != rule.count:
                violations.append(
                    Violation("precondition", rule.collection, ",".join(found),
                              f"expected {rule.count} match(es), found {len(found)}")
                )
        return violations

    def bindings(self, before: Snapshot) -> Dict[str, str]:
        bound: Dict[str, str] = {}
        for rule in self.require:
            found = select(before, rule.collection, _bind(rule.where, bound))
            if rule.bind and len(found) == 1:
                bound[rule.bind] = found[0]
        return bound

    def verify(self, before: Snapshot, after: Snapshot) -> Verdict:
        delta, foreign = self.split(before, after)
        bound = self.bindings(before)
        satisfied: List[str] = []
        violations: List[Violation] = []
        explained_fields: Set[Tuple[str, str, str]] = set()
        explained_rows: Set[Tuple[str, str, str]] = set()
        duplicates: Set[Tuple[str, str]] = set()

        for effect in self.effects:
            label = _describe(effect)
            where = _bind(effect.where, bound)
            if isinstance(effect, Created):
                new_rows = delta.created.get(effect.collection, {})
                hits = sorted(pk for pk, record in new_rows.items() if matches(record, where))
                for pk in hits[: effect.count]:
                    explained_rows.add(("created", effect.collection, pk))
                if len(hits) < effect.count:
                    violations.append(Violation("missing", effect.collection, "",
                                                f"{label}: created {len(hits)} of {effect.count}"))
                    continue
                if len(hits) > effect.count and self.strict_frame:
                    for pk in hits[effect.count:]:
                        explained_rows.add(("created", effect.collection, pk))
                        duplicates.add((effect.collection, pk))
                        violations.append(Violation("duplicate", effect.collection, pk,
                                                    f"{label}: {len(hits)} created, {effect.count} expected"))
                    continue
                satisfied.append(label)
                continue

            targets = select(before, effect.collection, where)
            if len(targets) != effect.count:
                violations.append(Violation("missing", effect.collection, ",".join(targets),
                                            f"{label}: target resolves to {len(targets)} record(s)"))
                continue
            after_rows = after.get(effect.collection, {})
            if isinstance(effect, Deleted):
                for pk in targets:
                    explained_rows.add(("deleted", effect.collection, pk))
                gone = [pk for pk in targets if pk not in after_rows]
                if len(gone) == len(targets):
                    satisfied.append(label)
                else:
                    violations.append(Violation("missing", effect.collection, ",".join(targets),
                                                f"{label}: still present"))
                continue

            wrong = []
            for pk in targets:
                for name in effect.set:
                    explained_fields.add((effect.collection, pk, name))
                record = after_rows.get(pk)
                if record is None or any(record.get(k) != v for k, v in effect.set.items()):
                    wrong.append(pk)
            if wrong:
                actual = {pk: {k: (after_rows.get(pk) or {}).get(k) for k in effect.set} for pk in wrong}
                violations.append(Violation("missing", effect.collection, ",".join(wrong),
                                            f"{label}: actual {actual}"))
            else:
                satisfied.append(label)

        excess = Delta()
        if self.strict_frame:
            violations.extend(self._collateral(delta, explained_rows, explained_fields))
            excess = self._excess(delta, explained_rows, explained_fields, duplicates)
        return Verdict(ok=not violations, satisfied=satisfied, violations=violations, delta=delta,
                       foreign=foreign, excess=excess)

    @staticmethod
    def _excess(delta: Delta, rows: Set[Tuple[str, str, str]], fields: Set[Tuple[str, str, str]],
                duplicates: Set[Tuple[str, str]]) -> Delta:
        excess = Delta()
        for kind, collection, pk, changed in delta.changes():
            if kind in ("created", "deleted"):
                if (kind, collection, pk) not in rows or (collection, pk) in duplicates:
                    source = delta.created if kind == "created" else delta.deleted
                    getattr(excess, kind).setdefault(collection, {})[pk] = source[collection][pk]
                continue
            extra = {name: change for name, change in changed.items() if (collection, pk, name) not in fields}
            if extra:
                excess.updated.setdefault(collection, {})[pk] = extra
        return excess

    @staticmethod
    def _collateral(delta: Delta, rows: Set[Tuple[str, str, str]],
                    fields: Set[Tuple[str, str, str]]) -> List[Violation]:
        found = []
        for kind, collection, pk, changed in delta.changes():
            if kind in ("created", "deleted"):
                if (kind, collection, pk) not in rows:
                    found.append(Violation("collateral", collection, pk, f"unexpected {kind} record"))
                continue
            for name, (old, new) in sorted(changed.items()):
                if (collection, pk, name) not in fields:
                    found.append(Violation("collateral", collection, pk, f"{name}: {old!r} -> {new!r}"))
        return found


Predicate = Callable[[Any], bool]


def one_of(*values: Any) -> Predicate:
    allowed = set(values)
    return lambda value: value in allowed
