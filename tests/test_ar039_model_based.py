"""AR039: model-based and metamorphic tests for the transaction core.

Hand-written examples show the cases someone thought of.  These generate
hundreds of random worlds and random executor behaviours (seeded, so a failure
reproduces) and check the core against an *independent* oracle written from the
contract's meaning, not from its implementation:

* ``diff`` / ``split`` / ``trim`` laws (round trip, symmetry, partition);
* ``verify`` agrees with a plain-Python oracle on every generated change set;
* ``run_transaction`` never reports success the oracle would reject, never
  loses a foreign writer's change, restores exactly on ``COMPENSATED``, and
  hands every un-restorable change to a human;
* a scoped (pushed-down) read equals the trimmed full read for any world.

Standard library only; no browser; a few seconds in total.
"""

from __future__ import annotations

import asyncio
import copy
import random
from typing import Any, Dict, List, Optional, Tuple

import pytest

from step_rl.txn import (
    AuditLog,
    Claim,
    Contract,
    Created,
    Delta,
    Exists,
    Handoff,
    Outcome,
    ReadPlan,
    Ref,
    Scope,
    Settle,
    Updated,
    Write,
    WriteFence,
    diff,
    digest,
    plan_for,
    run_transaction,
)
from step_rl.txn.plan import SETTLE, VERIFY

SEEDS = range(120)
FAST = Settle(timeout=0.01, interval=0.005)
TEXT = "done"
Records = Dict[str, Dict[str, Dict[str, Any]]]


# -- a small world ---------------------------------------------------------------------------


def over_seeds(fn):
    """Run ``fn(seed)`` for every seed as ONE test.  A failure names its seed, so it
    reproduces with ``fn(seed)``; the suite does not report hundreds of "tests"."""

    def test():
        for seed in SEEDS:
            try:
                fn(seed)
            except AssertionError as exc:
                raise AssertionError(f"seed={seed}: {exc}") from exc

    test.__name__, test.__doc__ = fn.__name__, fn.__doc__
    return test


def make_world(rng: random.Random) -> Tuple[Records, str, str]:
    """Items ``1..n`` (one target ``P`` named ``alpha``, one other ``Q``) and a few notes."""

    n = rng.randint(3, 6)
    items: Dict[str, Dict[str, Any]] = {}
    for i in range(1, n + 1):
        items[str(i)] = {"id": i, "name": f"item-{i}", "status": "open", "priority": rng.randint(1, 4),
                         "assignee": rng.choice(["x", "y", None]), "modified": 0}
    target = str(rng.randint(1, n))
    other = str(rng.choice([k for k in items if k != target]))
    items[target]["name"] = "alpha"
    notes: Dict[str, Dict[str, Any]] = {}
    for j in range(1, rng.randint(1, 6)):
        notes[str(j)] = {"id": j, "item": rng.randint(1, n), "text": f"old-{j}"}
    return {"items": items, "notes": notes}, target, other


def contract(*, count: int = 1) -> Contract:
    item = Ref("it")
    return Contract(
        "close alpha with a note",
        require=[Exists("items", {"name": "alpha"}, bind="it")],
        effects=[Updated("items", {"id": item}, {"status": "closed"}),
                 Created("notes", {"item": item, "text": TEXT}, count=count)],
        scope=[Scope("items", {"id": item}), Scope("notes", {"item": item})],
        ignore=("modified",),
    )


def next_id(world: Records, collection: str) -> int:
    return max([int(k) for k in world[collection]] + [0]) + 1


def bump(world: Records, pk: str) -> None:
    world["items"][pk]["modified"] += 1


def my_notes(world: Records, target: str) -> List[str]:
    return [k for k, v in world["notes"].items() if str(v["item"]) == target]


# Every primitive an executor may do; each is (name, function(world, target, other, rng)).


def a_status(w, p, q, rng):
    w["items"][p]["status"] = "closed"
    bump(w, p)


def a_note(w, p, q, rng):
    nid = next_id(w, "notes")
    w["notes"][str(nid)] = {"id": nid, "item": int(p), "text": TEXT}


def a_dup_note(w, p, q, rng):
    a_note(w, p, q, rng)
    a_note(w, p, q, rng)


def a_priority(w, p, q, rng):
    w["items"][p]["priority"] += 1  # a hidden field on the target: collateral
    bump(w, p)


def a_edit_note(w, p, q, rng):
    mine = [k for k in my_notes(w, p) if w["notes"][k]["text"].startswith("old-")]
    if mine:
        w["notes"][rng.choice(mine)]["text"] = "edited"


def a_drop_note(w, p, q, rng):
    mine = [k for k in my_notes(w, p) if w["notes"][k]["text"].startswith("old-")]
    if mine:
        del w["notes"][rng.choice(mine)]


def a_foreign_item(w, p, q, rng):
    w["items"][q]["status"] = "closed"  # another writer, outside the scope
    bump(w, q)


def a_foreign_note(w, p, q, rng):
    nid = next_id(w, "notes")
    w["notes"][str(nid)] = {"id": nid, "item": int(q), "text": "from someone else"}


def a_other_text_note(w, p, q, rng):
    nid = next_id(w, "notes")
    w["notes"][str(nid)] = {"id": nid, "item": int(p), "text": "something else"}


ACTIONS = [a_status, a_note, a_dup_note, a_priority, a_edit_note, a_drop_note, a_foreign_item, a_foreign_note,
           a_other_text_note]
WEIGHTS = [6, 6, 1, 2, 1, 1, 2, 1, 1]


def script(rng: random.Random):
    chosen = [a for a, w in zip(ACTIONS, WEIGHTS) if rng.random() < w / 8]
    rng.shuffle(chosen)
    return chosen


# -- the oracle: what the contract *means*, in plain Python -----------------------------------


def in_scope(world: Records, target: str) -> Records:
    return {"items": {target: world["items"][target]} if target in world["items"] else {},
            "notes": {k: v for k, v in world["notes"].items() if str(v["item"]) == target}}


def oracle_ok(before: Records, after: Records, target: str, count: int = 1) -> bool:
    if target not in after["items"]:
        return False
    old, new = before["items"][target], after["items"][target]
    if new["status"] != "closed":
        return False
    if any(old[f] != new[f] for f in old if f not in ("status", "modified")):
        return False
    b_scope, a_scope = in_scope(before, target)["notes"], in_scope(after, target)["notes"]
    for pk, rec in b_scope.items():  # pre-existing notes untouched, in place
        if a_scope.get(pk) != rec:
            return False
    fresh = [r for pk, r in a_scope.items() if pk not in b_scope]
    # a note created on another item that *became* ours would show up here too
    return len(fresh) == count and all(r["text"] == TEXT and str(r["item"]) == target for r in fresh)


def strip_modified(snapshot: Records) -> Records:
    return {c: {pk: {k: v for k, v in rec.items() if k != "modified"} for pk, rec in rows.items()}
            for c, rows in snapshot.items()}


def apply_delta(snapshot: Records, delta: Delta) -> Records:
    out = copy.deepcopy(snapshot)
    for collection, rows in delta.created.items():
        out.setdefault(collection, {}).update(copy.deepcopy(rows))
    for collection, rows in delta.deleted.items():
        for pk in rows:
            out[collection].pop(pk, None)
    for collection, rows in delta.updated.items():
        for pk, fields in rows.items():
            for name, (_old, new) in fields.items():
                out[collection][pk][name] = new
    return out


# -- snapshot laws -----------------------------------------------------------------------------


def mutate(world: Records, rng: random.Random) -> Records:
    out = copy.deepcopy(world)
    for _ in range(rng.randint(0, 4)):
        script_one = rng.choice(ACTIONS)
        script_one(out, "1", "2", rng) if "1" in out["items"] and "2" in out["items"] else None
    return out


@over_seeds
def test_diff_round_trips_and_is_symmetric(seed):
    rng = random.Random(seed)
    before, _t, _o = make_world(rng)
    after = mutate(before, rng)
    forward, backward = diff(before, after), diff(after, before)
    assert diff(before, before).empty and diff(after, after).empty
    assert apply_delta(before, forward) == after  # the delta is a complete description
    assert apply_delta(after, backward) == before
    assert {c: set(r) for c, r in forward.created.items()} == {c: set(r) for c, r in backward.deleted.items()}
    assert forward.empty == (before == after) == (digest(before) == digest(after))


@over_seeds
def test_ignored_fields_never_appear_in_a_diff(seed):
    rng = random.Random(seed)
    before, _t, _o = make_world(rng)
    after = mutate(before, rng)
    delta = diff(before, after, ignore=("modified",))
    assert diff(strip_modified(before), strip_modified(after)).summary() == delta.summary()
    assert all("modified" not in fields for _c, _pk, _k, fields in
               [(c, pk, k, f) for k, c, pk, f in delta.changes() if k == "updated"])


@over_seeds
def test_split_partitions_the_diff_and_scope_decides_which_side(seed):
    rng = random.Random(seed)
    before, target, other = make_world(rng)
    after = copy.deepcopy(before)
    for step in script(rng) + [a_foreign_item, a_foreign_note][: rng.randint(0, 2)]:
        step(after, target, other, rng)
    c = contract()
    bound = {"it": target}
    watched, foreign = c.split(before, after, bound)
    full = diff(before, after, c.ignore)
    keys = lambda d: {(k, col, pk) for k, col, pk, _f in d.changes()}  # noqa: E731
    assert keys(watched) | keys(foreign) == keys(full) and not (keys(watched) & keys(foreign))
    for kind, col, pk, _fields in watched.changes():
        record = (after if kind != "deleted" else before)[col][pk]
        assert (col == "items" and pk == target) or (col == "notes" and str(record["item"]) == target)
    for kind, col, pk, _fields in foreign.changes():
        record = (after if kind != "deleted" else before)[col][pk]
        assert not ((col == "items" and pk == target) or (col == "notes" and str(record["item"]) == target))


# -- verify agrees with the oracle -----------------------------------------------------------------


@over_seeds
def test_verify_agrees_with_the_plain_python_oracle(seed):
    rng = random.Random(seed)
    before, target, other = make_world(rng)
    after = copy.deepcopy(before)
    for step in script(rng):
        step(after, target, other, rng)
    verdict = contract().verify(before, after, {"it": target})
    assert verdict.ok == oracle_ok(before, after, target), (seed, verdict.violations)
    # structural invariants of every verdict
    assert {tuple(k[:3]) for k in verdict.excess.changes()} <= {tuple(k[:3]) for k in verdict.delta.changes()}
    if verdict.ok:
        assert verdict.excess.empty and not verdict.violations
    elif not oracle_ok(before, after, target, count=0) or not verdict.excess.empty:
        assert verdict.violations


def test_unbound_reference_matches_nothing_rather_than_everything():
    world = {"items": {"1": {"id": 1, "name": "alpha"}}, "notes": {}}
    assert contract().check_preconditions(world) == []
    two = copy.deepcopy(world)
    two["items"]["2"] = {"id": 2, "name": "alpha"}
    violations = contract().check_preconditions(two)
    assert violations and "found 2" in violations[0].detail


# -- the shell: invariants over random executors ------------------------------------------------------


def snapshot_reader(world: Records):
    async def read() -> Records:
        return copy.deepcopy(world)
    return read


def make_compensator(world: Records):
    async def compensate(delta: Delta, _before) -> Optional[List[str]]:
        for collection, rows in delta.created.items():
            for pk in rows:
                world[collection].pop(pk, None)
        for collection, rows in delta.deleted.items():
            world[collection].update(copy.deepcopy(rows))
        for collection, rows in delta.updated.items():
            for pk, fields in rows.items():
                for name, (old, _new) in fields.items():
                    world[collection][pk][name] = old
        return None
    return compensate


async def run_once(seed: int, mode: str, tmp_path=None):
    rng = random.Random(seed)
    world, target, other = make_world(rng)
    steps = script(rng)
    before = copy.deepcopy(world)
    seen: Dict[str, Any] = {"called": False, "claim": rng.random() < 0.6}

    async def executor(bindings):
        seen["called"] = True
        assert bindings == {"it": target}
        for step in steps:
            step(world, target, other, rng)
            await asyncio.sleep(0)
        seen["after_exec"] = copy.deepcopy(world)
        return Claim(seen["claim"], "scripted")

    audit = AuditLog(tmp_path / f"audit-{mode}-{seed}.jsonl") if tmp_path else None
    kwargs: Dict[str, Any] = {"settle": FAST, "audit": audit, "handoff": Handoff()}
    if mode in ("compensate", "repair"):
        kwargs["compensator"] = make_compensator(world)
    if mode == "repair":
        kwargs["repair"] = True
    result = await run_transaction(contract(), executor, snapshot_reader(world), **kwargs)
    return result, before, world, seen, target, other, audit


@pytest.mark.parametrize("mode", ["level1", "compensate", "repair"])
def test_shell_invariants_hold_for_random_executors(mode, tmp_path):
    outcomes: Dict[str, int] = {}
    for seed in SEEDS:
        result, before, final, seen, target, other, audit = asyncio.run(run_once(seed, mode, tmp_path))
        after_exec = seen["after_exec"]
        outcome = result.outcome
        outcomes[outcome.value] = outcomes.get(outcome.value, 0) + 1
        ctx = f"seed={seed} mode={mode} outcome={outcome.value}"

        # 1. success is real: the oracle agrees, and the oracle's "ok" is never missed
        if result.succeeded:
            assert oracle_ok(before, final, target), ctx
        if oracle_ok(before, after_exec, target):
            assert outcome is Outcome.COMMITTED, ctx
        # 2. an executor's claim never decides the outcome
        assert result.claim_mismatch == (seen["claim"] != result.succeeded), ctx
        # 3. a foreign writer's change is never taken back
        assert final["items"][other] == after_exec["items"][other], ctx
        assert {k: v for k, v in final["notes"].items() if str(v["item"]) == other} == \
            {k: v for k, v in after_exec["notes"].items() if str(v["item"]) == other}, ctx
        # 4. compensation restores the watched scope exactly (ignoring bookkeeping)
        if outcome is Outcome.COMPENSATED:
            assert strip_modified(in_scope(final, target)) == strip_modified(in_scope(before, target)), ctx
        # 5. level 1 touches nothing after the executor and stops with a bundle for a human
        if mode == "level1":
            assert final == after_exec, ctx
            assert outcome in (Outcome.COMMITTED, Outcome.NO_EFFECT, Outcome.ESCALATED), ctx
            if outcome is Outcome.ESCALATED:
                assert result.handoff is not None and result.handoff.headline and result.handoff.changes, ctx
        # 6. nothing the executor did that is both unexplained and unrestored is silent
        if outcome is Outcome.NO_EFFECT:
            assert diff(before, after_exec, ("modified",)).empty or not result.succeeded, ctx
        if outcome is Outcome.ESCALATED:
            assert result.handoff is not None, ctx
        # 7. every run is audited and the chain stays intact
        ok, broken = audit.verify_chain()
        assert ok and len(audit.entries()) == 1, (ctx, broken)
    # the generator must actually reach the interesting branches, or the invariants prove nothing
    assert outcomes.get("committed", 0) >= 3 and len(outcomes) >= 3, outcomes
    reached = {"level1": "escalated", "compensate": "compensated", "repair": "repaired"}[mode]
    assert outcomes.get(reached, 0) >= 3, outcomes


def test_an_ambiguous_target_refuses_without_running_the_executor():
    for seed in range(40):
        rng = random.Random(seed)
        world, target, other = make_world(rng)
        world["items"][other]["name"] = "alpha"  # now two matches
        before = copy.deepcopy(world)
        called = []

        async def executor(_b):
            called.append(1)
            return Claim(True)

        result = asyncio.run(run_transaction(contract(), executor, snapshot_reader(world), settle=FAST,
                                             handoff=Handoff()))
        assert result.outcome is Outcome.REFUSED and not called and world == before
        assert result.handoff is not None and {c.pk for c in result.handoff.candidates} == {target, other}


def test_a_missing_target_refuses():
    world = {"items": {"1": {"id": 1, "name": "beta", "status": "open", "priority": 1, "assignee": None,
                             "modified": 0}}, "notes": {}}
    result = asyncio.run(run_transaction(contract(), lambda b: (_ for _ in ()).throw(AssertionError("ran")),
                                         snapshot_reader(world), settle=FAST))
    assert result.outcome is Outcome.REFUSED


# -- clocks: attribution compares a snapshot stamp with a write stamp ----------------------------------


def test_attribution_clocks_are_fine_grained_and_ties_are_conservative():
    """On Windows ``time.monotonic`` ticks every 15.6 ms, so a snapshot taken just before the first
    write could tie with it and be dropped from the baseline - a colleague's edit then looks like
    ours.  Both stamps must come from ``perf_counter``; on a tie the snapshot is *not* trusted."""

    import time

    from step_rl.txn.transaction import _baseline

    assert WriteFence("http://x").clock is time.perf_counter
    assert time.get_clock_info("perf_counter").resolution < 1e-3

    anchor = {"items": {"1": {"id": 1, "prio": 3}}}
    colleague = {"items": {"1": {"id": 1, "prio": 1}}}
    allowed_fence = WriteFence("http://x", clock=iter([5.0]).__next__)
    allowed_fence.arm([Write("/items/{item}/update/")], {"item": "1"})
    allowed_fence.decide("POST", "http://x/items/1/update/")
    assert allowed_fence.first_write == 5.0
    assert _baseline(anchor, [(4.9, colleague)], allowed_fence) is colleague  # strictly earlier: trusted
    assert _baseline(anchor, [(5.0, colleague)], allowed_fence) is anchor  # tie: not trusted
    assert _baseline(anchor, [(5.1, colleague)], allowed_fence) is anchor  # later: not trusted
    assert _baseline(anchor, [(4.0, colleague)], None) is anchor  # no fence: no baseline shift


# -- pushed-down reads equal the trimmed full read ------------------------------------------------------


def model_reader(world: Records):
    """A reader written the way the integration guide says: pin by primary key, else read everything."""

    async def read(plan: Optional[ReadPlan] = None) -> Records:
        full = copy.deepcopy(world)
        if plan is None or not plan.scoped:
            return full
        ids = plan.pinned("items", "id")
        parents = plan.pinned("notes", "item")
        if ids is None or parents is None:
            return full  # cannot decide: fall back, never guess
        return {"items": {k: v for k, v in full["items"].items() if k in ids},
                "notes": {k: v for k, v in full["notes"].items() if str(v["item"]) in parents}}
    return read


@over_seeds
def test_scoped_read_equals_trimmed_full_read(seed):
    rng = random.Random(seed)
    world, target, _other = make_world(rng)
    c = contract()
    for phase in (SETTLE, VERIFY):
        plan = plan_for(c, phase, {"it": target})
        scoped = asyncio.run(model_reader(world)(plan))
        assert scoped == plan.trim(world), (seed, phase)
        assert plan.trim(plan.trim(world)) == plan.trim(world)  # idempotent
        for col, rows in plan.trim(world).items():
            assert set(rows) <= set(world[col])
    resolve = plan_for(c, "resolve")
    assert not resolve.scoped and resolve.trim(world) == world
    assert asyncio.run(model_reader(world)(resolve)) == world


def test_pinned_gives_up_instead_of_guessing():
    c = contract()
    plan = plan_for(c, SETTLE, {"it": "7"})
    assert plan.pinned("items", "id") == {"7"} and plan.pinned("notes", "item") == {"7"}
    assert plan.pinned("items", "name") is None  # no rule fixes it
    assert plan.pinned("elsewhere", "id") == set()  # scoped plan: nothing else is wanted
    assert plan_for(c, "resolve").pinned("items", "id") is None  # unscoped: must read all
