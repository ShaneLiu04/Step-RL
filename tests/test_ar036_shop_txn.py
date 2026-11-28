"""AR036 AC5.3: the bundled shop behind the same domain-free transaction shell."""

from __future__ import annotations

import asyncio

import pytest

from step_rl.edge.site import LocalShopServer
from step_rl.edge.tasks import TaskSpec
from step_rl.edge.transactions import cart_contract, shop_snapshot, verified_cart_update
from step_rl.txn import Outcome


def test_shop_snapshot_and_contract_use_generic_vocabulary():
    snap = shop_snapshot({"cart": {"p3": 1, "p4": 0}, "orders": [{"id": 7, "total": 10}], "visited": ["/"]})
    assert snap == {"cart": {"p3": {"id": "p3", "qty": 1}}, "orders": {"7": {"id": "7", "total": 10}}}
    contract = cart_contract(snap, {"p3": 2, "p1": 1})
    assert [type(e).__name__ for e in contract.effects] == ["Created", "Updated"]


async def _run(targets, seed, max_attempts=1, **server_kwargs):
    pytest.importorskip("playwright")
    from step_rl.edge.browser import BrowserEnv

    server = LocalShopServer(**server_kwargs).start()
    env = BrowserEnv(server, channel="msedge", headless=True, semantic=True)
    try:
        try:
            await env.start()
        except Exception as exc:  # pragma: no cover
            pytest.skip(f"browser unavailable: {exc}")
        await env.reset(TaskSpec("txn", 3, "txn", "", {}, start_path="/cart", seed_cart=seed))
        result = await verified_cart_update(env, targets, max_attempts=max_attempts)
        return result, (await env.get_state())["cart"]
    finally:
        await env.close()
        server.stop()


def test_skill_executor_commits_verified_cart_update():
    result, cart = asyncio.run(_run({"p3": 2, "p4": 3}, {"p3": 1, "p4": 1}))
    assert result.outcome is Outcome.COMMITTED and cart == {"p3": 2, "p4": 3}


def test_partial_failure_is_compensated_then_retried():
    fault = {"fault_update_once": True, "fault_update_pid": "p4"}
    result, cart = asyncio.run(_run({"p3": 2, "p4": 2}, {"p3": 1, "p4": 1}, **fault))
    assert result.outcome is Outcome.COMPENSATED and cart == {"p3": 1, "p4": 1}
    assert result.attempts[0].compensated is True

    retried, cart = asyncio.run(_run({"p3": 2, "p4": 2}, {"p3": 1, "p4": 1}, max_attempts=2, **fault))
    assert retried.outcome is Outcome.COMMITTED and cart == {"p3": 2, "p4": 2}
    assert len(retried.attempts) == 2
