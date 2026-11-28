"""The bundled shop behind the verified-transaction shell (AR036 AC5.3).

Same ``Contract`` vocabulary as the ServiceDesk: compiled skills become the
executor and the compensator, ``/api/state`` becomes the system of record.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

from step_rl.txn import (
    AuditLog,
    Claim,
    Contract,
    Created,
    Delta,
    Settle,
    Snapshot,
    TxnResult,
    Updated,
    normalize,
    run_transaction,
)

from .backend import SiteBackend, resolve_backend
from .skill_library import run_skill, update_quantity_skill


def shop_snapshot(state: Mapping[str, Any]) -> Snapshot:
    """Business collections only: browsing history and form drafts are not state we promise."""

    cart = [{"id": pid, "qty": int(qty)} for pid, qty in (state.get("cart") or {}).items() if int(qty) > 0]
    orders = [{**order, "id": str(order.get("id"))} for order in state.get("orders") or []]
    return normalize({"cart": cart, "orders": orders})


def cart_contract(before: Snapshot, targets: Mapping[str, int]) -> Contract:
    effects = []
    for pid, qty in sorted(targets.items()):
        if pid in before.get("cart", {}):
            effects.append(Updated("cart", {"id": pid}, set={"qty": int(qty)}))
        else:
            effects.append(Created("cart", {"id": pid, "qty": int(qty)}))
    intent = "购物车改量 " + ", ".join(f"{pid}→{qty}" for pid, qty in sorted(targets.items()))
    return Contract(intent=intent, effects=effects)


def skill_executor(env: Any, targets: Mapping[str, int]):
    async def execute(_bindings: Dict[str, str]) -> Claim:
        obs = None
        actions = 0
        errors = []
        for pid, qty in sorted(targets.items()):
            result = await run_skill(env, update_quantity_skill(pid, int(qty), adaptive=True), initial_obs=obs)
            obs = result.observation
            actions += len(result.actions)
            if not result.success:
                errors.append(f"{pid}: {result.error}")
        return Claim(not errors, "; ".join(errors) or "skills reported success", actions)

    return execute


def skill_compensator(env: Any):
    async def compensate(delta: Delta, before: Snapshot) -> None:
        for pid in sorted(delta.updated.get("cart", {})):
            await run_skill(env, update_quantity_skill(pid, int(before["cart"][pid]["qty"]), adaptive=True))

    return compensate


async def verified_cart_update(
    env: Any,
    targets: Mapping[str, int],
    *,
    backend: Optional[SiteBackend] = None,
    max_attempts: int = 1,
    settle: Settle = Settle(timeout=1.0, interval=0.1),
    audit: Optional[AuditLog] = None,
) -> TxnResult:
    site = resolve_backend(env, backend)

    async def read() -> Snapshot:
        return shop_snapshot(await site.state())

    contract = cart_contract(await read(), targets)
    return await run_transaction(
        contract, skill_executor(env, targets), read,
        compensator=skill_compensator(env), settle=settle, max_attempts=max_attempts, audit=audit,
    )
