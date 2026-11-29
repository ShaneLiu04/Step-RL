"""Verified browser transactions: any executor, one contract, real state (AR036).

``run_transaction`` wraps an executor that only knows how to *do* something
(an LLM agent, an RPA replay, a script, a Step-RL skill).  The shell decides
whether it actually happened, whether anything else changed, and how to undo
it - all from the system of record, never from the page.

AR038: reads carry a :class:`~.plan.ReadPlan` so readers can fetch only the
bound scope; ``on_event`` streams every step (reads, fence decisions, state
changes seen while the executor works, verdicts, compensation) to a live
inspector; and a stop - ``ESCALATED`` or ``REFUSED`` - comes with a
:class:`~.handoff.HandoffBundle` a human can act on, including picking the
right record when the target was ambiguous.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from .audit import AuditLog
from .contract import Contract, Verdict, Violation
from .fence import FenceEvent, WriteFence
from .handoff import Handoff, HandoffBundle, build_bundle, describe_changes
from .plan import RESOLVE, SETTLE, VERIFY, WATCH, ReadPlan, accepts_plan, plan_for, planned
from .snapshot import Delta, Snapshot, diff, digest

# ``read_state()`` or ``read_state(plan)``; see ``txn.plan``.
ReadState = Callable[..., Awaitable[Snapshot]]
# Restores ``delta`` towards the given snapshot.  It may return notes on effects
# that cannot be taken back (a sent e-mail); any note escalates the transaction.
Compensator = Callable[[Delta, Snapshot], Awaitable[Optional[List[str]]]]
EventSink = Callable[[Dict[str, Any]], Any]


class Outcome(str, Enum):
    COMMITTED = "committed"      # contract satisfied, nothing else changed
    REFUSED = "refused"          # precondition failed, executor never ran
    NO_EFFECT = "no_effect"      # contract unmet, state untouched
    COMPENSATED = "compensated"  # contract violated, every change undone and verified
    REPAIRED = "repaired"        # effects met; only the collateral was reverted, then verified
    ESCALATED = "escalated"      # violated and could not be restored: a human must look


SUCCESS = (Outcome.COMMITTED, Outcome.REPAIRED)
HANDOFF = (Outcome.ESCALATED, Outcome.REFUSED)


@dataclass
class Claim:
    """What the executor *says* happened - never trusted on its own."""

    success: bool
    detail: str = ""
    actions: int = 0


Executor = Callable[[Dict[str, str]], Awaitable[Claim]]


@dataclass
class Attempt:
    claim: Claim
    verdict_ok: bool
    violations: List[Dict[str, str]]
    delta: Dict[str, Any]
    polls: int
    compensated: Optional[bool] = None
    residual: Dict[str, Any] = field(default_factory=dict)
    foreign: Dict[str, Any] = field(default_factory=dict)
    concurrent: Dict[str, Any] = field(default_factory=dict)  # watched changes seen before our first write
    fence: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class TxnResult:
    intent: str
    outcome: Outcome
    bindings: Dict[str, str]
    attempts: List[Attempt]
    before_digest: str
    after_digest: str
    seconds: float
    refusal: List[Dict[str, str]] = field(default_factory=list)
    handoff: Optional[HandoffBundle] = None
    chosen: Dict[str, str] = field(default_factory=dict)  # a human's disambiguation

    @property
    def claimed_success(self) -> bool:
        return bool(self.attempts) and self.attempts[-1].claim.success

    @property
    def claim_mismatch(self) -> bool:
        """The executor's own report disagrees with the verified outcome."""

        return bool(self.attempts) and self.claimed_success != self.succeeded

    @property
    def succeeded(self) -> bool:
        return self.outcome in SUCCESS

    def to_dict(self) -> Dict[str, Any]:
        body = {
            "intent": self.intent,
            "outcome": self.outcome.value,
            "bindings": self.bindings,
            "claimed_success": self.claimed_success,
            "claim_mismatch": self.claim_mismatch,
            "refusal": self.refusal,
            "attempts": [
                {
                    "claim": {"success": a.claim.success, "detail": a.claim.detail, "actions": a.claim.actions},
                    "verdict_ok": a.verdict_ok,
                    "violations": a.violations,
                    "delta": a.delta,
                    "polls": a.polls,
                    "compensated": a.compensated,
                    "residual": a.residual,
                    "foreign": a.foreign,
                    "concurrent": a.concurrent,
                    "fence": a.fence,
                }
                for a in self.attempts
            ],
            "before": self.before_digest,
            "after": self.after_digest,
            "seconds": round(self.seconds, 3),
        }
        if self.chosen:
            body["chosen"] = self.chosen
        if self.handoff is not None:
            body["handoff"] = self.handoff.to_dict()
        return body


@dataclass
class Settle:
    """How long to wait for a write to become visible in the system of record."""

    timeout: float = 2.0
    interval: float = 0.15


class _Events:
    """Fan events out to the inspector; a broken sink never breaks a transaction."""

    def __init__(self, sink: Optional[EventSink]) -> None:
        self.sink = sink
        self.started = time.perf_counter()

    def __call__(self, kind: str, **data: Any) -> None:
        if self.sink is None:
            return
        event = {"type": kind, "t": round(time.perf_counter() - self.started, 3), **data}
        try:
            outcome = self.sink(event)
            if inspect.isawaitable(outcome):
                asyncio.ensure_future(outcome)
        except Exception:
            pass


def _count(snapshot: Snapshot) -> Dict[str, int]:
    return {c: len(rows) for c, rows in snapshot.items()}


Read = Callable[[], Awaitable[Snapshot]]


async def _settle(read: Read, contract: Contract, before: Snapshot, bindings: Dict[str, str],
                  settle: Settle) -> Tuple[Snapshot, Verdict, int]:
    deadline = time.monotonic() + settle.timeout
    polls = 0
    previous: Optional[Snapshot] = None
    while True:
        after = await read()
        polls += 1
        verdict = contract.verify(before, after, bindings)
        if verdict.ok or time.monotonic() >= deadline:
            return after, verdict, polls
        # Waiting cannot undo damage that has already settled; only a missing
        # effect may still be on its way (slow commit).
        if after == previous and verdict.kinds() & {"collateral", "duplicate"}:
            return after, verdict, polls
        previous = after
        await asyncio.sleep(settle.interval)


def _violations(items: List[Violation]) -> List[Dict[str, str]]:
    return [v.to_dict() for v in items]


async def _watch(read: Read, history: List[Tuple[float, Snapshot]], interval: float,
                 stop: asyncio.Event, emit: _Events, ignore: Tuple[str, ...]) -> None:
    """Keep reading the system of record while the executor works.  Each entry is
    stamped when its read *finished*, so it certainly predates anything sent later."""

    while not stop.is_set():
        snapshot = await read()
        if not history or history[-1][1] != snapshot:
            if history:
                change = diff(history[-1][1], snapshot, ignore)
                if not change.empty:
                    emit("state", phase=WATCH, delta=change.summary())
            # perf_counter, like the fence: time.monotonic ticks every 15.6 ms on Windows, so a
            # snapshot taken *before* the first write could tie with it and be dropped from the baseline
            history.append((time.perf_counter(), snapshot))
        try:
            await asyncio.wait_for(stop.wait(), interval)
        except asyncio.TimeoutError:
            pass


def _baseline(anchor: Snapshot, history: List[Tuple[float, Snapshot]],
              fence: Optional[WriteFence]) -> Snapshot:
    """The last state observed before the executor's first write left the browser.
    Anything that changed before then was somebody else's doing - a colleague's
    edit our stale form may later overwrite - so verification starts there."""

    if fence is None:
        return anchor
    first = fence.first_write
    base = anchor
    for stamp, snapshot in history:
        if first is None or stamp < first:
            base = snapshot
    return base


async def _execute(executor: Executor, bindings: Dict[str, str], contract: Contract,
                   read: Read, fence: Optional[WriteFence], watch: Optional[float],
                   emit: _Events) -> Tuple[Claim, List[Tuple[float, Snapshot]]]:
    history: List[Tuple[float, Snapshot]] = []
    stop = asyncio.Event()
    watcher = (asyncio.create_task(_watch(read, history, watch, stop, emit, tuple(contract.ignore)))
               if watch else None)

    def on_fence(event: FenceEvent) -> None:
        emit("fence", **event.to_dict())

    if fence is not None:
        fence.arm(contract.writes, bindings)
        fence.listeners.append(on_fence)
        emit("fence_armed", allowance=fence.allowance)
    try:
        claim = await executor(dict(bindings))
    except Exception as exc:  # the executor's failure is evidence, not a verdict
        claim = Claim(False, f"{type(exc).__name__}: {exc}")
    finally:
        if fence is not None:
            fence.disarm()
            if on_fence in fence.listeners:
                fence.listeners.remove(on_fence)
        stop.set()
        if watcher is not None:
            await watcher
    return claim, history


async def _resolve(contract: Contract, read: Callable[[ReadPlan], Awaitable[Snapshot]], emit: _Events,
                   handoff: Optional[Handoff]) -> Tuple[Contract, Snapshot, List[Violation], Dict[str, str]]:
    """Read, check preconditions, and let a human pick when the target is ambiguous."""

    resolved = await read(plan_for(contract, RESOLVE))
    emit("read", phase=RESOLVE, digest=digest(resolved), records=_count(resolved))
    refusal = contract.check_preconditions(resolved)
    chosen: Dict[str, str] = {}
    if refusal and handoff is not None and handoff.disambiguate is not None:
        bundle = build_bundle(outcome=Outcome.REFUSED.value, contract=contract, bindings=contract.bindings(resolved),
                              resolved=resolved, verdict=None, refusal=_violations(refusal), attempts=[], h=handoff)
        if any(c.bind and not c.why for c in bundle.candidates):
            emit("choice_needed", handoff=bundle.to_dict())
            choice = await handoff.disambiguate(bundle)
            if choice:
                chosen = {str(k): str(v) for k, v in choice.items()}
                contract = contract.pinned(chosen)
                refusal = contract.check_preconditions(resolved)
                emit("chosen", choices=chosen, ok=not refusal)
    return contract, resolved, refusal, chosen


async def run_transaction(
    contract: Contract,
    executor: Executor,
    read_state: ReadState,
    *,
    compensator: Optional[Compensator] = None,
    settle: Settle = Settle(),
    max_attempts: int = 1,
    audit: Optional[AuditLog] = None,
    fence: Optional[WriteFence] = None,
    watch: Optional[float] = None,
    repair: bool = False,
    on_event: Optional[EventSink] = None,
    handoff: Optional[Handoff] = None,
) -> TxnResult:
    """``fence`` blocks undeclared and repeated writes before they happen;
    ``watch`` (seconds) polls state during execution so concurrent edits are
    attributed to their author; ``repair`` reverts only the collateral when every
    declared effect landed, instead of undoing the whole write.  Without a
    ``compensator`` a violation escalates (level-1 integration: contract +
    fence only).  ``on_event`` receives every step as a dict; ``handoff``
    configures the bundle a human gets on ``ESCALATED`` / ``REFUSED``."""

    emit = _Events(on_event)
    started = time.perf_counter()
    read = planned(read_state)
    pushdown = accepts_plan(read_state)
    emit("start", intent=contract.intent, pushdown=pushdown, fence=fence is not None,
         watch=watch, compensator=compensator is not None, repair=repair)
    contract, resolved, refusal, chosen = await _resolve(contract, read, emit, handoff)
    bindings = contract.bindings(resolved)
    emit("preconditions", ok=not refusal, bindings=bindings, refusal=_violations(refusal))
    before = resolved
    if not refusal and pushdown and contract.scope:
        # Verify scoped against scoped: a full ``before`` against a scoped
        # ``after`` would make everything outside the scope look deleted.
        before = await read(plan_for(contract, VERIFY, bindings))
        emit("read", phase=VERIFY, digest=digest(before), records=_count(before))

    def reader(phase: str) -> Read:
        plan = plan_for(contract, phase, bindings)
        return lambda: read(plan)

    attempts: List[Attempt] = []
    current = anchor = before
    outcome = Outcome.REFUSED
    verdict: Optional[Verdict] = None

    if not refusal:
        for number in range(1, max_attempts + 1):
            emit("execute", attempt=number)
            claim, history = await _execute(executor, bindings, contract, reader(WATCH), fence, watch, emit)
            emit("claim", success=claim.success, detail=claim.detail, actions=claim.actions)
            base = _baseline(anchor, history, fence)
            current, verdict, polls = await _settle(reader(SETTLE), contract, base, bindings, settle)
            concurrent, _ = contract.split(before, base, bindings) if base is not before else (Delta(), None)
            attempt = Attempt(claim, verdict.ok, _violations(verdict.violations),
                              verdict.delta.summary(), polls,
                              foreign={} if verdict.foreign.empty else verdict.foreign.summary(),
                              concurrent={} if concurrent.empty else concurrent.summary(),
                              fence=[e.to_dict() for e in fence.events] if fence else [])
            attempts.append(attempt)
            emit("verdict", attempt=number, ok=verdict.ok, polls=polls, satisfied=verdict.satisfied,
                 violations=attempt.violations, delta=attempt.delta,
                 excess={} if verdict.excess.empty else verdict.excess.summary(),
                 foreign=attempt.foreign, concurrent=attempt.concurrent,
                 changes=[c.__dict__ for c in describe_changes(verdict, handoff or Handoff(), attempt.concurrent)])
            if verdict.ok:
                outcome = Outcome.COMMITTED
                break
            delta = verdict.delta
            if delta.empty:
                outcome = Outcome.NO_EFFECT
            elif compensator is None:
                outcome = Outcome.ESCALATED
                break
            else:
                targeted = repair and "missing" not in verdict.kinds() and not verdict.excess.empty
                emit("compensate", targeted=targeted,
                     delta=(verdict.excess if targeted else delta).summary())
                notes: List[str] = []
                try:
                    notes = list(await compensator(verdict.excess if targeted else delta, base) or [])
                except Exception as exc:
                    attempt.residual = {"compensator_error": f"{type(exc).__name__}: {exc}"}
                current = await reader(VERIFY)()
                if targeted:
                    recheck = contract.verify(base, current, bindings)
                    attempt.compensated = recheck.ok
                    residual = Delta() if recheck.ok else recheck.excess
                else:
                    residual, _foreign = contract.split(base, current, bindings)
                    attempt.compensated = residual.empty
                if notes:
                    attempt.residual = {**attempt.residual, "irreversible": notes}
                if not residual.empty or notes:
                    if not residual.empty:
                        attempt.residual = {**attempt.residual, **residual.summary()}
                    attempt.compensated = False
                    outcome = Outcome.ESCALATED
                emit("compensated", ok=bool(attempt.compensated), residual=attempt.residual, notes=notes)
                if outcome is Outcome.ESCALATED:
                    verdict = contract.verify(base, current, bindings)
                    break
                if targeted:
                    outcome = Outcome.REPAIRED
                    break
                outcome = Outcome.COMPENSATED
                anchor = base
            if number == max_attempts:
                break

    result = TxnResult(
        intent=contract.intent,
        outcome=outcome,
        bindings=bindings,
        attempts=attempts,
        before_digest=digest(before),
        after_digest=digest(current),
        seconds=time.perf_counter() - started,
        refusal=_violations(refusal),
        chosen=chosen,
    )
    if outcome in HANDOFF:
        h = handoff or Handoff()
        evidence: Dict[str, str] = {}
        if h.capture is not None:
            try:
                evidence = dict(await h.capture(outcome.value) or {})
            except Exception as exc:
                evidence = {"capture_error": f"{type(exc).__name__}: {exc}"}
        result.handoff = build_bundle(outcome=outcome.value, contract=contract, bindings=bindings,
                                      resolved=resolved, verdict=verdict, refusal=result.refusal,
                                      attempts=attempts, h=h, evidence=evidence)
        emit("handoff", handoff=result.handoff.to_dict())
    emit("outcome", outcome=outcome.value, seconds=round(result.seconds, 3), bindings=bindings,
         before=result.before_digest, after=result.after_digest)
    if audit is not None:
        audit.append(result.to_dict())
    return result
