"""AR036 F4–F6: ServiceDesk reference system, executor/compensator, oracle, experiment."""

from __future__ import annotations

import asyncio
import random
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import replace

import pytest

from step_rl.refsys.desk_experiment import FAULT_KINDS, prepare, run_trial, summarize
from step_rl.refsys.servicedesk import DEFAULT_SLA, ServiceDeskServer
from step_rl.refsys.servicedesk_agent import (
    CLEAN,
    CORRECT,
    CORRUPT,
    DeskTask,
    _status_path,
    desired,
    fetch_snapshot,
    judge,
    make_task,
)
from step_rl.txn import Settle

SKIP_HINTS = ("msedge", "browser", "playwright", "executable")


@pytest.fixture()
def desk():
    with ServiceDeskServer() as server:
        yield server


def post(server, path, **form):
    data = urllib.parse.urlencode(form).encode("utf-8")
    request = urllib.request.Request(f"{server.base_url}{path}", data=data, method="POST")
    with urllib.request.urlopen(request, timeout=5) as response:
        return response.geturl()


def get(server, path):
    with urllib.request.urlopen(f"{server.base_url}{path}", timeout=5) as response:
        return response.read().decode("utf-8")


# -- F4 reference system ---------------------------------------------------------------

def test_read_api_exposes_state_but_accepts_no_writes(desk):
    snap = fetch_snapshot(desk.base_url)
    assert set(snap) == {"tickets", "comments"} and "T-101" in snap["tickets"]
    assert snap["tickets"]["T-101"]["sla"] == "8h"  # hidden in UI, visible to the reader
    assert "8h" not in get(desk, "/ticket/T-101")
    with pytest.raises(urllib.error.HTTPError) as err:
        post(desk, "/api/snapshot", tickets="[]")
    assert err.value.code == 404


def test_ui_forms_write_and_show_success_toast(desk):
    url = post(desk, "/ticket/T-102/update", assignee="李娜", priority="P2")
    assert url.endswith("/ticket/T-102?ok=1") and "保存成功" in get(desk, "/ticket/T-102?ok=1")
    post(desk, "/ticket/T-102/status", to="resolved")
    post(desk, "/ticket/T-102/comment", text="done")
    state = desk.store.state()
    t102 = state["tickets"]["T-102"]
    assert (t102["assignee"], t102["priority"], t102["status"]) == ("李娜", "P2", "resolved")
    [cid] = state["comments"]
    post(desk, f"/comment/{cid}/delete")
    assert desk.store.state()["comments"] == {}


def test_faults_are_one_shot_and_behave_as_specified(desk):
    store = desk.store
    store.faults = {"lost_write"}
    post(desk, "/ticket/T-101/update", assignee="陈静", priority="P2")
    assert store.state()["tickets"]["T-101"]["assignee"] == "王磊" and not store.faults

    store.faults = {"double_apply"}
    post(desk, "/ticket/T-101/comment", text="twice")
    assert len(store.state()["comments"]) == 2

    store.faults = {"collateral"}
    post(desk, "/ticket/T-104/update", assignee="张伟", priority="P2")
    assert store.state()["tickets"]["T-104"]["sla"] == DEFAULT_SLA

    store.faults = {"partial"}
    post(desk, "/ticket/T-105/update", assignee="刘洋", priority="P1")
    t105 = store.state()["tickets"]["T-105"]
    assert (t105["assignee"], t105["priority"]) == ("刘洋", "P3")

    store.faults = {"slow_commit"}
    post(desk, "/ticket/T-108/status", to="resolved")
    assert store.state()["tickets"]["T-108"]["status"] == "open"
    store.flush()
    assert store.state()["tickets"]["T-108"]["status"] == "resolved"


def test_label_drift_and_twin_ticket_and_reset(desk):
    store = desk.store
    store.drift = True
    page = get(desk, "/ticket/T-101")
    assert page.index("保存并关闭") < page.index("保存修改")
    twin = store.seed_twin("T-101")
    listing = get(desk, "/")
    assert listing.count("VPN 无法连接") == 2 and listing.index(twin) < listing.index("T-101")
    store.reset()
    assert twin not in store.state()["tickets"] and not store.drift


# -- tasks, contracts, oracle ------------------------------------------------------------

def test_tasks_are_deterministic_and_always_require_a_change(desk):
    for seed in range(40):
        a = make_task(desk.store, random.Random(seed))
        b = make_task(desk.store, random.Random(seed))
        assert a == b
        before = desk.store.state()["tickets"][a.target]
        assert a.kind == "comment" or any(before[k] != v for k, v in a.changes().items())


def test_contract_refuses_ambiguous_title_and_oracle_classifies(desk):
    store = desk.store
    task = DeskTask("assign", "VPN 无法连接", "T-101", assignee="李娜")
    initial = store.state()
    assert task.contract().check_preconditions(fetch_snapshot(desk.base_url)) == []
    store.seed_twin("T-101")
    [violation] = task.contract().check_preconditions(fetch_snapshot(desk.base_url))
    assert "found 2" in violation.detail
    store.reset()

    assert judge(initial, store.state(), task) == CLEAN
    post(desk, "/ticket/T-101/update", assignee="李娜", priority="P2")
    assert judge(initial, store.state(), task) == CORRECT
    post(desk, "/ticket/T-102/status", to="resolved")
    assert judge(initial, store.state(), task) == CORRUPT
    assert desired(replace(task, target="")) == CLEAN


def test_status_path_reaches_every_state():
    assert _status_path("resolved", "in_progress") == ["open", "in_progress"]
    assert _status_path("in_progress", "open") == ["resolved", "open"]
    assert _status_path("open", "open") == []


def test_prepare_pairs_tasks_across_conditions(desk):
    for fault in FAULT_KINDS:
        first = prepare(desk.store, fault, 3)
        again = prepare(desk.store, fault, 3)
        assert first == again and first.kind in FAULT_KINDS[fault]
    assert prepare(desk.store, "duplicate_title", 0).target == ""


# -- real browser ----------------------------------------------------------------------

async def _trials(cases):
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge", headless=True)
        page = await browser.new_page()
        page.set_default_timeout(5000)
        out = []
        with ServiceDeskServer() as server:
            for condition, fault in cases:
                out.append(await run_trial(page, server, condition, fault, 0, Settle(timeout=1.5, interval=0.1)))
        await browser.close()
        return out


def _run_browser(cases):
    try:
        return asyncio.run(_trials(cases))
    except Exception as exc:  # pragma: no cover - environment dependent
        if any(h in str(exc).lower() for h in SKIP_HINTS):
            pytest.skip(f"browser unavailable: {exc}")
        raise


def test_real_browser_shell_outcomes_per_fault():
    cases = [("C", f) for f in FAULT_KINDS] + [("A", "lost_write"), ("A", "label_drift"), ("D", "lost_write"),
                                               ("G", "concurrent_edit")]
    rows = {(t.condition, t.fault): t for t in _run_browser(cases)}
    expected = {
        "none": ("committed", CORRECT),
        "lost_write": ("no_effect", CLEAN),
        "double_apply": ("compensated", CLEAN),
        "collateral": ("escalated", CORRUPT),
        "partial": ("compensated", CLEAN),
        "duplicate_title": ("refused", CLEAN),
        "label_drift": ("compensated", CLEAN),
        "slow_commit": ("committed", CORRECT),
        "concurrent_edit": ("committed", CORRECT),
    }
    for fault, (outcome, final) in expected.items():
        trial = rows[("C", fault)]
        assert (trial.outcome, trial.final) == (outcome, final), (fault, trial)
        assert not trial.false_success and not trial.silent_corruption
    assert rows[("A", "lost_write")].false_success
    assert rows[("A", "label_drift")].silent_corruption
    assert rows[("D", "lost_write")].final == CORRECT and rows[("D", "lost_write")].attempts == 2
    # A global frame "compensates" the colleague's legitimate edit away.
    assert (rows[("G", "concurrent_edit")].outcome, rows[("G", "concurrent_edit")].final) == ("compensated", CORRUPT)
    summary = summarize(list(rows.values()))
    assert summary["conditions"]["C"]["faulty"]["false_success"]["k"] == 0
