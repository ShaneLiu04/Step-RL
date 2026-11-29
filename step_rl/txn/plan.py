"""Read plans: tell the read channel what the shell needs to see (AR038).

Without a plan every read is a full export - fine for a demo, a non-starter
for a system with a million records watched four times a second.  A reader
that accepts a :class:`ReadPlan` can push the contract's scope down to the
source (``GET /api/items/7/``, ``WHERE parent_id = 7``):

* ``phase == "resolve"`` - preconditions are not bound yet; the read must
  contain every record that could match ``require`` (``plan.require``);
* any other phase - the read may be limited to the bound scope
  (``plan.scope``); records outside it are by definition not ours.

Readers that take no argument keep working: they are called as before and
the shell trims nothing.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional, Set, Tuple

from .contract import _UNBOUND, Contract, Key, Ref, _bind, matches
from .snapshot import Snapshot

RESOLVE, WATCH, SETTLE, VERIFY = "resolve", "watch", "settle", "verify"

Rule = Tuple[str, Dict[str, Any]]


@dataclass(frozen=True)
class ReadPlan:
    phase: str
    bindings: Mapping[str, str] = field(default_factory=dict)
    scope: Tuple[Rule, ...] = ()
    require: Tuple[Rule, ...] = ()

    @property
    def scoped(self) -> bool:
        """The read may be limited to ``scope``."""

        return self.phase != RESOLVE and bool(self.scope)

    def rules(self) -> Tuple[Rule, ...]:
        return self.scope if self.scoped else self.require

    def collections(self) -> Set[str]:
        """Collections the shell needs; with an unscoped plan, ``set()`` means all."""

        return {c for c, _w in self.rules()} if self.scoped else set()

    def equals(self, collection: str) -> List[Dict[str, Any]]:
        """Plain equality constraints per rule on ``collection`` (predicates and
        unbound references dropped) - what a reader turns into filters."""

        out = []
        for name, where in self.rules():
            if name == collection:
                out.append({k: str(v) if isinstance(v, Key) else v for k, v in where.items()
                            if not callable(v) and not isinstance(v, Ref) and v is not _UNBOUND})
        return out

    def pinned(self, collection: str, name: str) -> Optional[Set[str]]:
        """Values of ``name`` that every rule on ``collection`` fixes, as text, or
        ``None`` when some rule leaves it open (the reader must fall back)."""

        values: Set[str] = set()
        rules = [where for c, where in self.rules() if c == collection]
        if not rules:
            return set() if self.scoped else None
        for where in rules:
            value = where.get(name)
            if value is None or callable(value) or value is _UNBOUND:
                return None
            values.add(str(value))
        return values

    def wants(self, collection: str, record: Mapping[str, Any]) -> bool:
        if not self.scoped:
            return True
        return any(c == collection and matches(record, where) for c, where in self.scope)

    def trim(self, snapshot: Snapshot) -> Snapshot:
        """The part of a full snapshot this plan asks for."""

        if not self.scoped:
            return snapshot
        wanted = self.collections()
        return {c: {pk: r for pk, r in rows.items() if self.wants(c, r)}
                for c, rows in snapshot.items() if c in wanted}

    def to_dict(self) -> Dict[str, Any]:
        def show(rules: Tuple[Rule, ...]) -> List[Dict[str, Any]]:
            return [{"collection": c, "where": {k: (str(v) if not callable(v) else "<predicate>")
                                                 for k, v in w.items()}} for c, w in rules]
        return {"phase": self.phase, "bindings": dict(self.bindings), "scope": show(self.scope),
                "require": show(self.require)}


def plan_for(contract: Contract, phase: str, bindings: Optional[Mapping[str, str]] = None) -> ReadPlan:
    bound = dict(bindings or {})
    scope = tuple((s.collection, _bind(s.where, bound)) for s in contract.scope) if bound else ()
    require = tuple((r.collection, _bind(r.where, bound)) for r in contract.require)
    return ReadPlan(phase, bound, scope, require)


Reader = Callable[..., Awaitable[Snapshot]]


def accepts_plan(read: Reader) -> bool:
    try:
        params = list(inspect.signature(read).parameters.values())
    except (TypeError, ValueError):
        return False
    return any(p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD, p.VAR_POSITIONAL) for p in params)


def planned(read: Reader) -> Callable[[ReadPlan], Awaitable[Snapshot]]:
    """Adapt any reader to ``read(plan)``; plan-less readers ignore the plan."""

    if accepts_plan(read):
        return read

    async def call(_plan: ReadPlan) -> Snapshot:
        return await read()

    return call
