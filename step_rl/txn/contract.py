"""Declarative, domain-free write contracts with frame conditions (AR036).

A contract says what a write must do *and*, implicitly, that nothing else may
change.  Verification diffs the before/after snapshots: every change must be
explained by a declared effect, otherwise it is collateral damage.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple, Union

from .snapshot import Delta, Record, Snapshot, diff

Where = Mapping[str, Any]


@dataclass(frozen=True)
class Ref:
    """Placeholder for the primary key an ``Exists(bind=...)`` resolved on the backend."""

    name: str


class Key(str):
    """A resolved :class:`Ref`.  Snapshot keys are text, but systems report
    foreign keys as numbers (``"parent": 3``) as often as text, so a key equals
    any value with the same text form."""

    def __eq__(self, other: object) -> bool:
        return other is not None and not isinstance(other, bool) and str.__eq__(self, str(other))

    __hash__ = str.__hash__


_UNBOUND = object()  # an unresolved reference matches nothing rather than everything


def _bind(where: Where, bindings: Mapping[str, str]) -> Dict[str, Any]:
    resolved = {}
    for key, value in where.items():
        if isinstance(value, Ref):
            value = Key(bindings[value.name]) if value.name in bindings else _UNBOUND
        resolved[key] = value
    return resolved


def _equal(value: Any, expected: Any) -> bool:
    if isinstance(expected, Key):
        return expected == value
    return value == expected


def matches(record: Record, where: Where) -> bool:
    for name, expected in where.items():
        value = record.get(name)
        if callable(expected):
            if not expected(value):
                return False
        elif not _equal(value, expected):
            return False
    return True


def _show(value: Any) -> str:
    return f"{value!r} ({type(value).__name__})"


def mismatches(record: Record, where: Where) -> List[str]:
    """Why ``record`` does not match ``where``, one line per field.  A value
    with the right text but the wrong type is called out: it is the classic
    silent miss (``'3'`` from a form against ``3`` from an API)."""

    reasons = []
    for name, expected in where.items():
        value = record.get(name)
        if callable(expected):
            if not expected(value):
                reasons.append(f"{name}: {value!r} fails the predicate")
        elif expected is _UNBOUND:
            reasons.append(f"{name}: reference is unbound")
        elif not _equal(value, expected):
            hint = ""
            if value is not None and str(value) == str(expected) and type(value) is not type(expected):
                hint = " - same text, different type: declare the value as the system reports it"
            reasons.append(f"{name}: expected {_show(expected)}, got {_show(value)}{hint}")
    return reasons


def closest(rows: Mapping[str, Record], where: Where, limit: int = 3) -> List[Tuple[str, List[str]]]:
    """Records that miss ``where`` by the fewest fields (at most half of them)."""

    scored = []
    for pk, record in rows.items():
        reasons = mismatches(record, where)
        if reasons and len(reasons) * 2 <= max(1, len(where)):
            scored.append((len(reasons), pk, reasons))
    scored.sort(key=lambda item: (item[0], item[1]))
    return [(pk, reasons) for _n, pk, reasons in scored[:limit]]


def _near_miss(rows: Mapping[str, Record], where: Where) -> str:
    found = closest(rows, where, limit=2)
    if not found:
        return ""
    return "; closest: " + " | ".join(f"{pk} ({', '.join(reasons)})" for pk, reasons in found)


def select(snapshot: Snapshot, collection: str, where: Where, pk: str = "") -> List[str]:
    rows = snapshot.get(collection, {})
    return sorted(key for key, record in rows.items() if (not pk or key == pk) and matches(record, where))


@dataclass(frozen=True)
class Exists:
    """Precondition: exactly ``count`` records match - otherwise do nothing.
    ``pk`` pins the match to one record (a human's disambiguation choice)."""

    collection: str
    where: Where
    count: int = 1
    bind: str = ""
    pk: str = ""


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

    def pinned(self, choices: Mapping[str, str]) -> "Contract":
        """The same contract with ``bind -> pk`` choices fixed on its preconditions."""

        require = [replace(rule, pk=str(choices[rule.bind])) if rule.bind in choices else rule
                   for rule in self.require]
        return replace(self, require=require)

    def split(self, before: Snapshot, after: Snapshot,
              bindings: Optional[Mapping[str, str]] = None) -> Tuple[Delta, Delta]:
        """``(watched, foreign)`` changes between two snapshots."""

        full = diff(before, after, self.ignore)
        if not self.scope:
            return full, Delta()
        bound = self.bindings(before) if bindings is None else bindings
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
        bound = self.bindings(before)
        for rule in self.require:
            where = _bind(rule.where, bound)
            found = select(before, rule.collection, where, rule.pk)
            if len(found) != rule.count:
                hint = _near_miss(before.get(rule.collection, {}), where) if not found else ""
                violations.append(
                    Violation("precondition", rule.collection, ",".join(found),
                              f"expected {rule.count} match(es), found {len(found)}{hint}")
                )
        return violations

    def bindings(self, before: Snapshot) -> Dict[str, str]:
        bound: Dict[str, str] = {}
        for rule in self.require:
            found = select(before, rule.collection, _bind(rule.where, bound), rule.pk)
            if rule.bind and len(found) == 1:
                bound[rule.bind] = found[0]
        return bound

    def verify(self, before: Snapshot, after: Snapshot,
               bindings: Optional[Mapping[str, str]] = None) -> Verdict:
        """``bindings`` default to resolving the preconditions on ``before``; pass
        the ones the transaction resolved when ``before`` is a scoped read."""

        bound = self.bindings(before) if bindings is None else dict(bindings)
        delta, foreign = self.split(before, after, bound)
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
                    hint = _near_miss(new_rows, where) if new_rows else ""
                    violations.append(Violation("missing", effect.collection, "",
                                                f"{label}: created {len(hits)} of {effect.count}{hint}"))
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
            want = _bind(effect.set, bound)
            for pk in targets:
                for name in effect.set:
                    explained_fields.add((effect.collection, pk, name))
                record = after_rows.get(pk)
                if record is None or not matches(record, want):
                    wrong.append(pk)
            if wrong:
                actual = {pk: {k: (after_rows.get(pk) or {}).get(k) for k in effect.set} for pk in wrong}
                hints = [r for pk in wrong if pk in after_rows for r in mismatches(after_rows[pk], want)
                         if "different type" in r]
                violations.append(Violation("missing", effect.collection, ",".join(wrong),
                                            f"{label}: actual {actual}" + (f"; {hints[0]}" if hints else "")))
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
