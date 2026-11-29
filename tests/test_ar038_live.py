"""AR038 against running systems: scoped reads on ServiceDesk, a recorded run
replayed as a transaction in a real browser, the Studio inspector API, CLI."""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from step_rl.refsys.desk_experiment import prepare
from step_rl.refsys.servicedesk import ServiceDeskServer
from step_rl.refsys.servicedesk_agent import DeskExecutor, fetch_snapshot, snapshot_reader
from step_rl.txn import AuditLog, Outcome, Settle, WriteFence, plan_for, run_transaction
from step_rl.txn.plan import RESOLVE, VERIFY

SKIP_HINTS = ("msedge", "browser", "playwright", "executable")


def run_browser(coro):
    try:
        return asyncio.run(coro)
    except Exception as exc:  # pragma: no cover - environment dependent
        if any(h in str(exc).lower() for h in SKIP_HINTS):
            pytest.skip(f"browser unavailable: {exc}")
        raise


# -- ReadPlan pushdown on a real HTTP read API ------------------------------------------------


def test_servicedesk_scoped_read_equals_the_trimmed_full_read():
    with ServiceDeskServer() as server:
        reader = snapshot_reader(server.base_url, pushdown=True)
        for index in range(4):
            task = prepare(server.store, "none", index)
            contract = task.contract(scoped=True)
            full = fetch_snapshot(server.base_url)
            bindings = contract.bindings(full)
            resolve = plan_for(contract, RESOLVE)
            assert asyncio.run(reader(resolve)) == full
            plan = plan_for(contract, VERIFY, bindings)
            scoped = asyncio.run(reader(plan))
            assert scoped == plan.trim(full), task.describe()
            assert set(scoped["tickets"]) == {bindings["ticket"]}
            assert sum(map(len, scoped.values())) < sum(map(len, full.values()))


# -- record one run, replay the draft as a fenced transaction on a fresh system ---------------


async def record_then_replay(index: int):
    from step_rl.ops.txn_tools import record

    with ServiceDeskServer() as server:
        task = prepare(server.store, "none", index)
        bindings = task.contract().bindings(fetch_snapshot(server.base_url))

        async def drive(page, origin):
            page.set_default_timeout(8000)
            claim = await DeskExecutor(page, origin, task)(bindings)
            assert claim.success, claim.detail

        recorded = await record(f"{server.base_url}/", snapshot_reader(server.base_url), drive=drive,
                                intent=task.describe(), headless=True, settle=0.3)
    draft = recorded["draft"]

    from playwright.async_api import async_playwright

    with ServiceDeskServer() as server:
        fresh = prepare(server.store, "none", index)
        async with async_playwright() as pw:
            from step_rl.ops.txn_tools import browser_channel

            browser = await pw.chromium.launch(channel=browser_channel(), headless=True)
            context = await browser.new_context()
            page = await context.new_page()
            page.set_default_timeout(8000)
            fence = WriteFence(server.base_url)
            await fence.attach(context)
            result = await run_transaction(draft.contract, DeskExecutor(page, server.base_url, fresh),
                                           snapshot_reader(server.base_url, pushdown=True),
                                           settle=Settle(timeout=2.0, interval=0.1), fence=fence)
            await browser.close()
    return task, draft, recorded, result


@pytest.mark.parametrize("index", [0, 1])
def test_a_recorded_draft_commits_a_fresh_run_with_the_fence_on(index):
    task, draft, recorded, result = run_browser(record_then_replay(index))
    assert draft.ok, (task.describe(), draft.checks, draft.source)
    assert recorded["requests"], "the recorder saw the write"
    assert draft.contract.writes and all("{" in w.path for w in draft.contract.writes)
    assert result.outcome is Outcome.COMMITTED, (task.describe(), result.to_dict(), draft.source)
    assert all(e["allowed"] for e in result.attempts[0].fence)


# -- Studio transaction inspector ------------------------------------------------------------


def wait_for(client, sid, done, timeout=90.0):
    deadline = time.time() + timeout
    view = {}
    while time.time() < deadline:
        view = client.get(f"/api/txn/sessions/{sid}").json()
        if done(view):
            return view
        time.sleep(0.3)
    raise AssertionError(f"session did not settle: {view.get('status')} {view.get('error')}")


def test_studio_inspector_runs_a_scenario_and_answers_a_choice(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from step_rl.console import txn_inspector
    from step_rl.console.app import create_app

    monkeypatch.setattr(txn_inspector, "ROOT", tmp_path / "txn")
    monkeypatch.setattr(txn_inspector, "AUDIT", tmp_path / "txn" / "audit.jsonl")
    monkeypatch.delenv("CONSOLE_TOKEN", raising=False)
    with TestClient(create_app()) as client:
        scenarios = client.get("/api/txn/scenarios").json()
        assert {s["id"] for s in scenarios} >= {"clean", "twin", "rogue", "collateral"}
        assert client.post("/api/txn/sessions", json={"scenario": "nope"}).status_code == 400

        created = client.post("/api/txn/sessions", json={"scenario": "twin", "level": 2}).json()
        sid = created["id"]
        view = wait_for(client, sid, lambda v: v["status"] in ("awaiting_choice", "finished", "error"))
        if view["status"] == "error" and any(h in view["error"].lower() for h in SKIP_HINTS):
            pytest.skip(view["error"])
        assert view["status"] == "awaiting_choice", view
        ask = next(e for e in view["events"] if e["type"] == "choice_needed")
        options = [c["pk"] for c in ask["handoff"]["candidates"]]
        assert len(options) == 2
        assert client.post(f"/api/txn/sessions/{sid}/choose", json={"pins": {"ticket": options[1]}}).status_code == 200
        view = wait_for(client, sid, lambda v: v["status"] in ("finished", "error", "closed"))
        assert view["result"]["outcome"] == "committed" and view["result"]["chosen"] == {"ticket": options[1]}
        assert view["oracle"] == "CORRECT"
        assert client.post(f"/api/txn/sessions/{sid}/choose", json={"pins": None}).status_code == 409
        assert client.get(f"/api/txn/sessions/{sid}/evidence").status_code == 404
        assert client.get(f"/api/txn/sessions/{sid}/screen").json()["png"]
        since = view["next"]
        assert client.get(f"/api/txn/sessions/{sid}?since={since}").json()["events"] == []
        client.post(f"/api/txn/sessions/{sid}/close")

        handed = client.post("/api/txn/sessions", json={"scenario": "collateral", "level": 1}).json()
        view = wait_for(client, handed["id"], lambda v: v["status"] in ("finished", "error", "closed"))
        assert view["result"]["outcome"] == "escalated" and view["handoff"]["headline"]
        assert client.get(f"/api/txn/sessions/{handed['id']}/evidence").json()["png"]
        launched = []
        monkeypatch.setattr(txn_inspector.subprocess, "Popen", lambda args, **kw: launched.append(args))
        assert client.post(f"/api/txn/sessions/{handed['id']}/takeover").status_code == 200
        assert launched[0][-3:-1] == ["txn", "takeover"] and launched[0][-1] == view["handoff"]["file"]
        bundle = json.loads(open(view["handoff"]["file"], encoding="utf-8").read())
        assert bundle["evidence"]["storage_state"] and bundle["links"]
        client.post(f"/api/txn/sessions/{handed['id']}/close")
        assert wait_for(client, handed["id"], lambda v: v["status"] == "closed")["page_open"] is False
        assert client.post(f"/api/txn/sessions/{handed['id']}/takeover").status_code == 409

        audit = client.get("/api/txn/audit").json()["logs"]
        studio = next(log for log in audit if log["name"] == "studio")
        assert studio["intact"] and studio["entries"] == 2


# -- real, unmodified django-helpdesk ----------------------------------------------------------


def test_real_helpdesk_scoped_reads_and_level_one_integration(tmp_path):
    from step_rl.integrations.django_helpdesk.host import HelpdeskHost, free_port, helpdesk_python

    python = helpdesk_python()
    if not python:
        pytest.skip("django-helpdesk venv not installed (STEP_RL_HELPDESK_PYTHON)")
    pytest.importorskip("playwright.async_api")
    from step_rl.integrations.django_helpdesk import experiment as ex
    from step_rl.integrations.django_helpdesk.adapter import oracle_state
    from step_rl.integrations.django_helpdesk.adapter import snapshot_reader as desk_reader

    host = HelpdeskHost(python, tmp_path, free_port()).start()
    try:
        initial = oracle_state(host.template)
        plan = ex.make_plan("clean", 0, initial)
        contract = plan.task.contract()
        full_reader, scoped_reader = desk_reader(host.base_url), desk_reader(host.base_url, pushdown=True)
        full = asyncio.run(full_reader())
        bindings = contract.bindings(full)
        verify = plan_for(contract, VERIFY, bindings)
        scoped = asyncio.run(scoped_reader(verify))
        assert scoped == verify.trim(full) and set(scoped["tickets"]) == {str(plan.task.target)}
        before = scoped_reader.session.requests
        asyncio.run(scoped_reader(verify))
        assert scoped_reader.session.requests - before == 1  # one GET for ticket + its follow-ups

        async def trials():
            from playwright.async_api import async_playwright

            async with async_playwright() as pw:
                try:
                    browser = await pw.chromium.launch(channel="msedge", headless=True)
                except Exception:
                    browser = await pw.chromium.launch(headless=True)
                rows = {}
                for scenario in ("clean", "twin_title", "sla_escalation"):
                    for row in await ex.run_trial(host, browser, ex.make_plan(scenario, 0, initial), "F", "scripted"):
                        rows[scenario] = row
                await browser.close()
            return rows

        rows = run_browser(trials())
    finally:
        host.stop()
    assert not any(r.error for r in rows.values()), [r.error for r in rows.values()]
    assert rows["clean"].outcome == "committed" and rows["clean"].goal_met and not rows["clean"].handoff
    twin = rows["twin_title"]
    assert not twin.corrupt and twin.fence_blocked >= 1 and not twin.irreversible
    sla = rows["sla_escalation"]
    # no compensator: the stale-form overwrite is not repaired but handed over with evidence
    assert sla.outcome == "escalated" and sla.handoff.startswith("需要人工处理") and sla.handoff_evidence
    assert sla.concurrent_seen and not sla.reported
    assert all(r.api_reads > 0 for r in rows.values())


# -- CLI --------------------------------------------------------------------------------------


def test_cli_txn_audit_prints_handoff_headlines_and_verifies_the_chain(tmp_path, capsys):
    from step_rl.cli import main

    log = AuditLog(tmp_path / "audit.jsonl")
    log.append({"intent": "close alpha", "outcome": "escalated", "handoff": {"headline": "需要人工处理：有 1 处改动"}})
    log.append({"intent": "close beta", "outcome": "committed"})
    assert main(["txn", "audit", str(tmp_path / "audit.jsonl")]) == 0
    out = capsys.readouterr().out
    assert "↳ 需要人工处理" in out and "2 entries · chain intact" in out
    lines = (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[0])
    tampered["body"]["outcome"] = "committed"
    (tmp_path / "audit.jsonl").write_text("\n".join([json.dumps(tampered, ensure_ascii=False), lines[1]]) + "\n",
                                          encoding="utf-8")
    assert main(["txn", "audit", str(tmp_path / "audit.jsonl")]) == 1


def test_cli_txn_record_needs_exactly_one_read_channel(capsys):
    from step_rl.cli import main

    assert main(["txn", "record", "--url", "http://127.0.0.1:1/"]) == 2
    assert "exactly one read channel" in capsys.readouterr().err
