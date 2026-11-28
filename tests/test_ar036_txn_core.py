"""AR036 F1–F3: snapshots, contracts with frame conditions, transaction shell, audit."""

from __future__ import annotations

import asyncio
import copy
import json

import pytest

from step_rl.txn import (
    AuditLog,
    Claim,
    Contract,
    Created,
    Deleted,
    Exists,
    Outcome,
    Ref,
    Scope,
    Settle,
    Updated,
    diff,
    digest,
    normalize,
    run_transaction,
)
from step_rl.txn.stats import wilson

RAW = {
    "items": [
        {"id": "a", "name": "alpha", "owner": "x", "n": 1, "ts": 0},
        {"id": "b", "name": "beta", "owner": "y", "n": 2, "ts": 0},
        {"id": "c", "name": "beta", "owner": "z", "n": 3, "ts": 0},
    ],
    "notes": [{"id": "n1", "item": "a", "text": "hi"}],
}


def snap():
    return normalize(copy.deepcopy(RAW))


# -- F1 -------------------------------------------------------------------------------

def test_normalize_keys_by_id_and_rejects_missing_key():
    s = snap()
    assert set(s["items"]) == {"a", "b", "c"} and s["notes"]["n1"]["text"] == "hi"
    with pytest.raises(ValueError):
        normalize({"items": [{"name": "no id"}]})


def test_diff_reports_created_deleted_and_field_updates_and_honours_ignore():
    before, after = snap(), snap()
    after["items"]["a"]["owner"] = "q"
    after["items"]["a"]["ts"] = 9
    del after["items"]["b"]
    after["notes"]["n2"] = {"id": "n2", "item": "c", "text": "new"}
    delta = diff(before, after, ignore=("ts",))
    assert delta.updated == {"items": {"a": {"owner": ("x", "q")}}}
    assert set(delta.deleted["items"]) == {"b"} and set(delta.created["notes"]) == {"n2"}
    assert diff(before, before).empty
    only_ts = snap()
    only_ts["items"]["c"]["ts"] = 5
    assert diff(before, only_ts, ignore=("ts",)).empty


def test_digest_is_stable_and_sensitive():
    s = snap()
    assert digest(s) == digest(snap()) and len(digest(s)) == 16
    s["items"]["c"]["n"] = 4
    assert digest(s) != digest(snap())


# -- F2 -------------------------------------------------------------------------------

def test_exists_precondition_reports_match_count():
    unique = Contract("x", require=[Exists("items", {"name": "alpha"})])
    ambiguous = Contract("x", require=[Exists("items", {"name": "beta"})])
    assert unique.check_preconditions(snap()) == []
    [violation] = ambiguous.check_preconditions(snap())
    assert violation.kind == "precondition" and "found 2" in violation.detail


def test_updated_effect_with_bound_target_commits_cleanly():
    contract = Contract("set owner", require=[Exists("items", {"name": "alpha"}, bind="it")],
                        effects=[Updated("items", {"id": Ref("it")}, set={"owner": "q"})], ignore=("ts",))
    after = snap()
    after["items"]["a"].update(owner="q", ts=7)
    verdict = contract.verify(snap(), after)
    assert verdict.ok and verdict.satisfied == ["updated items[id=$it] set owner=q"]


def test_frame_condition_flags_collateral_field_and_record_changes():
    contract = Contract("set owner", effects=[Updated("items", {"id": "a"}, set={"owner": "q"})])
    after = snap()
    after["items"]["a"]["owner"] = "q"
    after["items"]["a"]["n"] = 99          # same record, undeclared field
    after["items"]["b"]["owner"] = "q"     # another record
    del after["notes"]["n1"]               # another collection
    verdict = contract.verify(snap(), after)
    assert not verdict.ok and verdict.kinds() == {"collateral"}
    assert {(v.collection, v.pk) for v in verdict.violations} == {("items", "a"), ("items", "b"), ("notes", "n1")}


def test_created_effect_detects_duplicates_and_shortfall():
    contract = Contract("add note", effects=[Created("notes", {"item": "b", "text": "ok"})])
    twice = snap()
    for pk in ("n2", "n3"):
        twice["notes"][pk] = {"id": pk, "item": "b", "text": "ok"}
    verdict = contract.verify(snap(), twice)
    assert not verdict.ok and verdict.kinds() == {"duplicate"}
    assert contract.verify(snap(), snap()).kinds() == {"missing"}


def test_deleted_effect_and_partial_update_reported_as_missing():
    deleted = Contract("drop", effects=[Deleted("notes", {"id": "n1"})])
    gone = snap()
    del gone["notes"]["n1"]
    assert deleted.verify(snap(), gone).ok
    partial = Contract("two fields", effects=[Updated("items", {"id": "a"}, set={"owner": "q", "n": 5})])
    half = snap()
    half["items"]["a"]["owner"] = "q"
    assert partial.verify(snap(), half).kinds() == {"missing"}


def test_effects_only_mode_ignores_collateral():
    loose = Contract("x", effects=[Updated("items", {"id": "a"}, set={"owner": "q"})], strict_frame=False)
    after = snap()
    after["items"]["a"]["owner"] = "q"
    after["items"]["b"]["owner"] = "q"
    assert loose.verify(snap(), after).ok


def test_scope_separates_foreign_changes_from_collateral():
    scope = [Scope("items", {"id": Ref("it")}), Scope("notes", {"item": Ref("it")})]
    scoped = Contract("owner", require=[Exists("items", {"name": "alpha"}, bind="it")],
                      effects=[Updated("items", {"id": Ref("it")}, set={"owner": "q"})], scope=scope)
    after = snap()
    after["items"]["a"]["owner"] = "q"
    after["items"]["b"]["n"] = 42                                         # someone else's record
    after["notes"]["n9"] = {"id": "n9", "item": "c", "text": "theirs"}    # someone else's note
    verdict = scoped.verify(snap(), after)
    assert verdict.ok and set(verdict.foreign.updated["items"]) == {"b"} and "n9" in verdict.foreign.created["notes"]
    after["items"]["a"]["n"] = 0                                          # but our own record is watched
    after["notes"]["n8"] = {"id": "n8", "item": "a", "text": "ours"}
    assert {(v.pk, v.kind) for v in scoped.verify(snap(), after).violations} == {("a", "collateral"),
                                                                               ("n8", "collateral")}


def test_contract_vocabulary_is_domain_free():
    import step_rl.txn.contract as module

    source = open(module.__file__, encoding="utf-8").read().lower()
    for word in ("cart", "ticket", "order", "product", "shop", "desk"):
        assert word not in source


# -- F3 -------------------------------------------------------------------------------

class World:
    """A tiny system of record whose writes we script."""

    def __init__(self) -> None:
        self.state = snap()
        self.calls = 0

    async def read(self):
        return copy.deepcopy(self.state)


SET_A = Contract("owner a→q", require=[Exists("items", {"name": "alpha"}, bind="it")],
                 effects=[Updated("items", {"id": Ref("it")}, set={"owner": "q"})], ignore=("ts",))
FAST = Settle(timeout=0.3, interval=0.02)


def run(coro):
    return asyncio.run(coro)


def test_refused_never_calls_executor():
    world = World()

    async def executor(_b):
        world.calls += 1
        return Claim(True)

    contract = Contract("ambiguous", require=[Exists("items", {"name": "beta"})], effects=[])
    result = run(run_transaction(contract, executor, world.read, settle=FAST))
    assert result.outcome is Outcome.REFUSED and world.calls == 0 and result.refusal


def test_committed_and_bindings_passed_to_executor():
    world = World()
    seen = {}

    async def executor(bindings):
        seen.update(bindings)
        world.state["items"]["a"]["owner"] = "q"
        return Claim(True)

    result = run(run_transaction(SET_A, executor, world.read, settle=FAST))
    assert result.outcome is Outcome.COMMITTED and seen == {"it": "a"} and not result.claim_mismatch


def test_lost_write_is_no_effect_with_claim_mismatch():
    world = World()

    async def liar(_b):
        return Claim(True, "toast")

    result = run(run_transaction(SET_A, liar, world.read, settle=FAST))
    assert result.outcome is Outcome.NO_EFFECT and result.claim_mismatch


def test_slow_commit_is_awaited():
    world = World()

    async def slow(_b):
        async def land():
            await asyncio.sleep(0.1)
            world.state["items"]["a"]["owner"] = "q"
        asyncio.get_running_loop().create_task(land())
        return Claim(True)

    result = run(run_transaction(SET_A, slow, world.read, settle=Settle(timeout=1.0, interval=0.02)))
    assert result.outcome is Outcome.COMMITTED and result.attempts[0].polls > 1


def test_collateral_is_compensated_and_restoration_verified():
    world = World()

    async def clumsy(_b):
        world.state["items"]["a"]["owner"] = "q"
        world.state["items"]["b"]["n"] = 0
        return Claim(True)

    async def undo(delta, before):
        assert set(delta.updated["items"]) == {"a", "b"}
        world.state = copy.deepcopy(before)

    result = run(run_transaction(SET_A, clumsy, world.read, compensator=undo, settle=FAST))
    assert result.outcome is Outcome.COMPENSATED and result.attempts[0].compensated is True
    assert result.claim_mismatch and world.state == snap()


def test_incomplete_compensation_or_none_escalates():
    world = World()

    async def clumsy(_b):
        world.state["items"]["b"]["n"] = 0
        return Claim(True)

    async def weak_undo(_delta, _before):
        return None

    result = run(run_transaction(SET_A, clumsy, world.read, compensator=weak_undo, settle=FAST))
    assert result.outcome is Outcome.ESCALATED and result.attempts[0].residual
    world2 = World()

    async def clumsy2(_b):
        world2.state["items"]["b"]["n"] = 0
        return Claim(True)

    assert run(run_transaction(SET_A, clumsy2, world2.read, settle=FAST)).outcome is Outcome.ESCALATED


def test_executor_exception_is_a_claim_not_a_crash():
    world = World()

    async def boom(_b):
        world.state["items"]["a"]["owner"] = "q"
        raise RuntimeError("element detached")

    result = run(run_transaction(SET_A, boom, world.read, settle=FAST))
    assert result.outcome is Outcome.COMMITTED and result.claim_mismatch
    assert "RuntimeError" in result.attempts[0].claim.detail


def test_retry_after_clean_rollback():
    world = World()

    async def flaky(_b):
        world.calls += 1
        world.state["items"]["a"]["owner"] = "q"
        if world.calls == 1:
            world.state["items"]["c"]["n"] = -1
        return Claim(True)

    async def undo(_delta, before):
        world.state = copy.deepcopy(before)

    result = run(run_transaction(SET_A, flaky, world.read, compensator=undo, settle=FAST, max_attempts=2))
    assert result.outcome is Outcome.COMMITTED and len(result.attempts) == 2
    assert result.attempts[0].compensated is True


def test_audit_chain_detects_tampering(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    world = World()

    async def ok(_b):
        world.state["items"]["a"]["owner"] = "q"
        return Claim(True)

    run(run_transaction(SET_A, ok, world.read, settle=FAST, audit=log))
    run(run_transaction(SET_A, ok, World().read, settle=FAST, audit=log))
    assert log.verify_chain() == (True, None) and len(log.entries()) == 2
    lines = log.path.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["body"]["outcome"] = "committed-but-edited"
    lines[0] = json.dumps(first, ensure_ascii=False)
    log.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert log.verify_chain() == (False, 0)


def test_foreign_writes_are_neither_compensated_nor_blocking():
    world = World()
    scoped = Contract("owner", require=[Exists("items", {"name": "alpha"}, bind="it")],
                      effects=[Updated("items", {"id": Ref("it")}, set={"owner": "q"})],
                      scope=[Scope("items", {"id": Ref("it")})])

    async def with_colleague(_b):
        world.state["items"]["a"]["owner"] = "q"
        world.state["items"]["c"]["owner"] = "colleague"
        return Claim(True)

    result = run(run_transaction(scoped, with_colleague, world.read, settle=FAST))
    assert result.outcome is Outcome.COMMITTED and result.attempts[0].foreign["updated"]["items"]["c"]
    assert world.state["items"]["c"]["owner"] == "colleague"


def test_wilson_interval_bounds():
    assert wilson(0, 30)[0] == 0.0 and 0.10 < wilson(0, 30)[1] < 0.13
    lo, hi = wilson(30, 30)
    assert hi == 1.0 and 0.87 < lo < 0.90
    assert wilson(0, 0) == (0.0, 1.0)
