"""Verified browser transactions (AR036).

Make any browser executor's writes verifiable, reversible and auditable:
preconditions resolved on the system of record, a contract with frame
conditions checked on before/after snapshots, delta-driven compensation that
is itself verified, and a hash-chained audit log.  Standard library only.
"""

from .audit import AuditLog
from .contract import Contract, Created, Deleted, Exists, Ref, Scope, Updated, Verdict, Violation, one_of
from .snapshot import Delta, Snapshot, diff, digest, normalize
from .transaction import Claim, Outcome, Settle, TxnResult, run_transaction

__all__ = [
    "AuditLog",
    "Claim",
    "Contract",
    "Created",
    "Deleted",
    "Delta",
    "Exists",
    "Outcome",
    "Ref",
    "Scope",
    "Settle",
    "Snapshot",
    "TxnResult",
    "Updated",
    "Verdict",
    "Violation",
    "diff",
    "digest",
    "normalize",
    "one_of",
    "run_transaction",
]
