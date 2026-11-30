"""AR039: tests written from mutation-probe survivors.

``scripts/mutation_probe.py`` flips one operator at a time in ``step_rl/txn`` and
reruns the fast tests.  The first honest run left 89 of 314 mutants alive: the
code ran, but nothing would have noticed it being wrong.  Each test below pins
behaviour that at least one surviving mutant changed.  (Mutants that cannot
change behaviour are marked ``# no-mutate`` in the source instead.)
"""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import inspect
import json

import pytest

from step_rl.txn import (
    AuditLog,
    Claim,
    Contract,
    Created,
    Deleted,
    Exists,
    Handoff,
    Key,
    Outcome,
    ReadPlan,
    Ref,
    Scope,
    Settle,
    Updated,
    Write,
    WriteFence,
    digest,
    one_of,
    plan_for,
    run_transaction,
)
from step_rl.txn import plan as plan_module
from step_rl.txn.audit import GENESIS, _hash
from step_rl.txn.contract import _UNBOUND, matches, mismatches
from step_rl.txn.fence import FenceEvent
from step_rl.txn.handoff import candidates_for, describe_changes
from step_rl.txn.record import RequestRecorder, draft_contract, field_names

FAST = Settle(timeout=0.02, interval=0.005)


def run(coro):
    return asyncio.run(coro)


# -- hashes are a compatibility contract: old audit files must keep verifying ------------------------------


def test_digest_and_audit_hash_are_pinned_for_non_ascii_data():
    assert digest({"items": {"1": {"id": 1, "name": "中文", "n": None}}}) == "f9c478f2afc4998a"
    assert _hash(GENESIS, {"intent": "关闭 α", "n": 1}) == "7f3a094289288d84"


def test_audit_log_creates_parent_directories_and_stores_text_unescaped(tmp_path):
    log = AuditLog(tmp_path / "a" / "b" / "audit.jsonl")
    first = log.append({"intent": "关闭工单"})
    second = log.append({"intent": "second"})
    text = log.path.read_text(encoding="utf-8")
    assert "关闭工单" in text and "\\u" not in text
    assert [e["hash"] for e in log.entries()] == [first, second]
    assert log.entries()[1]["prev"] == first and log.entries()[0]["prev"] == GENESIS
    assert log.verify_chain() == (True, None)


def test_audit_chain_detects_edit_reorder_and_deletion(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    for n in range(4):
        log.append({"n": n})
    lines = log.path.read_text(encoding="utf-8").splitlines()

    def broken(new_lines):
        log.path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        return log.verify_chain()

    assert broken(lines) == (True, None)
    assert broken([lines[0], lines[1].replace('"n": 1', '"n": 9'), *lines[2:]]) == (False, 1)
    assert broken([lines[1], lines[0], *lines[2:]])[0] is False
    assert broken([lines[0], *lines[2:]]) == (False, 1)  # a deleted entry
    assert AuditLog(tmp_path / "missing.jsonl").entries() == []


# -- plan -------------------------------------------------------------------------------------------------------


def contract_for_plan() -> Contract:
    item = Ref("it")
    return Contract("x", require=[Exists("items", {"name": "alpha"}, bind="it")],
                    effects=[Updated("items", {"id": item}, {"status": "closed"})],
                    scope=[Scope("items", {"id": item}), Scope("notes", {"item": item})])


def test_a_plan_is_scoped_only_when_past_resolution_and_a_scope_exists():
    rule = (("items", {"id": "1"}),)
    assert ReadPlan("verify", {"it": "1"}, rule).scoped
    assert not ReadPlan("verify", {}, ()).scoped  # no scope: read everything
    assert not ReadPlan("resolve", {}, rule).scoped  # resolution happens before anything is bound
    assert ReadPlan("verify", {}, rule).rules() == rule
    assert ReadPlan("resolve", {}, rule, (("items", {"name": "a"}),)).rules() == (("items", {"name": "a"}),)


def test_equals_keeps_plain_equality_and_drops_predicates_and_unbound_references():
    plan = ReadPlan("resolve", require=(("items", {"name": "alpha", "p": lambda v: v > 1, "r": _UNBOUND,
                                                   "k": Key("7"), "ref": Ref("x")}),))
    assert plan.equals("items") == [{"name": "alpha", "k": "7"}]
    assert plan.equals("elsewhere") == []


def test_unscoped_plan_wants_everything_and_scoped_plan_only_its_rules():
    full = {"items": {"1": {"id": 1}, "2": {"id": 2}}, "notes": {"n": {"id": "n", "item": 2}}}
    assert ReadPlan("resolve").wants("items", {"id": 9}) and ReadPlan("resolve").trim(full) is full
    plan = plan_for(contract_for_plan(), "verify", {"it": "2"})
    assert plan.wants("items", {"id": 2}) and not plan.wants("items", {"id": 1})
    assert plan.wants("notes", {"item": 2}) and not plan.wants("other", {"id": 2})
    assert plan.collections() == {"items", "notes"} and ReadPlan("resolve").collections() == set()
    assert plan.trim(full) == {"items": {"2": {"id": 2}}, "notes": {"n": {"id": "n", "item": 2}}}


def test_plan_detection_survives_callables_without_a_signature():
    def odd(*_a):
        return {}

    odd.__signature__ = "not a signature"  # inspect.signature raises TypeError
    assert plan_module.accepts_plan(odd) is False
    assert plan_module.accepts_plan(lambda: {}) is False
    assert plan_module.accepts_plan(lambda plan: {}) is True
    assert plan_module.accepts_plan(lambda *a: {}) is True


def test_plan_is_immutable_and_describes_itself():
    plan = plan_for(contract_for_plan(), "verify", {"it": "1"})
    with pytest.raises(dataclasses.FrozenInstanceError):
        plan.phase = "x"
    shown = ReadPlan("verify", {"a": "1"}, (("items", {"p": lambda v: True, "id": Key("3")}),)).to_dict()
    assert shown["scope"] == [{"collection": "items", "where": {"p": "<predicate>", "id": "3"}}]


# -- contract ----------------------------------------------------------------------------------------------------


def test_contract_vocabulary_is_immutable():
    for obj in (Exists("c", {}), Created("c"), Updated("c", {}, {}), Deleted("c", {}), Write("/p"), Scope("c"),
                Ref("r"), FenceEvent(0.0, "POST", "/x", True), ReadPlan("verify")):
        with pytest.raises(dataclasses.FrozenInstanceError):
            obj.collection = "other" if hasattr(obj, "collection") else None
            obj.name = "other"


def test_predicates_decide_matches_and_explain_themselves():
    where = {"prio": lambda v: v is not None and v > 2, "name": "a"}
    assert matches({"prio": 3, "name": "a"}, where)
    assert not matches({"prio": 1, "name": "a"}, where) and not matches({"prio": None, "name": "a"}, where)
    assert mismatches({"prio": 3, "name": "a"}, where) == []
    reasons = mismatches({"prio": 1, "name": "a"}, where)
    assert reasons == ["prio: 1 fails the predicate"]
    assert mismatches({"x": 1}, {"x": _UNBOUND}) == ["x: reference is unbound"]
    assert not matches({"x": 1}, {"x": _UNBOUND})


def test_type_hint_only_for_same_text_with_a_different_type():
    same_text = mismatches({"owner": "7"}, {"owner": 7})[0]
    assert "same text, different type" in same_text
    assert "different type" not in mismatches({"owner": "8"}, {"owner": 7})[0]  # different text
    assert "different type" not in mismatches({"owner": None}, {"owner": 7})[0]  # missing, not mistyped
    assert "different type" not in mismatches({"owner": 7}, {"owner": 8})[0]  # same type


def test_one_of_accepts_only_the_listed_values():
    pick = one_of(1, "a")
    assert pick(1) and pick("a") and not pick(2) and not pick(None)


def test_split_defaults_to_the_bindings_resolved_on_the_before_snapshot():
    contract = contract_for_plan()
    before = {"items": {"1": {"id": 1, "name": "alpha", "status": "open"},
                        "2": {"id": 2, "name": "beta", "status": "open"}}, "notes": {}}
    after = copy.deepcopy(before)
    after["items"]["1"]["status"] = "closed"
    after["items"]["2"]["status"] = "closed"
    watched, foreign = contract.split(before, after)  # it -> "1" resolved from `before`
    assert set(watched.updated["items"]) == {"1"} and set(foreign.updated["items"]) == {"2"}
    watched, foreign = contract.split(before, after, {"it": "2"})  # explicit bindings win
    assert set(watched.updated["items"]) == {"2"} and set(foreign.updated["items"]) == {"1"}
    verdict = contract.verify(before, after)  # and verify resolves them the same way
    assert verdict.ok and set(verdict.foreign.updated["items"]) == {"2"}


def test_missing_effect_reports_the_actual_values_found():
    contract = contract_for_plan()
    before = {"items": {"1": {"id": 1, "name": "alpha", "status": "open"}}, "notes": {}}
    after = copy.deepcopy(before)
    verdict = contract.verify(before, after)
    assert not verdict.ok and "actual {'1': {'status': 'open'}}" in verdict.violations[0].detail
    del after["items"]["1"]  # the target vanished: the report must still be produced
    gone = contract.verify(before, after)
    assert "actual {'1': {'status': None}}" in gone.violations[0].detail


# -- fence -------------------------------------------------------------------------------------------------------


def test_a_fresh_fence_is_not_armed_and_blocked_writes_explain_themselves():
    fence = WriteFence("http://app")
    assert fence.armed is False
    assert fence.decide("POST", "http://app/anything") == (True, "")  # unarmed: transparent
    fence.arm([Write("/items/{item}/update/")], {"item": "7"})
    assert fence.armed
    fence.disarm()
    assert not fence.armed
    event = FenceEvent(0.0, "POST", "/x", False, "not declared")
    assert "WRITE BLOCKED" in event.message() and "not declared" in event.message()
    assert event.to_dict() == {"method": "POST", "path": "/x", "allowed": False, "reason": "not declared"}


def test_json_block_body_carries_the_event_message_and_keeps_non_ascii():
    import step_rl.txn.fence as fence_module

    source = inspect.getsource(fence_module)
    assert "FenceEvent(0, method, path, False, reason).message()" in source  # the body is built as a blocked event
    fence = WriteFence("http://app")
    fence.arm([Write("/ok")], {})

    class Request:
        method, url, resource_type, headers = "POST", "http://app/nope", "fetch", {}

    class Route:
        request = Request()
        fulfilled = None

        async def fulfill(self, **kw):
            self.fulfilled = kw

        async def fallback(self):
            raise AssertionError("must not forward")

    route = Route()
    run(fence._handle(route))
    body = json.loads(route.fulfilled["body"])
    assert route.fulfilled["status"] == 409 and body["error"] == "write_blocked" and body["retry"] is False
    assert body["message"].startswith("WRITE BLOCKED") and "POST /nope" in body["message"]


# -- the shell ------------------------------------------------------------------------------------------------------


class World:
    def __init__(self, state):
        self.state, self.reads = state, 0

    async def read(self, plan=None):
        self.reads += 1
        return copy.deepcopy(self.state)


def small_world():
    return {"items": {"1": {"id": 1, "name": "alpha", "status": "open"}}, "notes": {}}


def close_alpha() -> Contract:
    item = Ref("it")
    return Contract("close alpha", require=[Exists("items", {"name": "alpha"}, bind="it")],
                    effects=[Updated("items", {"id": item}, {"status": "closed"})],
                    scope=[Scope("items", {"id": item})], writes=[Write("/items/{it}/update/")])


def test_event_stream_reports_configuration_and_preconditions_truthfully():
    events = []

    async def ok(_b):
        world.state["items"]["1"]["status"] = "closed"
        return Claim(True)

    world = World(small_world())

    async def planned_read(plan):
        return await world.read(plan)

    async def compensator(delta, before):
        return None

    run(run_transaction(close_alpha(), ok, planned_read, settle=FAST, on_event=events.append,
                        compensator=compensator, repair=True))
    start = events[0]
    assert start["compensator"] is True and start["repair"] is True and start["pushdown"] is True
    assert start["fence"] is False and start["watch"] is None
    pre = next(e for e in events if e["type"] == "preconditions")
    assert pre["ok"] is True and pre["bindings"] == {"it": "1"} and pre["refusal"] == []

    events.clear()
    async def whole_state():  # a reader that takes no plan reads everything
        return await world.read()

    run(run_transaction(close_alpha(), ok, whole_state, settle=FAST, on_event=events.append))
    assert events[0]["compensator"] is False and events[0]["pushdown"] is False

    events.clear()
    refusing = World({"items": {}, "notes": {}})
    run(run_transaction(close_alpha(), ok, refusing.read, settle=FAST, on_event=events.append))
    pre = next(e for e in events if e["type"] == "preconditions")
    assert pre["ok"] is False and pre["refusal"]


def test_refusal_reads_once_and_never_does_the_scoped_baseline_read():
    world = World({"items": {}, "notes": {}})

    async def planned_read(plan):
        return await world.read(plan)

    result = run(run_transaction(close_alpha(), lambda b: (_ for _ in ()).throw(AssertionError("ran")),
                                 planned_read, settle=FAST))
    assert result.outcome is Outcome.REFUSED and world.reads == 1


def test_state_events_only_when_something_changed_during_execution():
    world = World(small_world())
    events = []

    async def quiet(_b):
        await asyncio.sleep(0.03)
        world.state["items"]["1"]["status"] = "closed"
        return Claim(True)

    run(run_transaction(close_alpha(), quiet, world.read, settle=FAST, watch=0.005, on_event=events.append))
    states = [e for e in events if e["type"] == "state"]
    assert len(states) <= 1  # unchanged polls emit nothing; the one change emits one
    assert all(e["delta"]["updated"] for e in states)


def test_settle_waits_for_a_slow_commit_but_gives_up_on_settled_damage():
    # slow commit: the effect shows up on the third read
    world = World(small_world())
    calls = {"n": 0}

    async def slow_read(plan=None):
        calls["n"] += 1
        if calls["n"] == 4:  # resolve, then three settle polls
            world.state["items"]["1"]["status"] = "closed"
        return copy.deepcopy(world.state)

    async def noop(_b):
        return Claim(True)

    slow = run(run_transaction(close_alpha(), noop, slow_read, settle=Settle(timeout=1.0, interval=0.005)))
    assert slow.outcome is Outcome.COMMITTED and slow.attempts[0].polls >= 2

    # damage that has already settled: stop polling as soon as two reads agree
    world2 = World(small_world())

    async def damaging(_b):
        world2.state["items"]["1"].update(status="closed", name="alpha")
        world2.state["items"]["1"]["extra"] = "oops"  # collateral
        return Claim(True)

    result = run(run_transaction(close_alpha(), damaging, world2.read, settle=Settle(timeout=5.0, interval=0.005)))
    assert result.outcome is Outcome.ESCALATED and result.attempts[0].polls == 2


def test_irreversible_notes_mark_the_attempt_as_not_compensated():
    world = World(small_world())

    async def executor(_b):
        world.state["items"]["1"]["status"] = "closed"
        world.state["items"]["1"]["extra"] = 1
        return Claim(True)

    async def compensator(delta, before):
        world.state["items"]["1"].pop("extra", None)
        world.state["items"]["1"]["status"] = "open"
        return ["an e-mail was sent"]

    result = run(run_transaction(close_alpha(), executor, world.read, settle=FAST, compensator=compensator))
    assert result.outcome is Outcome.ESCALATED
    assert result.attempts[0].compensated is False
    assert result.attempts[0].residual == {"irreversible": ["an e-mail was sent"]}


# -- hand-off wording is part of the product --------------------------------------------------------------------


def verdict_for(before, after, contract):
    return contract.verify(before, after)


def test_hand_off_describes_created_deleted_duplicate_foreign_and_concurrent_changes():
    item = Ref("it")
    contract = Contract("c", require=[Exists("items", {"name": "alpha"}, bind="it")],
                        effects=[Updated("items", {"id": item}, {"status": "closed"}),
                                 Created("notes", {"item": item, "text": "done"})],
                        scope=[Scope("items", {"id": item}), Scope("notes", {"item": item})])
    before = {"items": {"1": {"id": 1, "name": "alpha", "status": "open"},
                        "2": {"id": 2, "name": "beta", "status": "open"}},
              "notes": {"n0": {"id": "n0", "item": 1, "text": "old"}}}
    after = copy.deepcopy(before)
    after["items"]["1"]["status"] = "closed"
    after["notes"]["n1"] = {"id": "n1", "item": 1, "text": "done"}  # declared
    after["notes"]["n2"] = {"id": "n2", "item": 1, "text": "done"}  # duplicate
    after["notes"]["n3"] = {"id": "n3", "item": 1, "text": "stray"}  # undeclared
    del after["notes"]["n0"]  # undeclared delete
    after["items"]["2"]["status"] = "closed"  # foreign
    verdict = contract.verify(before, after)
    concurrent = {"updated": {"items": {"1": {"priority": [3, 1]}}}}
    changes = describe_changes(verdict, Handoff(names={"items": "条目"}), concurrent)
    by_kind = {}
    for c in changes:
        by_kind.setdefault(c.kind, []).append(c.text)
    assert any("新建notes n1（声明的改动）" in t for t in by_kind["effect"])
    assert any("的「status」：'open' → 'closed'（声明的改动）" in t for t in by_kind["effect"])
    assert any("n2 是重复写入" in t for t in by_kind["duplicate"])
    assert any(t.startswith("多出了notes n3") for t in by_kind["collateral"])
    assert any(t.startswith("删除了notes n0") for t in by_kind["collateral"])
    assert any("作用域外的条目 2 有改动" in t for t in by_kind["foreign"])
    assert any("条目 1 的「priority」改成了 1" in t for t in by_kind["concurrent"])
    # a declared delete reads as an effect, not as collateral
    gone = Contract("d", require=[Exists("items", {"name": "alpha"}, bind="it")],
                    effects=[Deleted("items", {"id": item})], scope=[Scope("items", {"id": item})])
    after2 = copy.deepcopy(before)
    del after2["items"]["1"]
    texts = [c for c in describe_changes(gone.verify(before, after2), Handoff())]
    assert [c.kind for c in texts] == ["effect"] and texts[0].text.startswith("删除items 1（声明的改动）")


def test_hand_off_missing_effect_and_value_rendering():
    contract = close_alpha()
    before = small_world()
    verdict = contract.verify(before, copy.deepcopy(before))
    changes = describe_changes(verdict, Handoff(link=lambda c, pk: f"/{c}/{pk}/"))
    assert [c.kind for c in changes] == ["missing"] and changes[0].text.startswith("没有生效：")
    assert changes[0].link == "/items/1/"
    labelled = Handoff(labels={"items.status": {1: "Open", "7": "Done"}})
    from step_rl.txn.handoff import _value
    assert _value(labelled, "items", "status", 1) == "1（Open）"
    assert _value(labelled, "items", "status", 7) == "7（Done）"  # text keys match integer values too
    assert _value(labelled, "items", "status", 2) == "2"
    assert _value(labelled, "items", "status", None) == "空" and _value(labelled, "items", "n", "") == "空"
    assert _value(Handoff(), "items", "n", "x") == "'x'" and _value(Handoff(), "items", "n", 0) == "0"
    assert Handoff(link=lambda c, p: 1 / 0).link and describe_changes(verdict, Handoff(link=lambda c, p: 1 / 0))


def test_bundle_headline_and_reasons_distinguish_the_ways_a_run_can_stop():
    item = Ref("it")
    contract = Contract("c", require=[Exists("items", {"name": "alpha"}, bind="it")],
                        effects=[Updated("items", {"id": item}, {"status": "closed"})],
                        scope=[Scope("items", {"id": item})])
    twins = {"items": {"1": {"id": 1, "name": "alpha", "owner": "p"}, "2": {"id": 2, "name": "alpha", "owner": "q"}}}
    result = run(run_transaction(contract, lambda b: (_ for _ in ()).throw(AssertionError), World(twins).read,
                                 settle=FAST, handoff=Handoff()))
    bundle = result.handoff
    assert bundle.headline.startswith("未执行：目标不唯一，找到 2 条")
    assert [c.pk for c in bundle.candidates] == ["1", "2"]
    assert {"name", "owner"} <= set(bundle.candidates[0].fields)  # the asked-for field and the one that differs
    md = bundle.to_markdown()
    assert "**候选记录**" in md and "- items 1：name=alpha，id=1，owner=p" in md and "**下一步**\n1. " in md

    none = run(run_transaction(contract, lambda b: (_ for _ in ()).throw(AssertionError),
                               World({"items": {"1": {"id": 1, "name": "alpho"}}}).read, settle=FAST,
                               handoff=Handoff()))
    assert none.handoff.headline == "未执行：在系统里找不到任务指向的记录"
    assert none.handoff.candidates == []  # one field, one miss: more than half wrong, so nothing is "close"
    two = Contract("c", require=[Exists("items", {"name": "alpha", "owner": "p"}, bind="it")])
    rows = {"items": {"1": {"id": 1, "name": "alpha", "owner": "q"}, "2": {"id": 2, "name": "x", "owner": "y"}}}
    near = candidates_for(two, rows, Handoff())
    assert [(c.pk, c.why) for c in near] == [("1", ["owner: expected 'p' (str), got 'q' (str)"])]  # half wrong is still close; both wrong is not
    assert near[0].fields == {"name": "alpha", "owner": "q"}

    # escalated without a compensator, with a blocked write and an irreversible note
    world = World(small_world())
    fence = WriteFence("http://app")

    async def messy(_b):
        fence.decide("POST", "http://app/elsewhere")  # blocked
        world.state["items"]["1"].update(status="closed", extra=1)
        return Claim(True)

    esc = run(run_transaction(close_alpha(), messy, world.read, settle=FAST, fence=fence, handoff=Handoff()))
    assert esc.outcome is Outcome.ESCALATED
    reasons = " ".join(esc.handoff.reasons)
    assert "没有配置补偿器" in reasons and "围栏拦下了 1 次" in reasons and "契约没有声明的改动" in reasons
    assert "声明的效果没有完全出现" not in reasons
    assert esc.handoff.headline == "需要人工处理：有 1 处改动无法自动确认或恢复"
    assert "**被围栏拦下的写入**" in esc.handoff.to_markdown()

    missing = World(small_world())

    async def does_nothing_visible(_b):
        missing.state["items"]["1"]["extra"] = 1  # something changed, but not the effect
        return Claim(True)

    miss = run(run_transaction(close_alpha(), does_nothing_visible, missing.read, settle=FAST,
                               handoff=Handoff()))
    assert any("声明的效果没有完全出现" in r for r in miss.handoff.reasons)

def test_residual_after_a_failed_compensation_is_reported_and_irreversible_is_not_a_residual():
    world = World(small_world())

    async def executor(_b):
        world.state["items"]["1"].update(status="closed", extra=1)
        return Claim(True)

    async def useless(delta, before):
        return ["cannot undo the e-mail"]

    result = run(run_transaction(close_alpha(), executor, world.read, settle=FAST, compensator=useless,
                                 handoff=Handoff()))
    reasons = result.handoff.reasons
    assert any("部分影响无法撤回" in r for r in reasons)
    assert any("补偿后系统仍与执行前不一致" in r for r in reasons)  # the item is still changed
    assert result.handoff.irreversible == ["cannot undo the e-mail"]
    assert any("联系受影响的人" in a for a in result.handoff.actions)


def test_links_name_the_bound_record_only_when_the_integration_can_build_one():
    world = World(small_world())

    async def bad(_b):
        world.state["items"]["1"]["extra"] = 1
        return Claim(True)

    with_link = run(run_transaction(close_alpha(), bad, world.read, settle=FAST,
                                    handoff=Handoff(link=lambda c, pk: f"/{c}/{pk}/", names={"items": "条目"})))
    assert with_link.handoff.links == [{"label": "条目 1", "url": "/items/1/"}]
    world.state["items"]["1"].pop("extra")
    without = run(run_transaction(close_alpha(), bad, world.read, settle=FAST, handoff=Handoff()))
    assert without.handoff.links == []


# -- recording ------------------------------------------------------------------------------------------------------


def test_recorder_keeps_only_same_origin_mutations_of_page_kind_and_never_values():
    class Request:
        def __init__(self, method, url, rtype="document", body=""):
            self.method, self.url, self.resource_type, self.post_data = method, url, rtype, body

    rec = RequestRecorder("http://app/")
    seen = [Request("POST", "http://app/items/1/update/", body="status=3&csrfmiddlewaretoken=zzz&note=hello"),
            Request("GET", "http://app/items/"), Request("POST", "http://other/x"),
            Request("POST", "http://app/logo.png", "image"), Request("PUT", "http://app/api/1/", "fetch",
                                                                      json.dumps({"b": 1, "a": 2})),
            Request("DELETE", "http://app/api/2/", "xhr"), Request("PATCH", "http://app/api/3/", "other")]
    for r in seen:
        rec.observe(r)
    assert [(r.method, r.path) for r in rec.requests] == [
        ("POST", "/items/1/update/"), ("PUT", "/api/1/"), ("DELETE", "/api/2/"), ("PATCH", "/api/3/")]
    assert rec.requests[0].fields == ("note", "status")  # sorted, no csrf token, no values
    assert rec.requests[1].fields == ("a", "b") and field_names("{not json") == ()
    assert field_names("") == () and field_names("a=1&a=2&b=") == ("a", "b")

    class Boom:
        method, url, resource_type = "POST", "http://app/x", ""

        @property
        def post_data(self):
            raise RuntimeError("binary body")

    rec.observe(Boom())
    assert rec.requests[-1].fields == ()


def world_for_draft():
    before = {"tickets": {"7": {"id": 7, "title": "VPN down", "status": 1, "priority": 2,
                                "modified": "2026-01-01T10:00:00", "due_date": "2026-02-01T09:00:00"},
                          "8": {"id": 8, "title": "Printer", "status": 1, "priority": 2, "modified": "2026-01-01T10:00:00",
                                "due_date": None}},
              "followups": {}, "users": {"2": {"id": 2, "name": "li"}}}
    after = copy.deepcopy(before)
    after["tickets"]["7"].update(status=3, modified="2026-01-02T11:00:00", due_date="2026-03-01T09:00:00")
    after["followups"]["f1"] = {"id": "f1", "ticket": 7, "author": 2, "comment": "Restarted the gateway, fixed.",
                                "date": "2026-01-02T11:00:00"}
    return before, after


def test_draft_identifies_effects_scope_noise_and_writes():
    before, after = world_for_draft()
    from step_rl.txn.record import RecordedRequest
    draft = draft_contract(before, after, [RecordedRequest("POST", "http://app/tickets/7/update/", ("status",)),
                                           RecordedRequest("POST", "http://app/tickets/7/update/", ("status",))],
                           intent="resolve")
    c = draft.contract
    assert draft.ok, draft.checks
    assert c.ignore == ("modified",)  # bookkeeping by name; due_date is business data and stays
    update = next(e for e in c.effects if isinstance(e, Updated))
    assert update.set == {"due_date": "2026-03-01T09:00:00", "status": 3} and update.where == {"id": Ref("ticket")}
    created = next(e for e in c.effects if isinstance(e, Created))
    # `author: 2` is no link: its name matches no collection, so it stays a literal
    assert created.where == {"ticket": Ref("ticket"), "author": 2, "comment": "Restarted the gateway, fixed."}
    assert [r.where for r in c.require] == [{"title": "VPN down"}]
    assert {(s.collection, tuple(s.where)) for s in c.scope} == {("tickets", ("id",)), ("followups", ("ticket",))}
    assert [(w.method, w.path, w.count) for w in c.writes] == [("POST", "/tickets/{ticket}/update/", 2)]
    text = " ".join(draft.notes)
    assert "ignored as bookkeeping" in text and "literal text(s) came from this run" in text

def test_draft_names_deleted_records_and_warns_about_what_it_cannot_know():
    before = {"items": {"1": {"id": 1, "name": "alpha"}, "2": {"id": 2, "name": "beta"}}, "empty": {}}
    after = {"items": {"2": {"id": 2, "name": "beta"}}, "empty": {}}
    draft = draft_contract(before, after, [])
    gone = next(e for e in draft.contract.effects if isinstance(e, Deleted))
    assert gone.where == {"id": Ref("item")} and draft.ok, draft.checks
    notes = " ".join(draft.notes)
    assert "['empty'] had no records in the recording" in notes
    # an unnamed record falls back to its id and says so
    anon = draft_contract({"things": {"1": {"id": 1}}}, {"things": {"1": {"id": 1, "x": 1}}})
    assert anon.contract.require[0].where == {"id": 1} and "no unique business key" in " ".join(anon.notes)
    # a write that names no bound record is flagged
    from step_rl.txn.record import RecordedRequest
    flagged = draft_contract(before, after, [RecordedRequest("POST", "http://app/logout/")])
    assert "names no bound record" in " ".join(flagged.notes)
    # two records bound from one collection get distinct names
    two = draft_contract({"items": {"1": {"id": 1, "name": "a"}, "2": {"id": 2, "name": "b"}}},
                         {"items": {"1": {"id": 1, "name": "a", "s": 1}, "2": {"id": 2, "name": "b", "s": 1}}})
    assert [r.bind for r in two.contract.require] == ["item", "item2"]


def test_draft_foreign_key_rules():
    before = {"items": {"3": {"id": 3, "name": "alpha"}}, "users": {"3": {"id": 3, "name": "li"}},
              "notes": {}}
    after = copy.deepcopy(before)
    after["items"]["3"]["status"] = "x"
    after["notes"]["n"] = {"id": "n", "item_id": 3, "owner": 3, "text": "short"}
    c = draft_contract(before, after).contract
    created = next(e for e in c.effects if isinstance(e, Created))
    # `owner: 3` equals users' key 3 but is not named after it: a value match alone is no link
    assert created.where["item_id"] == Ref("item") and created.where["owner"] == 3
    after_user = copy.deepcopy(before)
    after_user["items"]["3"]["status"] = "x"
    after_user["notes"]["n"] = {"id": "n", "item": 3, "user": 3, "text": "short"}
    linked = next(e for e in draft_contract(before, after_user).contract.effects if isinstance(e, Created))
    assert linked.where["user"] == Ref("user")  # named after the collection and holding one of its keys
    after2 = copy.deepcopy(before)
    after2["items"]["3"]["status"] = "x"
    after2["notes"]["n"] = {"id": "n", "item": True, "text": "t", "uuid": "0123456789abcdef0123"}
    c2 = draft_contract(before, after2).contract
    created2 = next(e for e in c2.effects if isinstance(e, Created))
    assert "item" not in {k for k, v in created2.where.items() if isinstance(v, Ref)}  # a bool is no key
    assert "uuid" not in created2.where  # minted per record: cannot be declared up front
    assert any(len(s.where) == 1 for s in c2.scope)


def test_generated_source_round_trips_counts_and_is_valid_python():
    before = {"items": {"1": {"id": 1, "name": "alpha"}}, "notes": {}}
    after = copy.deepcopy(before)
    after["items"]["1"]["status"] = "closed"
    after["notes"]["a"] = {"id": "a", "item": 1, "text": "done"}
    after["notes"]["b"] = {"id": "b", "item": 1, "text": "done"}  # two identical records: count=2
    from step_rl.txn.record import RecordedRequest
    draft = draft_contract(before, after, [RecordedRequest("POST", "http://app/x/1/", ()),
                                           RecordedRequest("POST", "http://app/x/1/", ())])
    assert "count=2" in draft.source
    namespace: dict = {}
    exec(compile(draft.source, "draft", "exec"), namespace)  # noqa: S102 - generated by us, checked here
    rebuilt = namespace["contract"]()
    assert rebuilt.verify(before, after).ok
    exactly_one = draft_contract(before, {**after, "notes": {"a": after["notes"]["a"]}})
    assert "count=" not in "".join(line for line in exactly_one.source.splitlines() if "Created" in line)


# -- second batch: what the 30 remaining survivors of the first rerun still changed ---------------------------


def test_violation_is_immutable():
    from step_rl.txn.contract import Violation

    with pytest.raises(dataclasses.FrozenInstanceError):
        Violation("missing", "items").kind = "x"


def test_audit_hash_does_not_depend_on_key_order():
    assert _hash(GENESIS, {"b": 1, "a": 2}) == _hash(GENESIS, {"a": 2, "b": 1})


def test_watcher_reports_real_changes_but_not_changes_to_ignored_fields():
    world = World({"items": {"1": {"id": 1, "name": "alpha", "status": "open", "modified": "t0"}}, "notes": {}})
    contract = dataclasses.replace(close_alpha(), ignore=("modified",))
    events = []

    async def executor(_b):
        await watcher_reads(world, world.reads + 2)
        world.state["items"]["1"]["modified"] = "t1"  # bookkeeping only
        await watcher_reads(world, world.reads + 3)
        world.state["items"]["1"]["status"] = "closed"  # the real change
        await watcher_reads(world, world.reads + 3)
        return Claim(True)

    run(run_transaction(contract, executor, world.read, settle=FAST, watch=0.002, on_event=events.append))
    seen = [e["delta"] for e in events if e["type"] == "state"]
    assert seen, "the real change must be reported"
    assert all("modified" not in json.dumps(d) for d in seen)
    assert any("status" in json.dumps(d) for d in seen)


def test_markdown_lists_only_changes_that_need_checking_and_not_declared_effects():
    world = World(small_world())

    async def executor(_b):
        world.state["items"]["1"].update(status="closed", extra=1)
        return Claim(True)

    bundle = run(run_transaction(close_alpha(), executor, world.read, settle=FAST, handoff=Handoff())).handoff
    md = bundle.to_markdown()
    section = md.split("**需要核对的改动**")[1].split("**")[0]
    assert "extra" in section and "声明的改动" not in section


def test_candidates_use_earlier_bindings_and_never_bind_a_non_unique_match():
    item = Ref("it")
    rows = {"items": {"1": {"id": 1, "name": "alpha"}},
            "notes": {"n": {"id": "n", "item": 1, "text": "y"}}}
    contract = Contract("c", require=[Exists("items", {"name": "alpha"}, bind="it"),
                                      Exists("notes", {"item": item, "text": "x"})])
    near = candidates_for(contract, rows, Handoff())
    assert [(c.collection, c.pk, c.why) for c in near] == [
        ("notes", "n", ["text: expected 'x' (str), got 'y' (str)"])]  # `item` resolved to 1 and matched

    many = {"items": {"1": {"id": 1, "name": "a", "z": 0}, "2": {"id": 2, "name": "a", "z": 0}},
            "notes": {"n": {"id": "n", "item": 1, "text": "x"}}}
    pair = Contract("c", require=[Exists("items", {"name": "a"}, count=2, bind="two"),
                                  Exists("notes", {"item": Ref("two"), "text": "x"})])
    why = candidates_for(pair, many, Handoff())[0].why
    assert any("unbound" in w for w in why)  # a count-2 match binds nothing


def test_ambiguous_candidates_show_exactly_the_asked_for_and_the_differing_fields():
    rows = {"items": {"1": {"id": 1, "name": "alpha", "zone": "z", "modified": "a", "owner": "p"},
                      "2": {"id": 2, "name": "alpha", "zone": "z", "modified": "b", "owner": "q"}}}
    contract = Contract("c", require=[Exists("items", {"name": "alpha"})], ignore=("modified",))
    shown = candidates_for(contract, rows, Handoff())
    assert [list(c.fields) for c in shown] == [["name", "id", "owner"]] * 2  # not zone (equal), not modified (ignored)


def test_incomplete_effect_is_not_reported_as_collateral_and_compensator_wording_is_exact():
    world = World(small_world())
    item = Ref("it")
    half = Contract("c", require=[Exists("items", {"name": "alpha"}, bind="it")],
                    effects=[Updated("items", {"id": item}, {"status": "closed"}),
                             Created("notes", {"item": item, "text": "done"})],
                    scope=[Scope("items", {"id": item}), Scope("notes", {"item": item})])

    async def only_half(_b):
        world.state["items"]["1"]["status"] = "closed"  # the note never appears
        return Claim(True)

    result = run(run_transaction(half, only_half, world.read, settle=FAST, handoff=Handoff()))
    assert result.handoff is not None, result.outcome
    reasons = " ".join(result.handoff.reasons)
    assert "声明的效果没有完全出现" in reasons and "契约没有声明的改动" not in reasons
    assert result.handoff.headline == "需要人工处理：有 1 处改动无法自动确认或恢复"

    # a compensator that ran (and left only an irreversible note) is not "no compensator configured"
    world2 = World(small_world())

    async def executor(_b):
        world2.state["items"]["1"].update(status="closed", extra=1)
        return Claim(True)

    async def compensator(delta, before):
        world2.state["items"]["1"].pop("extra")
        world2.state["items"]["1"]["status"] = "open"
        return ["sent a mail"]

    done = run(run_transaction(close_alpha(), executor, world2.read, settle=FAST, compensator=compensator,
                               handoff=Handoff()))
    assert not any("没有配置补偿器" in r for r in done.handoff.reasons)
    # everything was put back; only the e-mail cannot be: that is "irreversible", not "still inconsistent"
    assert not any("补偿后系统仍与执行前不一致" in r for r in done.handoff.reasons)
    assert any("部分影响无法撤回" in r for r in done.handoff.reasons)


def test_draft_handles_records_whose_primary_key_is_not_called_id():
    before = {"tickets": {"7": {"number": 7, "kind": "x"}, "8": {"number": 8, "kind": "x"}},
              "gone": {"3": {"id": 5, "code": 3, "kind": "y"}, "4": {"id": 6, "code": 4, "kind": "y"}}}
    after = copy.deepcopy(before)
    after["tickets"]["7"]["status"] = "done"
    del after["gone"]["3"]
    draft = draft_contract(before, after)
    update = next(e for e in draft.contract.effects if isinstance(e, Updated))
    deleted = next(e for e in draft.contract.effects if isinstance(e, Deleted))
    assert update.where == {"number": Ref("ticket")} and deleted.where == {"code": Ref("gone")}
    assert {(s.collection, tuple(s.where)) for s in draft.contract.scope} >= {("tickets", ("number",)), ("gone", ("code",))}
    pins = {r.collection: r.where for r in draft.contract.require}
    assert pins == {"tickets": {"number": 7}, "gone": {"id": 5}}  # tickets: no business key, pinned by the pk field
    assert draft.ok, draft.checks


def test_draft_prefers_named_string_keys_and_needs_a_key_that_is_unique_among_all_records():
    rows = {"items": {"1": {"id": 1, "aaa": 10, "bbb": "u1", "title": "T1"},
                      "2": {"id": 2, "aaa": 20, "bbb": "u2", "title": "T2"},
                      "3": {"id": 3, "aaa": 30, "bbb": "u3", "title": "T3"}}}
    after = copy.deepcopy(rows)
    after["items"]["1"]["status"] = "x"
    assert draft_contract(rows, after).contract.require[0].where == {"title": "T1"}  # named keys come first
    plain = {"items": {k: {kk: v for kk, v in r.items() if kk != "title"} for k, r in rows["items"].items()}}
    after2 = copy.deepcopy(plain)
    after2["items"]["1"]["status"] = "x"
    assert draft_contract(plain, after2).contract.require[0].where == {"bbb": "u1"}  # text before numbers


def test_draft_notes_and_names_are_exact_about_links_intent_and_thresholds():
    before = {"items": {"1": {"id": 1, "name": "alpha"}}, "other": {}, "filled": {}}
    after = copy.deepcopy(before)
    after["items"]["1"]["s"] = "x"
    after["filled"]["f"] = {"id": "f", "text": "twelve chars"}  # exactly 12: not 'long' text
    draft = draft_contract(before, after, intent="resolve")
    assert draft.contract.intent == "resolve" and draft_contract(before, after).contract.intent == "recorded task"
    text = " ".join(draft.notes)
    assert "created filled has no link to a bound record" in text
    assert "['other'] had no records" in text and "filled" not in text.split("had no records")[0].split("[")[-1]
    assert "literal text" not in text
    longer = copy.deepcopy(after)
    longer["filled"]["f"]["text"] = "thirteen chars"  # 13: now it is
    assert "literal text" in " ".join(draft_contract(before, longer).notes)
    from step_rl.txn.record import RecordedRequest
    plain = draft_contract(before, after, [RecordedRequest("POST", "http://app/items/1/", ())])
    assert "names no bound record" not in " ".join(plain.notes)


def test_draft_links_need_real_keys_and_real_keys_are_not_booleans():
    before = {"things": {"True": {"id": "True", "name": "t"}}, "notes": {}}
    after = copy.deepcopy(before)
    after["things"]["True"]["s"] = 1
    after["notes"]["n"] = {"id": "n", "thing": True, "text": "x"}
    created = next(e for e in draft_contract(before, after).contract.effects if isinstance(e, Created))
    assert created.where == {"thing": True, "text": "x"}  # True is not the key "True"
    # a child field that is named like the parent but holds unrelated text is not a link
    b2 = {"items": {"1": {"id": 1, "name": "a"}}, "notes": {"x": {"id": "x", "item": "n/a"}}}
    a2 = copy.deepcopy(b2)
    a2["items"]["1"]["s"] = 1
    scopes = {s.collection for s in draft_contract(b2, a2).contract.scope}
    assert "notes" not in scopes


def test_generated_source_marks_repeated_writes_and_only_those():
    before = {"items": {"1": {"id": 1, "name": "alpha"}}}
    after = copy.deepcopy(before)
    after["items"]["1"]["s"] = 1
    from step_rl.txn.record import RecordedRequest
    twice = draft_contract(before, after, [RecordedRequest("POST", "http://app/items/1/", ())] * 2)
    once = draft_contract(before, after, [RecordedRequest("POST", "http://app/items/1/", ())])
    assert "Write('/items/{item}/', 'POST', count=2)" in twice.source
    assert "Write('/items/{item}/', 'POST')," in once.source


def test_missing_effect_detail_carries_the_type_hint_only_when_the_text_matches():
    item = Ref("it")

    def detail(value):
        contract = Contract("c", require=[Exists("items", {"name": "alpha"}, bind="it")],
                            effects=[Updated("items", {"id": item}, {"owner": 7})],
                            scope=[Scope("items", {"id": item})])
        before = {"items": {"1": {"id": 1, "name": "alpha", "owner": 1}}}
        after = {"items": {"1": {"id": 1, "name": "alpha", "owner": value}}}
        return contract.verify(before, after).violations[0].detail

    assert "same text, different type" in detail("7")
    assert "different type" not in detail(8)


def test_blocked_write_body_keeps_non_ascii_readable():
    fence = WriteFence("http://app")
    fence.arm([Write("/ok")], {})

    class Request:
        method, url, resource_type, headers = "POST", "http://app/项目", "fetch", {}

    class Route:
        request = Request()
        fulfilled = None

        async def fulfill(self, **kw):
            self.fulfilled = kw

    route = Route()
    run(fence._handle(route))
    assert "项目" in route.fulfilled["body"] and "\\u" not in route.fulfilled["body"]


def test_headline_counts_every_change_that_needs_a_person():
    world = World(small_world())
    item = Ref("it")
    half = Contract("c", require=[Exists("items", {"name": "alpha"}, bind="it")],
                    effects=[Updated("items", {"id": item}, {"status": "closed"}),
                             Created("notes", {"item": item, "text": "done"})],
                    scope=[Scope("items", {"id": item}), Scope("notes", {"item": item})])

    async def messy(_b):
        world.state["items"]["1"].update(status="closed", extra=1)  # one declared, one collateral; the note is missing
        return Claim(True)

    bundle = run(run_transaction(half, messy, world.read, settle=FAST, handoff=Handoff())).handoff
    assert bundle.headline == "需要人工处理：有 2 处改动无法自动确认或恢复"


def test_a_concurrent_edit_reaches_the_hand_off_text():
    world = World(small_world())
    contract = dataclasses.replace(close_alpha(), scope=[Scope("items", {"id": Ref("it")})])

    fence = WriteFence("http://app")

    async def executor(_b):
        await watcher_reads(world, 2)
        world.state["items"]["1"]["priority"] = 3  # a colleague, before our first write
        await watcher_reads(world, world.reads + 3)
        fence.decide("POST", "http://app/items/1/update/")  # our first write is stamped here
        world.state["items"]["1"].update(status="closed", extra=1)  # our write, and some damage
        await watcher_reads(world, world.reads + 2)
        return Claim(True)

    result = run(run_transaction(contract, executor, world.read, settle=FAST, watch=0.002, fence=fence,
                                 handoff=Handoff()))
    texts = [c.text for c in result.handoff.changes if c.kind == "concurrent"]
    assert texts, [c.kind for c in result.handoff.changes]


async def watcher_reads(world, n, cap=10.0):
    deadline = asyncio.get_running_loop().time() + cap
    while world.reads < n:
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"the watcher never reached {n} reads (at {world.reads})")
        await asyncio.sleep(0.002)


def test_a_stamp_like_name_is_bookkeeping_only_when_its_values_are_times():
    before = {"items": {"1": {"id": 1, "name": "alpha", "created_at": "first"}}}
    after = {"items": {"1": {"id": 1, "name": "alpha", "created_at": "second"}}}
    draft = draft_contract(before, after)
    assert draft.contract.ignore == () and any(isinstance(e, Updated) for e in draft.contract.effects)
    timed = {"items": {"1": {"id": 1, "name": "alpha", "created_at": "2026-01-01T10:00:00"}}}
    timed2 = {"items": {"1": {"id": 1, "name": "alpha", "created_at": "2026-01-02T10:00:00"}}}
    assert draft_contract(timed, timed2).contract.ignore == ("created_at",)


def test_frame_scope_follows_foreign_keys_into_other_collections_only():
    before = {"items": {"1": {"id": 1, "name": "a", "item": 2}, "2": {"id": 2, "name": "b", "item": 1}},
              "notes": {"x": {"id": "x", "owner": 1, "item": "n/a"}, "y": {"id": "y", "item": 1}}}
    after = copy.deepcopy(before)
    after["items"]["1"]["status"] = "s"
    wheres = {(s.collection, tuple(s.where)) for s in draft_contract(before, after).contract.scope}
    assert ("notes", ("item",)) in wheres  # y.item -> 1 is a link
    assert ("items", ("item",)) not in wheres  # a collection's own field is not a child link
    assert not any(c == "notes" and w == ("owner",) for c, w in wheres)  # the name does not say "item"
    only_text = {"items": before["items"], "notes": {"x": {"id": "x", "item": "n/a"}}}
    after2 = copy.deepcopy(only_text)
    after2["items"]["1"]["status"] = "s"
    assert "notes" not in {s.collection for s in draft_contract(only_text, after2).contract.scope}


def test_generated_source_carries_the_notes_and_counts_of_preconditions():
    from step_rl.txn.record import to_python

    before = {"items": {"1": {"id": 1, "name": "alpha"}}}
    after = {"items": {"1": {"id": 1, "name": "alpha", "s": 1}}}
    assert "* items 1 is identified by ['name']" in draft_contract(before, after).source
    two = Contract("c", require=[Exists("items", {"name": "a"}, count=2), Exists("items", {"name": "b"})])
    lines = [line for line in to_python(two).splitlines() if "Exists(" in line and "import" not in line]
    assert "count=2" in lines[0] and "count" not in lines[1]
    assert "(no notes)" in to_python(two)


def test_created_effect_is_satisfied_when_exact_and_duplicates_only_count_in_a_strict_frame():
    item = Ref("it")

    def contract(strict):
        return Contract("c", require=[Exists("items", {"name": "alpha"}, bind="it")],
                        effects=[Created("notes", {"item": item, "text": "done"})],
                        scope=[Scope("notes", {"item": item})], strict_frame=strict)

    before = {"items": {"1": {"id": 1, "name": "alpha"}}, "notes": {}}
    once = {**before, "notes": {"a": {"id": "a", "item": 1, "text": "done"}}}
    twice = {**before, "notes": {"a": {"id": "a", "item": 1, "text": "done"},
                                 "b": {"id": "b", "item": 1, "text": "done"}}}
    for strict in (True, False):
        exact = contract(strict).verify(before, once)
        assert exact.ok and len(exact.satisfied) == 1  # an exact match is reported as satisfied
    assert [v.kind for v in contract(True).verify(before, twice).violations] == ["duplicate"]
    loose = contract(False).verify(before, twice)
    assert loose.ok and len(loose.satisfied) == 1  # a loose frame tolerates the surplus


def test_hand_off_tells_the_person_which_value_to_put_back():
    def run_with(compensator):
        world = World(small_world())

        async def executor(_b):
            world.state["items"]["1"].update(status="closed", name="oops")  # `name` was never declared
            return Claim(True)

        return run(run_transaction(close_alpha(), executor, world.read, settle=FAST, compensator=compensator,
                                   handoff=Handoff())).handoff

    plain = run_with(None)  # level one: nothing was tried, so no excuse is offered
    step = next(a for a in plain.actions if "改回" in a)
    assert step == "把items 1 的「name」改回 'alpha'"

    async def cannot(delta, before):
        return None  # tried, changed nothing

    tried = run_with(cannot)
    step = next(a for a in tried.actions if "改回" in a)
    assert step.startswith("把items 1 的「name」改回 'alpha'（补偿器没能做到") and "后台或数据库" in step

    world = World(small_world())

    async def executor(_b):
        world.state["items"]["1"].update(status="closed", name="oops")
        return Claim(True)

    async def restores(delta, before):
        world.state["items"]["1"].update(status="open", name="alpha")
        return ["a mail went out"]

    done = run(run_transaction(close_alpha(), executor, world.read, settle=FAST, compensator=restores,
                               handoff=Handoff())).handoff
    assert not any("改回" in a for a in done.actions)  # everything is back; only the mail is left
