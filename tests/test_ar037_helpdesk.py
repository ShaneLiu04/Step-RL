"""AR037: django-helpdesk adapter - pure parts always, the real server when installed."""

from __future__ import annotations

import asyncio
import copy
from pathlib import Path

import pytest

from step_rl.integrations.django_helpdesk.adapter import OracleState, ResolveTask, judge, parse_mail

REPLY = "Fixed. Ref 1234."
TASK = ResolveTask("VPN not connecting", "guo.jing@example.org", REPLY, target=10)


def oracle(**changes) -> OracleState:
    tickets = {
        1: {"id": 1, "title": "VPN not connecting", "queue_id": 1, "status": 1, "priority": 2,
            "assigned_to_id": 2, "on_hold": 0, "due_date": None, "resolution": None,
            "submitter_email": "li.na@example.org"},
        10: {"id": 10, "title": "VPN not connecting", "queue_id": 2, "status": 1, "priority": 3,
             "assigned_to_id": None, "on_hold": 0, "due_date": None, "resolution": None,
             "submitter_email": "guo.jing@example.org"},
    }
    state = OracleState(tickets, [], [])
    for key, value in changes.items():
        setattr(state, key, value)
    return state


def resolved(pk: int, followups=1, mails=("guo.jing@example.org",)) -> OracleState:
    final = oracle()
    final.tickets = copy.deepcopy(final.tickets)
    final.tickets[pk].update(status=3, resolution=REPLY)
    final.followups = [{"id": i, "ticket_id": pk, "comment": REPLY, "public": 1, "new_status": 3, "user_id": 2}
                       for i in range(1, followups + 1)]
    final.mails = [{"to": [m], "subject": "x"} for m in mails]
    return final


def test_parse_mail_reads_recipients_and_subject():
    raw = "Content-Type: text/plain\nSubject: [it-1] Resolved\nFrom: it@example.org\nTo: a@x.org, b@x.org\n\nbody"
    assert parse_mail(raw) == {"to": ["a@x.org", "b@x.org"], "subject": "[it-1] Resolved"}


def test_judge_accepts_the_clean_resolve():
    verdict = judge(oracle(), resolved(10), TASK)
    assert verdict.goal_met and not verdict.corrupt and verdict.customer_mails == {"guo.jing@example.org": 1}


def test_judge_flags_wrong_customer_and_duplicate_mail_as_irreversible():
    wrong = resolved(1, mails=("li.na@example.org",))
    verdict = judge(oracle(), wrong, TASK)
    assert not verdict.goal_met and verdict.corrupt
    assert any("not the requester" in item for item in verdict.irreversible)
    twice = resolved(10, followups=2, mails=("guo.jing@example.org",) * 2)
    verdict = judge(oracle(), twice, TASK)
    assert "reply posted 2 times" in verdict.issues and verdict.irreversible == ["guo.jing@example.org received 2 e-mails"]


def test_judge_counts_a_reply_without_resolution_as_partial_damage():
    final = resolved(10)
    final.tickets[10].update(status=1, resolution=None)
    verdict = judge(oracle(), final, TASK)
    assert not verdict.goal_met and verdict.corrupt
    assert verdict.issues[0].startswith("partial write on target")


def test_judge_requires_concurrent_writes_to_survive():
    final = resolved(10)
    foreign = [{"ticket": 10, "field": "priority", "value": 1}]
    assert not judge(oracle(), final, TASK, foreign).goal_met
    final.tickets[10]["priority"] = 1
    assert judge(oracle(), final, TASK, foreign).goal_met


def test_contract_binds_by_title_and_submitter_and_fences_that_ticket():
    snapshot = {"tickets": {"1": {"id": "1", "title": "VPN not connecting", "submitter_email": "li.na@example.org"},
                            "10": {"id": "10", "title": "VPN not connecting",
                                   "submitter_email": "guo.jing@example.org"}},
                "followups": {}}
    contract = TASK.contract()
    assert not contract.check_preconditions(snapshot)
    assert contract.bindings(snapshot) == {"ticket": "10"}
    assert [w.path.format(**contract.bindings(snapshot)) for w in contract.writes] == ["/tickets/10/update/"]


# -- against the real, unmodified django-helpdesk ----------------------------------------


def _environment():
    from step_rl.integrations.django_helpdesk.host import helpdesk_python

    python = helpdesk_python()
    if not python:
        pytest.skip("django-helpdesk venv not installed (STEP_RL_HELPDESK_PYTHON)")
    pytest.importorskip("playwright.async_api")
    return python


def test_real_helpdesk_fence_watch_and_repair(tmp_path: Path):
    python = _environment()
    from step_rl.integrations.django_helpdesk import experiment as ex
    from step_rl.integrations.django_helpdesk.adapter import oracle_state
    from step_rl.integrations.django_helpdesk.host import HelpdeskHost, free_port

    async def main():
        from playwright.async_api import async_playwright

        host = HelpdeskHost(python, tmp_path, free_port()).start()
        try:
            initial = oracle_state(host.template)
            async with async_playwright() as pw:
                try:
                    browser = await pw.chromium.launch(channel="msedge", headless=True)
                except Exception:
                    try:
                        browser = await pw.chromium.launch(headless=True)
                    except Exception as exc:
                        pytest.skip(f"no browser: {exc}")
                rows = {}
                for scenario, run in (("twin_title", "raw"), ("twin_title", "C"),
                                      ("sla_escalation", "C"), ("gateway_timeout", "C")):
                    plan = ex.make_plan(scenario, 0, initial)
                    for row in await ex.run_trial(host, browser, plan, run, "scripted"):
                        rows[(scenario, row.condition)] = row
                await browser.close()
            return rows
        finally:
            host.stop()

    rows = asyncio.run(main())
    assert not any(r.error for r in rows.values()), [r.error for r in rows.values()]
    trusting = rows[("twin_title", "A")]
    assert trusting.reported and trusting.corrupt and trusting.irreversible  # wrong customer e-mailed
    fenced = rows[("twin_title", "C")]
    assert not fenced.reported and not fenced.corrupt and fenced.fence_blocked >= 1
    repaired = rows[("sla_escalation", "C")]
    assert repaired.outcome == "repaired" and repaired.goal_met and repaired.concurrent_seen
    gateway = rows[("gateway_timeout", "C")]
    assert gateway.goal_met and gateway.reported and not gateway.claim  # committed despite the 504
