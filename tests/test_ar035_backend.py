"""AR035 F1: SiteBackend contract and backend-routed runtime (T004-T005).

Browser-free cases use ``InMemoryBackend`` plus env stubs; real-Edge cases
(interface contract, AC1.5 business scenarios) skip when no browser exists.
"""

from __future__ import annotations

import asyncio
import contextlib
import urllib.request
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from step_rl.edge import catalog_registry, runtime
from step_rl.edge.backend import InMemoryBackend, LocalShopBackend, resolve_backend
from step_rl.edge.planner import CatalogItem, PromoInfo, plan_instruction
from step_rl.edge.runtime import run_cart_transform, run_order_sequence, run_task
from step_rl.edge.site import LocalShopServer
from step_rl.edge.tasks import TaskSpec

T1 = CatalogItem("t1", "工单打印机", 899, 5, ("工单",))
BROWSER_HINTS = ("msedge", "browser", "playwright", "executable")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


class CountingBackend:
    """Wraps a backend and counts catalog()/promos() calls."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.catalog_calls = 0
        self.promos_calls = 0

    def catalog(self):
        self.catalog_calls += 1
        return self.inner.catalog()

    def promos(self):
        self.promos_calls += 1
        return self.inner.promos()

    async def state(self):
        return await self.inner.state()

    async def cancel_order(self, order_id):
        return await self.inner.cancel_order(order_id)


class StubEnv:
    """Env without ``server``; runtime must reach state only via the backend."""

    page_url_path = "/"

    def __init__(self) -> None:
        self.calls: List[str] = []

    async def observe(self, force: bool = False):
        self.calls.append("observe")
        return {}

    async def get_state(self):
        raise AssertionError("runtime must read state through the backend")

    async def cancel_order(self, order_id):
        raise AssertionError("runtime must cancel orders through the backend")


class FailingBackend:
    def __init__(self, *, catalog_error=None, promos_error=None) -> None:
        self.catalog_error = catalog_error
        self.promos_error = promos_error

    def catalog(self):
        if self.catalog_error:
            raise self.catalog_error
        return [T1]

    def promos(self):
        if self.promos_error:
            raise self.promos_error
        return []

    async def state(self):
        return {"cart": {}, "orders": []}

    async def cancel_order(self, order_id):
        return {"ok": False}


def _success_rollout():
    return SimpleNamespace(success=True, total_steps=1, final_progress=1.0, steps=[])


def _success_skill_result():
    return SimpleNamespace(success=True, actions=[{"type": "noop"}], observation={}, error="")


async def _set_cart(mem: InMemoryBackend, shared: Dict[str, Any], cart: Dict[str, int]):
    """Update the in-memory cart whether the backend aliases or copies state."""

    current = await mem.state()
    current["cart"] = dict(cart)
    shared["cart"] = dict(cart)


# ---------------------------------------------------------------------------
# AC1.1 / AC1.3 / AC1.4 / AC1.6 - run_task (browser-free)
# ---------------------------------------------------------------------------


def test_ac11_memory_backend_without_server_or_network(monkeypatch):
    urlopen_calls: List[Any] = []

    def counting_urlopen(*args, **kwargs):
        urlopen_calls.append(args)
        raise AssertionError("urlopen must not be used with a memory backend")

    monkeypatch.setattr(urllib.request, "urlopen", counting_urlopen)
    monkeypatch.setattr("step_rl.edge.planner.urllib.request.urlopen", counting_urlopen)

    mem = CountingBackend(InMemoryBackend([T1]))
    env = StubEnv()
    assert not hasattr(env, "server")

    result = asyncio.run(run_task(env, "写一首诗", None, None, backend=mem))

    assert result["fallback_required"] is True
    assert mem.catalog_calls == 1
    assert mem.promos_calls == 1
    assert len(urlopen_calls) == 0
    assert env.calls == []

    spec = plan_instruction("买两件 工单打印机", mem.catalog(), mem.promos())
    assert spec is not None
    assert spec.targets == {"t1": 2}


def test_ac13_no_server_and_no_backend_raises_value_error():
    env = StubEnv()
    with pytest.raises(ValueError, match="backend"):
        asyncio.run(run_task(env, "买两件 工单打印机", None, None))


def test_ac13_resolve_backend_explicit_returned_as_is():
    explicit = InMemoryBackend([T1])
    env = SimpleNamespace(server=SimpleNamespace(base_url="http://127.0.0.1:1"))
    assert resolve_backend(env, explicit) is explicit
    assert resolve_backend(StubEnv(), explicit) is explicit


def test_ac13_resolve_backend_local_server_builds_local_backend():
    env = SimpleNamespace(server=SimpleNamespace(base_url="http://127.0.0.1:1"))
    resolved = resolve_backend(env, None)
    assert isinstance(resolved, LocalShopBackend)


def test_ac13_resolve_backend_empty_base_url_or_no_server_raises():
    empty = SimpleNamespace(server=SimpleNamespace(base_url=""))
    with pytest.raises(ValueError, match="backend"):
        resolve_backend(empty, None)
    with pytest.raises(ValueError, match="backend"):
        resolve_backend(StubEnv(), None)


def test_ac14_catalog_error_propagates_unchanged():
    backend = FailingBackend(catalog_error=RuntimeError("boom"))
    with pytest.raises(RuntimeError, match="boom"):
        asyncio.run(run_task(StubEnv(), "买两件 工单打印机", None, None, backend=backend))


def test_ac14_promos_error_propagates_unchanged():
    backend = FailingBackend(promos_error=RuntimeError("boom"))
    with pytest.raises(RuntimeError, match="boom"):
        asyncio.run(run_task(StubEnv(), "买两件 工单打印机", None, None, backend=backend))


def test_ac16_scoped_catalog_visible_to_hierarchy_then_removed(monkeypatch):
    seen: Dict[str, Any] = {}

    async def fake_hierarchy(env, spec, model, tokenizer, **kwargs):
        seen["entry"] = catalog_registry.lookup("t1")
        seen["targets"] = dict(spec.targets)
        return _success_rollout()

    monkeypatch.setattr(runtime, "run_skill_hierarchy", fake_hierarchy)
    assert catalog_registry.lookup("t1") is None

    mem = InMemoryBackend([T1])
    result = asyncio.run(run_task(StubEnv(), "买两件 工单打印机", None, None, backend=mem))

    assert result["success"] is True
    assert seen["entry"] is not None
    assert seen["entry"].name == "工单打印机"
    assert seen["targets"] == {"t1": 2}
    assert catalog_registry.lookup("t1") is None


# ---------------------------------------------------------------------------
# AC1.7 - compute_progress receives the backend catalog (browser-free)
# ---------------------------------------------------------------------------


def _capture_progress(monkeypatch) -> List[Any]:
    captured: List[Any] = []

    def fake_progress(state, url, task, *args, **kwargs):
        captured.append(kwargs.get("catalog"))
        return SimpleNamespace(success=True)

    monkeypatch.setattr(runtime, "compute_progress", fake_progress)
    return captured


def test_ac17_order_sequence_passes_backend_catalog(monkeypatch):
    captured = _capture_progress(monkeypatch)
    shared: Dict[str, Any] = {"cart": {}, "orders": []}
    mem = InMemoryBackend([T1], state=shared)

    async def fake_hierarchy(env, spec, model, tokenizer, **kwargs):
        order = {"id": "o1", "items": {"t1": 1}, "status": "active"}
        (await mem.state())["orders"] = [order]
        shared["orders"] = [order]
        return _success_rollout()

    monkeypatch.setattr(runtime, "run_skill_hierarchy", fake_hierarchy)
    task = TaskSpec(
        task_id="seq",
        level=5,
        goal="order one",
        search_query="工单",
        targets={"t1": 1},
        require_checkout=True,
        order_sequence=[{"t1": 1}],
    )

    result = asyncio.run(run_order_sequence(StubEnv(), task, None, None, backend=mem))

    assert result["success"] is True
    assert captured, "compute_progress was not called"
    for catalog in captured:
        assert catalog is not None
        assert {item.pid for item in catalog} == {"t1"}


def test_ac17_cart_transform_passes_backend_catalog(monkeypatch):
    captured = _capture_progress(monkeypatch)
    shared: Dict[str, Any] = {"cart": {"t1": 1}, "orders": []}
    mem = InMemoryBackend([T1], state=shared)
    skill_calls: List[str] = []

    async def fake_run_skill(env, skill, *args, **kwargs):
        skill_calls.append("skill")
        await _set_cart(mem, shared, {"t1": 2})
        return _success_skill_result()

    monkeypatch.setattr(runtime, "run_skill", fake_run_skill)
    # skill_library still resolves product names from the local shop (known
    # coupling, out of scope), so the skill builder is stubbed for t1.
    monkeypatch.setattr(runtime, "update_quantity_skill", lambda pid, qty, adaptive=True: object())
    spec = TaskSpec(
        task_id="cart",
        level=3,
        goal="double the cart",
        search_query="",
        targets={"t1": 2},
        operation="transform",
        start_path="/cart",
        cart_transform="double",
    )

    result = asyncio.run(run_cart_transform(StubEnv(), spec, backend=mem))

    assert skill_calls == ["skill"], "expected exactly one quantity update"
    assert result["success"] is True
    assert captured, "compute_progress was not called"
    for catalog in captured:
        assert catalog is not None
        assert {item.pid for item in catalog} == {"t1"}


# ---------------------------------------------------------------------------
# InMemoryBackend
# ---------------------------------------------------------------------------


def test_memory_backend_defaults():
    mem = InMemoryBackend([T1])
    assert mem.catalog() == [T1]
    assert mem.promos() == []
    state = asyncio.run(mem.state())
    assert state == {"cart": {}, "orders": []}


def test_memory_backend_promos_and_custom_state():
    promo = PromoInfo("c1", "满100减10", 100, 10)
    mem = InMemoryBackend([T1], [promo], state={"cart": {"t1": 1}, "orders": []})
    assert mem.promos() == [promo]
    assert asyncio.run(mem.state())["cart"] == {"t1": 1}


def _mem_with_orders() -> InMemoryBackend:
    return InMemoryBackend(
        [T1],
        state={
            "cart": {},
            "orders": [
                {"id": "o1", "items": {"t1": 1}, "status": "active"},
                {"id": "o2", "items": {"t1": 2}, "status": "active"},
            ],
        },
    )


def _statuses(mem: InMemoryBackend) -> Dict[str, str]:
    orders = asyncio.run(mem.state())["orders"]
    return {order["id"]: order["status"] for order in orders}


def test_memory_cancel_order_marks_cancelled():
    mem = _mem_with_orders()
    result = asyncio.run(mem.cancel_order("o1"))
    assert result["ok"] is True
    assert _statuses(mem) == {"o1": "cancelled", "o2": "active"}


def test_memory_cancel_order_is_idempotent():
    mem = _mem_with_orders()
    first = asyncio.run(mem.cancel_order("o1"))
    second = asyncio.run(mem.cancel_order("o1"))
    assert first["ok"] is True
    assert second["ok"] is True
    assert _statuses(mem) == {"o1": "cancelled", "o2": "active"}


def test_memory_cancel_unknown_order_returns_not_ok_without_raising():
    mem = _mem_with_orders()
    result = asyncio.run(mem.cancel_order("missing"))
    assert result["ok"] is False
    assert _statuses(mem) == {"o1": "active", "o2": "active"}


# ---------------------------------------------------------------------------
# real Edge helpers
# ---------------------------------------------------------------------------


@contextlib.asynccontextmanager
async def _local_env(**server_kwargs):
    pytest.importorskip("playwright")
    from step_rl.edge.browser import BrowserEnv

    server = LocalShopServer(**server_kwargs).start()
    env = BrowserEnv(server, channel="msedge", headless=True, semantic=True)
    try:
        try:
            await env.start()
        except Exception as exc:  # pragma: no cover
            if any(hint in str(exc).lower() for hint in BROWSER_HINTS):
                pytest.skip(f"browser unavailable: {exc}")
            raise
        yield env
    finally:
        await env.close()
        server.stop()


class RecordingBackend:
    """Delegates to LocalShopBackend and records state/cancel calls."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.state_calls = 0
        self.cancel_calls = 0
        self.cancelled_ids: List[str] = []

    def catalog(self):
        return self.inner.catalog()

    def promos(self):
        return self.inner.promos()

    async def state(self):
        self.state_calls += 1
        return await self.inner.state()

    async def cancel_order(self, order_id):
        self.cancel_calls += 1
        self.cancelled_ids.append(order_id)
        return await self.inner.cancel_order(order_id)


# ---------------------------------------------------------------------------
# SiteBackend interface contract (design 6.2): memory + real local shop
# ---------------------------------------------------------------------------


async def _assert_backend_contract(backend, order_id: str) -> None:
    catalog = backend.catalog()
    assert isinstance(catalog, list) and catalog
    assert all(isinstance(item, CatalogItem) for item in catalog)
    promos = backend.promos()
    assert isinstance(promos, list)
    assert all(isinstance(promo, PromoInfo) for promo in promos)

    state = await backend.state()
    assert isinstance(state, dict)
    assert "cart" in state and "orders" in state
    before = {order["id"]: order["status"] for order in state["orders"]}
    assert order_id in before
    assert before[order_id] != "cancelled"

    result = await backend.cancel_order(order_id)
    assert isinstance(result, dict)
    assert result.get("ok")

    after = {order["id"]: order["status"] for order in (await backend.state())["orders"]}
    assert after[order_id] == "cancelled"


def test_contract_in_memory_backend():
    mem = InMemoryBackend(
        [T1],
        [PromoInfo("c1", "满100减10", 100, 10)],
        state={
            "cart": {},
            "orders": [{"id": "o1", "items": {"t1": 1}, "status": "active"}],
        },
    )
    asyncio.run(_assert_backend_contract(mem, "o1"))


def test_contract_local_shop_backend_real_edge():
    async def runner():
        async with _local_env() as env:
            task = TaskSpec(
                task_id="contract_seed",
                level=5,
                goal="seed an order",
                search_query="",
                targets={},
                start_path="/cart",
                seed_cart={"p3": 1},
            )
            await env.reset(task)
            seeded = await run_task(env, "把购物车里的所有商品数量都加倍，并结算", None, None)
            assert seeded["success"]
            backend = LocalShopBackend(env)
            orders = (await backend.state())["orders"]
            assert orders
            await _assert_backend_contract(backend, orders[-1]["id"])

    asyncio.run(runner())


# ---------------------------------------------------------------------------
# AC1.5 - real Edge business scenarios through a recording backend
# ---------------------------------------------------------------------------


async def _run_cart_scenario(instruction, seed, server_kwargs=None):
    async with _local_env(**(server_kwargs or {})) as env:
        rec = RecordingBackend(LocalShopBackend(env))
        task = TaskSpec(
            task_id="cart_to_order",
            level=5,
            goal=instruction,
            search_query="",
            targets={},
            start_path="/cart",
            seed_cart=seed,
        )
        await env.reset(task)
        result = await run_task(env, instruction, None, None, backend=rec)
        state = await env.get_state()
        return result, state, rec


def test_ac15_ar028_success_goes_through_backend_state():
    result, state, rec = asyncio.run(
        _run_cart_scenario(
            "把购物车里的所有商品数量都加倍，并结算",
            {"p3": 1, "p4": 1},
        )
    )
    assert result["success"]
    assert state["order"] is not None
    assert state["order"]["items"] == {"p3": 2, "p4": 2}
    assert rec.state_calls >= 1


def test_ac15_ar028_fault_order_rolls_back_without_cancel():
    result, state, rec = asyncio.run(
        _run_cart_scenario(
            "把购物车里的所有商品数量都加倍，并结算",
            {"p3": 1, "p4": 1},
            {"fault_order_once": True},
        )
    )
    assert not result["success"]
    assert state["order"] is None
    assert state["cart"] == {"p3": 1, "p4": 1}
    assert rec.cancel_calls == 0


def test_ac15_ar017_saga_cancels_through_backend():
    task = TaskSpec(
        task_id="saga",
        level=5,
        goal="第一单成功，第二单缺货则取消第一单",
        search_query="无线",
        targets={"p3": 1, "p4": 2},
        require_checkout=True,
        order_sequence=[{"p3": 1}, {"p4": 2}],
        compensate_on_failure=True,
    )

    async def runner():
        async with _local_env(stock_overrides={"p4": 0}) as env:
            rec = RecordingBackend(LocalShopBackend(env))
            result = await run_order_sequence(env, task, None, None, compensate=True, backend=rec)
            server_state = await env.get_state()
            return result, server_state, rec

    result, server_state, rec = asyncio.run(runner())

    assert result["success"]
    assert rec.cancel_calls == 1
    assert result["orders"]
    assert all(order["status"] == "cancelled" for order in result["orders"])
    assert server_state["orders"]
    assert all(order["status"] == "cancelled" for order in server_state["orders"])
