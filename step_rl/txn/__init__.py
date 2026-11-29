"""Verified browser transactions (AR036, AR037).

Make any browser executor's writes verifiable, reversible and auditable:
preconditions resolved on the system of record, a contract with frame
conditions checked on before/after snapshots, delta-driven compensation that
is itself verified, and a hash-chained audit log.  AR037 adds what a real
third-party system demanded: a write fence that stops undeclared or repeated
writes before they leave the browser, state watching that attributes
concurrent edits, and collateral-only repair.  AR038 makes it cheap to adopt
and humane to stop: read plans push the contract scope down to the source,
blocked writes explain themselves, every step streams to a live inspector,
and a stop hands a human a bundle they can act on.  Standard library only.
"""

from .audit import AuditLog
from .contract import (
    Contract,
    Created,
    Deleted,
    Exists,
    Key,
    Ref,
    Scope,
    Updated,
    Verdict,
    Violation,
    Write,
    one_of,
)
from .fence import FenceEvent, WriteFence, is_fence_block
from .handoff import Candidate, Change, Handoff, HandoffBundle
from .plan import ReadPlan, plan_for
from .snapshot import Delta, Snapshot, diff, digest, normalize
from .transaction import HANDOFF, SUCCESS, Claim, Outcome, Settle, TxnResult, run_transaction

__all__ = [
    "HANDOFF",
    "SUCCESS",
    "AuditLog",
    "Candidate",
    "Change",
    "Claim",
    "Contract",
    "Created",
    "Deleted",
    "Delta",
    "Exists",
    "FenceEvent",
    "Handoff",
    "HandoffBundle",
    "Key",
    "Outcome",
    "ReadPlan",
    "Ref",
    "Scope",
    "Settle",
    "Snapshot",
    "TxnResult",
    "Updated",
    "Verdict",
    "Violation",
    "Write",
    "WriteFence",
    "diff",
    "digest",
    "is_fence_block",
    "normalize",
    "one_of",
    "plan_for",
    "run_transaction",
]
