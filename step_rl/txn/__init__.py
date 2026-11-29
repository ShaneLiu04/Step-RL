"""Verified browser transactions (AR036, AR037).

Make any browser executor's writes verifiable, reversible and auditable:
preconditions resolved on the system of record, a contract with frame
conditions checked on before/after snapshots, delta-driven compensation that
is itself verified, and a hash-chained audit log.  AR037 adds what a real
third-party system demanded: a write fence that stops undeclared or repeated
writes before they leave the browser, state watching that attributes
concurrent edits, and collateral-only repair.  Standard library only.
"""

from .audit import AuditLog
from .contract import (
    Contract,
    Created,
    Deleted,
    Exists,
    Ref,
    Scope,
    Updated,
    Verdict,
    Violation,
    Write,
    one_of,
)
from .fence import FenceEvent, WriteFence
from .snapshot import Delta, Snapshot, diff, digest, normalize
from .transaction import SUCCESS, Claim, Outcome, Settle, TxnResult, run_transaction

__all__ = [
    "SUCCESS",
    "AuditLog",
    "Claim",
    "Contract",
    "Created",
    "Deleted",
    "Delta",
    "Exists",
    "FenceEvent",
    "Outcome",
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
    "normalize",
    "one_of",
    "run_transaction",
]
