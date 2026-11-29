"""AR038 phases 2-3 without a browser: ReadPlan pushdown, level-1 integration,
event stream, hand-off bundles with disambiguation, contract recording."""

from __future__ import annotations

import asyncio
import copy

from step_rl.txn import (
    HANDOFF,
    Claim,
    Contract,
    Created,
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
    plan_for,
    run_transaction,
)
from step_rl.txn.plan import RESOLVE, VERIFY, accepts_plan, planned
from step_rl.txn.record import RecordedRequest, draft_contract, field_names

ORIGIN = "http://app.local"
FAST = Settle(timeout=0.3, interval=0.02)


def run(coro):
    return asyncio.run(coro)


def state():
    return {
        "items": {
            "a": {"id": "a", "name": "alpha", "status": "open", "owner": "p"},
            "b": {"id": "b", "name": "alpha", "status": "open", "owner": "q"},
            "c": {"id": "c", "name": "gamma", "status": "open", "owner": "p"},
        },
        "notes": {"n1": {"id": "n1", "item": "c", "text": "old"}},
    }


def close_contract(owner: str = "p") -> Contract:
    item = Ref("item")
    return Contract(
        "close the item and leave a note",
        require=[Exists("items", {"name": "alpha", "owner": owner}, bind="item")],
        effects=[Updated("items", {"id": item}, {"status": "closed"}),
                 Created("notes", {"item": item, "text": "done"})],
        scope=[Scope("items", {"id": item}), Scope("notes", {"item": item})],
        writes=[Write("/items/{item}/update/")],
    )


class World:
    def __init__(self) -> None:
        self.state = state()
        self.plans = []
        self.reads = 0

    async def read(self):
        self.reads += 1
        return copy.deepcopy(self.state)

    async def read_planned(self, plan: ReadPlan):
        self.reads += 1
        self.plans.append(plan)
        return plan.trim(copy.deepcopy(self.state))

    async def watcher_read(self, since: int, reads: int = 2, cap: float = 10.0) -> None:
        """Wait until the shell has read ``reads`` more times (not a wall-clock guess)."""

        loop = asyncio.get_running_loop()
        deadline = loop.time() + cap
        while self.reads < since + reads and loop.time() < deadline:
            await asyncio.sleep(0.005)

    def close(self, pk: str, extra=None):
        self.state["items"][pk]["status"] = "closed"
        self.state["notes"][f"n-{pk}"] = {"id": f"n-{pk}", "item": pk, "text": "done"}
        for (collection, key, name), value in (extra or {}).items():
            self.state[collection][key][name] = value


# -- ReadPlan ------------------------------------------------------------------------------


def test_resolve_plan_is_unscoped_and_exposes_the_precondition_filters():
    plan = plan_for(close_contract(), RESOLVE)
    assert not plan.scoped and plan.collections() == set()
    assert plan.equals("items") == [{"name": "alpha", "owner": "p"}]
    assert plan.pinned("items", "id") is None
    assert plan.trim(state()) == state()


def test_bound_plan_pins_the_primary_keys_a_reader_may_push_down():
    plan = plan_for(close_contract(), VERIFY, {"item": "a"})
    assert plan.scoped and plan.collections() == {"items", "notes"}
    assert plan.pinned("items", "id") == {"a"} and plan.pinned("notes", "item") == {"a"}
    assert plan.pinned("other", "id") == set()
    trimmed = plan.trim(state())
    assert set(trimmed["items"]) == {"a"} and trimmed["notes"] == {}
    assert plan.to_dict()["scope"][0] == {"collection": "items", "where": {"id": "a"}}


def test_plan_detection_keeps_zero_argument_readers_working():
    async def bare():
        return {}

    async def with_plan(plan):
        return {"phase": {"x": {"id": plan.phase}}}

    async def optional(plan=None):
        return {}

    assert not accepts_plan(bare) and accepts_plan(with_plan) and accepts_plan(optional)
    assert run(planned(bare)(ReadPlan(RESOLVE))) == {}
    assert run(planned(with_plan)(ReadPlan(VERIFY))) == {"phase": {"x": {"id": "verify"}}}


def test_pushdown_reader_gives_the_same_outcome_and_reads_only_the_scope():
    full, scoped = World(), World()

    async def executor_for(world):
        async def go(bindings):
            await world.watcher_read(world.reads)  # a real executor takes a while; the watcher reads meanwhile
            world.close(bindings["item"])
            return Claim(True)
        return go

    a = run(run_transaction(close_contract(), run(executor_for(full)), full.read, settle=FAST, watch=0.01))
    b = run(run_transaction(close_contract(), run(executor_for(scoped)), scoped.read_planned, settle=FAST, watch=0.01))
    assert a.outcome is b.outcome is Outcome.COMMITTED and a.bindings == b.bindings == {"item": "a"}
    phases = [p.phase for p in scoped.plans]
    assert phases[0] == RESOLVE and not scoped.plans[0].scoped
    assert {"verify", "watch", "settle"} <= set(phases)
    assert all(p.scoped and p.pinned("items", "id") == {"a"} for p in scoped.plans[1:])


def test_pushdown_still_catches_collateral_on_the_bound_record_and_leaves_others_foreign():
    world = World()

    async def executor(bindings):
        world.close(bindings["item"], {("items", bindings["item"], "owner"): "z", ("items", "c", "status"): "x"})
        return Claim(True)

    result = run(run_transaction(close_contract(), executor, world.read_planned, settle=FAST))
    assert result.outcome is Outcome.ESCALATED
    assert {(v["pk"], v["kind"]) for v in result.attempts[0].violations} == {("a", "collateral")}


# -- level 1: contract + fence, no compensator ---------------------------------------------


def test_level_one_escalates_with_a_readable_bundle_and_never_compensates():
    world = World()
    captured = []

    async def capture(outcome):
        captured.append(outcome)
        return {"screenshot": "shot.png", "page_url": f"{ORIGIN}/items/a/"}

    async def executor(bindings):
        world.close(bindings["item"], {("items", "a", "owner"): "z"})
        return Claim(True, "saved")

    handoff = Handoff(capture=capture, link=lambda c, pk: f"{ORIGIN}/{c}/{pk}/",
                      labels={"items.status": {"closed": "Closed"}}, names={"items": "条目"})
    result = run(run_transaction(close_contract(), executor, world.read, settle=FAST,
                                 fence=WriteFence(ORIGIN), handoff=handoff))
    assert result.outcome is Outcome.ESCALATED and result.outcome in HANDOFF and captured == ["escalated"]
    bundle = result.handoff
    assert bundle.headline.startswith("需要人工处理")
    collateral = [c for c in bundle.changes if c.kind == "collateral"]
    assert len(collateral) == 1 and "条目 a" in collateral[0].text and "owner" in collateral[0].text
    assert collateral[0].link == f"{ORIGIN}/items/a/"
    assert any("补偿器" in r for r in bundle.reasons)
    assert bundle.evidence["screenshot"] == "shot.png"
    assert {"label": "条目 a", "url": f"{ORIGIN}/items/a/"} in bundle.links
    markdown = bundle.to_markdown()
    assert "需要核对的改动" in markdown and "下一步" in markdown
    assert result.to_dict()["handoff"]["outcome"] == "escalated"


def test_a_failing_capture_is_recorded_not_raised():
    world = World()

    async def capture(_outcome):
        raise RuntimeError("page closed")

    async def executor(bindings):
        world.close(bindings["item"], {("items", "a", "owner"): "z"})
        return Claim(True)

    result = run(run_transaction(close_contract(), executor, world.read, settle=FAST, handoff=Handoff(capture=capture)))
    assert result.outcome is Outcome.ESCALATED
    assert result.handoff.evidence == {"capture_error": "RuntimeError: page closed"}


def test_committed_runs_carry_no_bundle():
    world = World()

    async def executor(bindings):
        world.close(bindings["item"])
        return Claim(True)

    result = run(run_transaction(close_contract(), executor, world.read, settle=FAST, handoff=Handoff()))
    assert result.outcome is Outcome.COMMITTED and result.handoff is None and "handoff" not in result.to_dict()


# -- event stream ---------------------------------------------------------------------------


def test_events_tell_the_whole_story_in_order():
    world = World()
    events = []

    async def executor(bindings):
        world.close(bindings["item"])
        return Claim(True)

    run(run_transaction(close_contract(), executor, world.read_planned, settle=FAST, watch=0.01,
                        fence=WriteFence(ORIGIN), on_event=events.append))
    kinds = [e["type"] for e in events]
    assert kinds[0] == "start" and kinds[-1] == "outcome"
    for earlier, later in (("preconditions", "execute"), ("fence_armed", "claim"), ("claim", "verdict"),
                           ("verdict", "outcome")):
        assert kinds.index(earlier) < kinds.index(later)
    assert events[0]["pushdown"] is True and events[0]["fence"] is True
    verdict = next(e for e in events if e["type"] == "verdict")
    assert verdict["ok"] and {c["kind"] for c in verdict["changes"]} == {"effect"}
    assert all(isinstance(e["t"], float) for e in events)


def test_a_broken_event_sink_never_breaks_the_transaction():
    world = World()

    async def executor(bindings):
        world.close(bindings["item"])
        return Claim(True)

    def sink(_event):
        raise RuntimeError("ui gone")

    result = run(run_transaction(close_contract(), executor, world.read, settle=FAST, on_event=sink))
    assert result.outcome is Outcome.COMMITTED


# -- REFUSED becomes a question a human can answer -------------------------------------------


def ambiguous() -> Contract:
    item = Ref("item")
    return Contract("close alpha", require=[Exists("items", {"name": "alpha"}, bind="item")],
                    effects=[Updated("items", {"id": item}, {"status": "closed"})],
                    scope=[Scope("items", {"id": item})])


def test_ambiguous_target_without_a_human_refuses_with_candidates():
    world = World()
    calls = []

    async def executor(bindings):
        calls.append(bindings)
        return Claim(True)

    result = run(run_transaction(ambiguous(), executor, world.read, settle=FAST, handoff=Handoff()))
    assert result.outcome is Outcome.REFUSED and not calls
    bundle = result.handoff
    assert bundle.headline.startswith("未执行：目标不唯一")
    assert [(c.pk, c.why) for c in bundle.candidates] == [("a", []), ("b", [])]


def test_a_human_choice_pins_the_target_and_is_audited():
    world = World()
    asked = []
    events = []

    async def disambiguate(bundle):
        asked.append([c.pk for c in bundle.candidates])
        return {"item": "b"}

    async def executor(bindings):
        world.state["items"][bindings["item"]]["status"] = "closed"
        return Claim(True)

    result = run(run_transaction(ambiguous(), executor, world.read, settle=FAST,
                                 handoff=Handoff(disambiguate=disambiguate), on_event=events.append))
    assert asked == [["a", "b"]]
    assert result.outcome is Outcome.COMMITTED and result.bindings == {"item": "b"} and result.chosen == {"item": "b"}
    assert world.state["items"]["a"]["status"] == "open"
    assert result.to_dict()["chosen"] == {"item": "b"}
    assert [e["type"] for e in events].count("choice_needed") == 1
    assert next(e for e in events if e["type"] == "chosen") ["ok"] is True


def test_declining_or_choosing_a_non_candidate_refuses():
    for answer in (None, {"item": "c"}):
        world = World()

        async def disambiguate(_bundle, answer=answer):
            return answer

        async def executor(_bindings):
            raise AssertionError("must not run")

        result = run(run_transaction(ambiguous(), executor, world.read, settle=FAST,
                                     handoff=Handoff(disambiguate=disambiguate)))
        assert result.outcome is Outcome.REFUSED and result.attempts == []


def test_a_near_miss_is_explained_not_offered_as_a_choice():
    world = World()
    asked = []

    async def disambiguate(bundle):
        asked.append(bundle)
        return {"item": "a"}

    contract = Contract("x", require=[Exists("items", {"name": "alpha", "owner": "r"}, bind="item")], effects=[])
    result = run(run_transaction(contract, lambda b: None, world.read, settle=FAST,
                                 handoff=Handoff(disambiguate=disambiguate)))
    assert result.outcome is Outcome.REFUSED and not asked
    why = {c.pk: c.why for c in result.handoff.candidates}
    assert set(why) == {"a", "b"} and all("owner" in w[0] for w in why.values())


# -- txn record: one recorded run becomes a contract draft -------------------------------------


def recording():
    before = {
        "items": {"1": {"id": 1, "title": "alpha", "status": "open", "modified": "2026-01-01T10:00:00"},
                  "2": {"id": 2, "title": "beta", "status": "open", "modified": "2026-01-01T10:00:00"}},
        "notes": {"9": {"id": 9, "item": 2, "text": "old", "created_at": "2026-01-01T09:00:00"}},
    }
    after = copy.deepcopy(before)
    after["items"]["1"].update(status="closed", modified="2026-01-02T08:00:00")
    after["notes"]["10"] = {"id": 10, "item": 1, "text": "closing it now", "created_at": "2026-01-02T08:00:00"}
    requests = [RecordedRequest("POST", f"{ORIGIN}/items/1/update/", ("status",)),
                RecordedRequest("POST", f"{ORIGIN}/items/1/notes/", ("text",))]
    return before, after, requests


def test_record_drafts_a_contract_that_checks_itself():
    before, after, requests = recording()
    draft = draft_contract(before, after, requests, intent="close alpha")
    assert draft.ok, draft.checks
    c = draft.contract
    assert [(r.collection, r.where, r.bind) for r in c.require] == [("items", {"title": "alpha"}, "item")]
    assert "modified" in c.ignore
    effects = {type(e).__name__: e for e in c.effects}
    assert effects["Updated"].set == {"status": "closed"}
    assert effects["Created"].where == {"item": Ref("item"), "text": "closing it now"}
    assert {(s.collection, tuple(s.where)) for s in c.scope} == {("items", ("id",)), ("notes", ("item",))}
    assert [(w.method, w.path) for w in c.writes] == [("POST", "/items/{item}/notes/"), ("POST", "/items/{item}/update/")]


def test_generated_source_rebuilds_the_same_contract_and_works_on_another_record():
    before, after, requests = recording()
    draft = draft_contract(before, after, requests, intent="close alpha")
    namespace = {}
    exec(compile(draft.source, "draft.py", "exec"), namespace)
    rebuilt = namespace["contract"]()
    assert rebuilt == draft.contract
    # the same task on a system where "alpha" has a different key
    moved = {c: {("7" if pk == "1" else pk): dict(r, id=7) if pk == "1" else r for pk, r in rows.items()}
             for c, rows in before.items()}
    assert rebuilt.bindings(moved) == {"item": "7"}
    fence = WriteFence(ORIGIN)
    fence.arm(rebuilt.writes, {"item": "7"})
    assert fence.decide("POST", f"{ORIGIN}/items/7/update/")[0]
    assert not fence.decide("POST", f"{ORIGIN}/items/1/update/")[0]


def test_record_refuses_to_bless_a_run_that_changed_nothing():
    before, _after, requests = recording()
    draft = draft_contract(before, copy.deepcopy(before), requests[:1])
    assert not draft.ok and draft.checks["the recording changed business data"] is False


def test_record_keeps_business_dates_and_ignores_bookkeeping():
    before, after, requests = recording()
    after["items"]["1"]["due_date"] = "2026-02-01T00:00:00"
    before["items"]["1"]["due_date"] = "2026-01-15T00:00:00"
    draft = draft_contract(before, after, requests)
    updated = next(e for e in draft.contract.effects if type(e).__name__ == "Updated")
    assert updated.set["due_date"] == "2026-02-01T00:00:00" and "due_date" not in draft.contract.ignore


def test_a_user_id_is_not_mistaken_for_a_link_to_a_record():
    before, after, requests = recording()
    after["notes"]["10"]["user"] = 2  # a user id that happens to equal item 2's key
    draft = draft_contract(before, after, requests)
    created = next(e for e in draft.contract.effects if type(e).__name__ == "Created")
    assert created.where["user"] == 2 and created.where["item"] == Ref("item")


def test_field_names_never_keep_values():
    assert field_names("a=1&b=secret&csrfmiddlewaretoken=x") == ("a", "b")
    assert field_names('{"z": 1, "y": "secret"}') == ("y", "z")
    assert field_names("") == ()
