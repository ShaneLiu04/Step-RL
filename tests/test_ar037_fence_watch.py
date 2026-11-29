"""AR037: write fence, concurrent-edit attribution and collateral repair (no browser)."""

from __future__ import annotations

import asyncio
import copy

from step_rl.txn import (
    Claim,
    Contract,
    Created,
    Exists,
    Outcome,
    Ref,
    Scope,
    Settle,
    Updated,
    Write,
    WriteFence,
    run_transaction,
)

ORIGIN = "http://app.local"
FAST = Settle(timeout=0.3, interval=0.02)


def run(coro):
    return asyncio.run(coro)


def state():
    return {
        "items": {
            "a": {"id": "a", "name": "alpha", "status": "open", "prio": 3, "owner": "p"},
            "b": {"id": "b", "name": "alpha", "status": "open", "prio": 3, "owner": "p"},
        },
        "notes": {},
    }


class World:
    def __init__(self) -> None:
        self.state = state()
        self.reads = 0

    async def read(self):
        self.reads += 1
        return copy.deepcopy(self.state)

    async def watcher_saw(self, since: int, reads: int = 2, cap: float = 10.0) -> None:
        """Block until the shell has read the world ``reads`` more times.  The
        executor waits on this instead of a wall-clock sleep, so the test does not
        depend on how busy the machine is (a starved watcher simply reads later)."""

        deadline = asyncio.get_running_loop().time() + cap
        while self.reads < since + reads and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.005)


def close_contract(name: str = "alpha", owner: str = "p") -> Contract:
    item = Ref("item")
    return Contract(
        "close the item and leave a note",
        require=[Exists("items", {"name": name, "owner": owner}, bind="item")],
        effects=[Updated("items", {"id": item}, {"status": "closed"}),
                 Created("notes", {"item": item, "text": "done"})],
        scope=[Scope("items", {"id": item}), Scope("notes", {"item": item})],
        writes=[Write("/items/{item}/update/")],
    )


# -- fence ----------------------------------------------------------------------------


def test_fence_allows_only_declared_write_once_on_the_bound_record():
    fence = WriteFence(ORIGIN, clock=iter(range(100)).__next__)
    fence.arm([Write("/items/{item}/update/")], {"item": "7"})
    assert fence.decide("GET", f"{ORIGIN}/items/8/") == (True, "")
    assert fence.decide("POST", f"{ORIGIN}/items/7/update/")[0]
    again, why = fence.decide("POST", f"{ORIGIN}/items/7/update/")
    assert not again and "budget" in why
    wrong, why = fence.decide("POST", f"{ORIGIN}/items/8/update/")
    assert not wrong and "not a write" in why
    assert fence.decide("POST", "http://elsewhere/x")[0]
    assert [e.allowed for e in fence.events] == [True, False, False]
    assert fence.first_write == 0 and len(fence.blocked) == 2


def test_fence_with_unbound_target_allows_nothing_and_disarm_lets_all_through():
    fence = WriteFence(ORIGIN)
    fence.arm([Write("/items/{item}/update/")], {})
    assert not fence.decide("POST", f"{ORIGIN}/items/7/update/")[0]
    fence.disarm()
    assert fence.decide("POST", f"{ORIGIN}/items/7/update/")[0]


def test_fence_route_handler_fulfils_409_without_forwarding():
    class Request:
        def __init__(self, method, url):
            self.method, self.url = method, url

    class Route:
        def __init__(self, method, url):
            self.request = Request(method, url)
            self.forwarded = False
            self.fulfilled = None

        async def fallback(self):
            self.forwarded = True

        async def fulfill(self, **kw):
            self.fulfilled = kw

    fence = WriteFence(ORIGIN)
    fence.arm([Write("/items/{item}/update/")], {"item": "7"})
    ok, blocked = Route("POST", f"{ORIGIN}/items/7/update/"), Route("POST", f"{ORIGIN}/items/9/update/")
    run(fence._handle(ok))
    run(fence._handle(blocked))
    assert ok.forwarded and ok.fulfilled is None
    assert not blocked.forwarded and blocked.fulfilled["status"] == 409


def test_fence_stops_a_wrong_record_write_before_it_happens():
    world = World()
    fence = WriteFence(ORIGIN)

    async def picks_first_hit(_bindings):  # binds "b", writes to "a"
        allowed, _ = fence.decide("POST", f"{ORIGIN}/items/a/update/")
        if allowed:
            world.state["items"]["a"]["status"] = "closed"
        return Claim(allowed, "" if allowed else "HTTP 409")

    world.state["items"]["a"]["owner"] = "x"  # only "b" matches the contract
    result = run(run_transaction(close_contract(), picks_first_hit, world.read, settle=FAST, fence=fence))
    assert result.bindings == {"item": "b"}
    assert result.outcome is Outcome.NO_EFFECT
    assert world.state["items"]["a"]["status"] == "open"
    assert result.attempts[0].fence[0]["allowed"] is False


# -- concurrent edits ------------------------------------------------------------------


def stale_form(world: World, fence, colleague_prio: int = 1, watched: bool = False):
    """Load the form, a colleague escalates meanwhile, submit the stale priority.
    ``watched``: the shell is polling, so submit only after it has looked at the
    colleague's edit (deterministic, unlike sleeping and hoping)."""

    async def executor(bindings):
        pk = bindings["item"]
        loaded = copy.deepcopy(world.state["items"][pk])
        await asyncio.sleep(0.01)
        world.state["items"][pk]["prio"] = colleague_prio  # someone else's write
        mark = world.reads
        if watched:
            await world.watcher_saw(mark)
        else:
            await asyncio.sleep(0.05)
        if fence is not None:
            fence.decide("POST", f"{ORIGIN}/items/{pk}/update/")
        world.state["items"][pk].update(status="closed", prio=loaded["prio"])
        world.state["notes"]["n1"] = {"id": "n1", "item": pk, "text": "done"}
        return Claim(True)

    return executor


def restoring(world: World, calls):
    async def compensator(delta, target):
        calls.append(delta)
        for pk, fields in delta.updated.get("items", {}).items():
            for name in fields:
                world.state["items"][pk][name] = target["items"][pk][name]
        for pk in delta.created.get("notes", {}):
            world.state["notes"].pop(pk, None)
    return compensator


def test_without_fence_a_stale_form_overwrite_is_invisible():
    world = World()
    world.state["items"]["b"]["owner"] = "x"
    result = run(run_transaction(close_contract(), stale_form(world, None), world.read, settle=FAST))
    assert result.outcome is Outcome.COMMITTED  # the colleague's escalation is silently gone
    assert world.state["items"]["a"]["prio"] == 3


def test_watch_attributes_the_concurrent_edit_and_repair_restores_only_it():
    world = World()
    world.state["items"]["b"]["owner"] = "x"
    fence, calls = WriteFence(ORIGIN), []
    result = run(run_transaction(close_contract(), stale_form(world, fence, watched=True), world.read, settle=FAST,
                                 compensator=restoring(world, calls), fence=fence, watch=0.01, repair=True))
    assert result.outcome is Outcome.REPAIRED and result.succeeded and not result.claim_mismatch
    assert result.attempts[0].concurrent["updated"]["items"]["a"] == {"prio": [3, 1]}
    assert list(calls[0].updated["items"]["a"]) == ["prio"] and not calls[0].created
    assert world.state["items"]["a"] == {"id": "a", "name": "alpha", "status": "closed", "prio": 1, "owner": "p"}
    assert "n1" in world.state["notes"]


def test_without_repair_the_whole_write_is_undone_towards_the_concurrent_baseline():
    world = World()
    world.state["items"]["b"]["owner"] = "x"
    fence, calls = WriteFence(ORIGIN), []
    result = run(run_transaction(close_contract(), stale_form(world, fence, watched=True), world.read, settle=FAST,
                                 compensator=restoring(world, calls), fence=fence, watch=0.01))
    assert result.outcome is Outcome.COMPENSATED
    assert world.state["items"]["a"]["status"] == "open" and world.state["items"]["a"]["prio"] == 1


def test_irreversible_effects_escalate_even_when_state_is_restored():
    world = World()
    world.state["items"]["b"]["owner"] = "x"

    async def twice(bindings):
        pk = bindings["item"]
        world.state["items"][pk]["status"] = "closed"
        for n in ("n1", "n2"):
            world.state["notes"][n] = {"id": n, "item": pk, "text": "done"}
        return Claim(True)

    async def compensator(delta, target):
        for pk in delta.created.get("notes", {}):
            world.state["notes"].pop(pk)
        return [f"note {pk} was already e-mailed" for pk in delta.created.get("notes", {})]

    result = run(run_transaction(close_contract(), twice, world.read, settle=FAST, compensator=compensator,
                                 repair=True))
    assert result.outcome is Outcome.ESCALATED
    assert result.attempts[0].residual["irreversible"] == ["note n2 was already e-mailed"]
    assert list(world.state["notes"]) == ["n1"]


def test_excess_lists_duplicates_and_collateral_but_not_declared_effects():
    contract = close_contract(owner="x")
    before = state()
    before["items"]["b"]["owner"] = "x"
    after = copy.deepcopy(before)
    after["items"]["b"].update(status="closed", prio=1)
    after["notes"] = {n: {"id": n, "item": "b", "text": "done"} for n in ("n1", "n2")}
    verdict = contract.verify(before, after)
    assert verdict.kinds() == {"duplicate", "collateral"}
    assert verdict.excess.updated == {"items": {"b": {"prio": (3, 1)}}}
    assert list(verdict.excess.created["notes"]) == ["n2"]
