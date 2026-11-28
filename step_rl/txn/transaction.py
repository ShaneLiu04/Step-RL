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
from typing import Any, Awaitable, Callable, Dict, List, Optional

from .audit import AuditLog
from .contract import Contract, Verdict, Violation
from .snapshot import Delta, Snapshot, digest

ReadState = Callable[[], Awaitable[Snapshot]]
Compensator = Callable[[Delta, Snapshot], Awaitable[None]]


class Outcome(str, Enum):
    COMMITTED = "committed"      # contract satisfied, nothing else changed
    REFUSED = "refused"          # precondition failed, executor never ran
    NO_EFFECT = "no_effect"      # contract unmet, state untouched
    COMPENSATED = "compensated"  # contract violated, every change undone and verified
    ESCALATED = "escalated"      # violated and could not be restored: a human must look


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

        return bool(self.attempts) and self.claimed_success != (self.outcome is Outcome.COMMITTED)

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


async def run_transaction(
    contract: Contract,
    executor: Executor,
    read_state: ReadState,
    *,
    compensator: Optional[Compensator] = None,
    settle: Settle = Settle(),
    max_attempts: int = 1,
    audit: Optional[AuditLog] = None,
) -> TxnResult:
    started = time.perf_counter()
    before = await read_state()
    refusal = contract.check_preconditions(before)
    bindings = contract.bindings(before)
    attempts: List[Attempt] = []
    current = before
    outcome = Outcome.REFUSED

    if not refusal:
        for number in range(1, max_attempts + 1):
            try:
                claim = await executor(dict(bindings))
            except Exception as exc:  # the executor's failure is evidence, not a verdict
                claim = Claim(False, f"{type(exc).__name__}: {exc}")
            current, verdict, polls = await _settle(read_state, contract, before, settle)
            attempt = Attempt(claim, verdict.ok, _violations(verdict.violations),
                              verdict.delta.summary(), polls,
                              foreign={} if verdict.foreign.empty else verdict.foreign.summary())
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
                try:
                    await compensator(delta, before)
                except Exception as exc:
                    attempt.residual = {"compensator_error": f"{type(exc).__name__}: {exc}"}
                current = await read_state()
                residual, _foreign = contract.split(before, current)
                attempt.compensated = residual.empty
                if not residual.empty:
                    attempt.residual = {**attempt.residual, **residual.summary()}
                    outcome = Outcome.ESCALATED
                    break
                outcome = Outcome.COMPENSATED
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
