"""Verified browser transactions: any executor, one contract, real state (AR036).

``run_transaction`` wraps an executor that only knows how to *do* something
(an LLM agent, an RPA replay, a script, a Step-RL skill).  The shell decides
whether it actually happened, whether anything else changed, and how to undo
it - all from the system of record, never from the page.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from .audit import AuditLog
from .contract import Contract, Verdict, Violation
from .fence import WriteFence
from .snapshot import Delta, Snapshot, digest

ReadState = Callable[[], Awaitable[Snapshot]]
# Restores ``delta`` towards the given snapshot.  It may return notes on effects
# that cannot be taken back (a sent e-mail); any note escalates the transaction.
Compensator = Callable[[Delta, Snapshot], Awaitable[Optional[List[str]]]]


class Outcome(str, Enum):
    COMMITTED = "committed"      # contract satisfied, nothing else changed
    REFUSED = "refused"          # precondition failed, executor never ran
    NO_EFFECT = "no_effect"      # contract unmet, state untouched
    COMPENSATED = "compensated"  # contract violated, every change undone and verified
    REPAIRED = "repaired"        # effects met; only the collateral was reverted, then verified
    ESCALATED = "escalated"      # violated and could not be restored: a human must look


SUCCESS = (Outcome.COMMITTED, Outcome.REPAIRED)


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
        return {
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


@dataclass
class Settle:
    """How long to wait for a write to become visible in the system of record."""

    timeout: float = 2.0
    interval: float = 0.15


async def _settle(read: ReadState, contract: Contract, before: Snapshot,
                  settle: Settle) -> tuple[Snapshot, Verdict, int]:
    deadline = time.monotonic() + settle.timeout
    polls = 0
    previous: Optional[Snapshot] = None
    while True:
        after = await read()
        polls += 1
        verdict = contract.verify(before, after)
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


async def _watch(read: ReadState, history: List[Tuple[float, Snapshot]], interval: float,
                 stop: asyncio.Event) -> None:
    """Keep reading the system of record while the executor works.  Each entry is
    stamped when its read *finished*, so it certainly predates anything sent later."""

    while not stop.is_set():
        snapshot = await read()
        if not history or history[-1][1] != snapshot:
            history.append((time.monotonic(), snapshot))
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
                   read_state: ReadState, fence: Optional[WriteFence],
                   watch: Optional[float]) -> Tuple[Claim, List[Tuple[float, Snapshot]]]:
    history: List[Tuple[float, Snapshot]] = []
    stop = asyncio.Event()
    watcher = asyncio.create_task(_watch(read_state, history, watch, stop)) if watch else None
    if fence is not None:
        fence.arm(contract.writes, bindings)
    try:
        claim = await executor(dict(bindings))
    except Exception as exc:  # the executor's failure is evidence, not a verdict
        claim = Claim(False, f"{type(exc).__name__}: {exc}")
    finally:
        if fence is not None:
            fence.disarm()
        stop.set()
        if watcher is not None:
            await watcher
    return claim, history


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
) -> TxnResult:
    """``fence`` blocks undeclared and repeated writes before they happen;
    ``watch`` (seconds) polls state during execution so concurrent edits are
    attributed to their author; ``repair`` reverts only the collateral when every
    declared effect landed, instead of undoing the whole write."""

    started = time.perf_counter()
    before = await read_state()
    refusal = contract.check_preconditions(before)
    bindings = contract.bindings(before)
    attempts: List[Attempt] = []
    current = anchor = before
    outcome = Outcome.REFUSED

    if not refusal:
        for number in range(1, max_attempts + 1):
            claim, history = await _execute(executor, bindings, contract, read_state, fence, watch)
            base = _baseline(anchor, history, fence)
            current, verdict, polls = await _settle(read_state, contract, base, settle)
            concurrent, _ = contract.split(before, base) if base is not before else (Delta(), None)
            attempt = Attempt(claim, verdict.ok, _violations(verdict.violations),
                              verdict.delta.summary(), polls,
                              foreign={} if verdict.foreign.empty else verdict.foreign.summary(),
                              concurrent={} if concurrent.empty else concurrent.summary(),
                              fence=[e.to_dict() for e in fence.events] if fence else [])
            attempts.append(attempt)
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
                notes: List[str] = []
                try:
                    notes = list(await compensator(verdict.excess if targeted else delta, base) or [])
                except Exception as exc:
                    attempt.residual = {"compensator_error": f"{type(exc).__name__}: {exc}"}
                current = await read_state()
                if targeted:
                    recheck = contract.verify(base, current)
                    attempt.compensated = recheck.ok
                    residual = Delta() if recheck.ok else recheck.excess
                else:
                    residual, _foreign = contract.split(base, current)
                    attempt.compensated = residual.empty
                if notes:
                    attempt.residual = {**attempt.residual, "irreversible": notes}
                if not residual.empty or notes:
                    if not residual.empty:
                        attempt.residual = {**attempt.residual, **residual.summary()}
                    attempt.compensated = False
                    outcome = Outcome.ESCALATED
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
    )
    if audit is not None:
        audit.append(result.to_dict())
    return result
