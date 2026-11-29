"""AR037: the AR036 transaction layer against unmodified django-helpdesk.

Nothing is injected into the server.  Every scenario is either upstream
behaviour or an event from the environment around it:

* ``clean``            - nothing unusual;
* ``twin_title``       - another customer's ticket has the same title (seeded data);
* ``sla_escalation``   - an SLA bot raises the priority through the REST API while the
                         agent has the ticket open; upstream's update form re-posts the
                         stale priority from hidden fields;
* ``colleague_takes``  - a colleague assigns the ticket to herself meanwhile; same stale form;
* ``double_submit``    - the Save button is double-clicked;
* ``gateway_timeout``  - the reverse proxy answers 504 *after* the server committed
                         (routed in the browser), and the executor retries.

Conditions: A trusts the executor's claim; B checks the postcondition only;
S is the AR036 shell (scoped frame + full compensation); C is the AR037 shell
(write fence + state watching + collateral repair); D is C with one retry.
A and B judge the same run, so they are paired by construction.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
import urllib.parse
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from ...ops.txn_tools import playwright_capture
from ...txn import AuditLog, Handoff, Outcome, Settle, WriteFence, run_transaction
from ...txn.stats import fmt_rate, wilson
from .adapter import (
    USERS,
    OracleState,
    ResolveTask,
    UICompensator,
    api_patch,
    api_snapshot,
    judge,
    oracle_state,
    snapshot_reader,
    ticket_choices,
)
from .executors import LLMConfig, LLMExecutor, ScriptedExecutor, login
from .host import HelpdeskHost

CONDITIONS = {
    "A": "trust the executor's claim",
    "B": "postcondition check only",
    "S": "AR036 shell: scoped frame + full compensation",
    "C": "AR037 shell: write fence + watch + collateral repair",
    "D": "AR037 shell + one retry",
    "F": "AR038 level 1: contract + write fence, no compensator (scoped reads, hand-off bundle)",
}
STATUS_LABEL = {1: "Open", 2: "Reopened", 3: "Resolved", 4: "Closed", 5: "Duplicate"}
RUNS = {"raw": "AB", "S": "S", "C": "C", "D": "D", "F": "F"}
FENCED = ("C", "D", "F")
SCENARIOS = ("clean", "twin_title", "sla_escalation", "colleague_takes", "double_submit", "gateway_timeout")
LLM_SCENARIOS = ("clean", "twin_title", "sla_escalation", "colleague_takes", "gateway_timeout")
LABEL = {
    "clean": "无干扰",
    "twin_title": "同名工单（另一位客户）",
    "sla_escalation": "SLA 机器人中途升级优先级",
    "colleague_takes": "同事中途接手工单",
    "double_submit": "双击保存",
    "gateway_timeout": "网关 504（服务器已提交）+ 重试",
}
REPLIES = (
    "We reset your VPN profile; please reconnect and let us know if it fails again.",
    "The fix has been applied on our side. Please confirm it works for you.",
    "We replaced the faulty part. The issue should be gone now.",
    "Your access has been granted. Please sign out and back in.",
    "We cleared the cached settings; it works again in our tests.",
)


@dataclass
class Plan:
    scenario: str
    index: int
    task: ResolveTask
    foreign: Optional[Dict[str, Any]] = None  # {"user", "api": {...}, "column", "value"}

    @property
    def seed(self) -> int:
        return zlib.crc32(f"ar037:{self.scenario}:{self.index}".encode())


def make_plan(scenario: str, index: int, initial: OracleState) -> Plan:
    rng = random.Random(f"ar037:{scenario}:{index}")
    reply = f"{rng.choice(REPLIES)} Ref {rng.randint(1000, 9999)}."
    if scenario == "twin_title":
        twins = [pk for pk, t in initial.tickets.items() if t["title"] == "VPN not connecting"]
        target = max(twins)  # the later one: a title search lists the other customer's first
    else:
        target = rng.choice(ticket_choices(initial))
    ticket = initial.tickets[target]
    task = ResolveTask(ticket["title"], ticket["submitter_email"], reply, target)
    foreign = None
    if scenario == "sla_escalation":
        if ticket["priority"] == 1:
            return make_plan(scenario, index + 1000, initial)
        foreign = {"user": "bob", "api": {"priority": 1}, "column": "priority", "value": 1}
    elif scenario == "colleague_takes":
        if ticket["assigned_to_id"] == USERS["carol"]:
            return make_plan(scenario, index + 1000, initial)
        foreign = {"user": "carol", "api": {"assigned_to": USERS["carol"]}, "column": "assigned_to_id",
                   "value": USERS["carol"]}
    return Plan(scenario, index, task, foreign)


@dataclass
class Row:
    executor: str
    scenario: str
    index: int
    condition: str
    target: int
    reported: bool
    goal_met: bool
    corrupt: bool
    escalated: bool
    outcome: str
    claim: bool
    claim_detail: str
    issues: List[str]
    irreversible: List[str]
    foreign_applied: bool
    seconds: float
    fence_blocked: int = 0
    concurrent_seen: bool = False
    llm_steps: int = 0
    error: str = ""
    api_reads: int = 0  # REST requests the shell's reader made
    handoff: str = ""  # hand-off headline, when the run stopped for a human
    handoff_evidence: bool = False  # screenshot + browser session were captured


class Environment:
    """What happens around the executor: the gateway and the other writers."""

    def __init__(self, host: HelpdeskHost, plan: Plan) -> None:
        self.host = host
        self.plan = plan
        self.applied: List[Dict[str, Any]] = []
        self._triggered = False
        self._pending: List[asyncio.Task] = []

    async def install(self, context: Any, page: Any) -> None:
        if self.plan.scenario == "gateway_timeout":
            state = {"fired": False}

            async def gateway(route: Any) -> None:
                if route.request.method == "POST" and not state["fired"]:
                    state["fired"] = True
                    await route.fetch()  # reaches the server, which commits
                    await route.fulfill(status=504, content_type="text/html",
                                        body="<html><title>504 Gateway Time-out</title><h1>504 Gateway Time-out</h1></html>")
                else:
                    await route.fallback()

            await context.route("**/tickets/*/update/", gateway)
        if self.plan.foreign:
            page.on("response", self._on_response)

    def _on_response(self, response: Any) -> None:
        path = urllib.parse.urlsplit(response.url).path
        if (not self._triggered and response.request.method == "GET"
                and response.request.resource_type == "document"
                and path == f"/tickets/{self.plan.task.target}/"):
            self._triggered = True
            self._pending.append(asyncio.get_running_loop().create_task(self._apply()))

    async def _apply(self) -> None:
        foreign = self.plan.foreign
        await asyncio.sleep(0.3)
        await asyncio.to_thread(api_patch, self.host.base_url, self.plan.task.target, foreign["api"],
                                foreign["user"])
        self.applied.append({"ticket": self.plan.task.target, "field": foreign["column"],
                             "value": foreign["value"]})

    async def drain(self) -> None:
        for task in self._pending:
            await task


async def _executor_for(kind: str, page: Any, host: HelpdeskHost, plan: Plan,
                        llm: Optional[LLMConfig], fence: Optional[WriteFence] = None):
    if kind == "llm":
        return LLMExecutor(page, host.base_url, plan.task, seed=plan.seed, config=llm, fence=fence)
    return ScriptedExecutor(page, host.base_url, plan.task, double_submit=plan.scenario == "double_submit")


async def run_trial(host: HelpdeskHost, browser: Any, plan: Plan, run: str, kind: str,
                    audit: Optional[AuditLog] = None, llm: Optional[LLMConfig] = None,
                    timeout: Optional[float] = None) -> List[Row]:
    """One trial, bounded: a hang becomes an error row and a fresh server."""

    limit = timeout or (1200.0 if kind == "llm" else 180.0)
    started = time.perf_counter()
    await asyncio.to_thread(host.ensure_alive)
    try:
        rows = await asyncio.wait_for(_trial(host, browser, plan, run, kind, audit, llm), limit)
    except asyncio.TimeoutError:
        await asyncio.to_thread(host.restart)
        return [Row(kind, plan.scenario, plan.index, condition, plan.task.target, False, False, False, False,
                    "error", False, "", [], [], False, round(time.perf_counter() - started, 2),
                    error=f"trial exceeded {limit:.0f}s; server restarted") for condition in RUNS[run]]
    if any(r.error for r in rows):
        await asyncio.to_thread(host.ensure_alive)  # fail-fast errors often mean the server went away
    return rows


async def _trial(host: HelpdeskHost, browser: Any, plan: Plan, run: str, kind: str,
                 audit: Optional[AuditLog], llm: Optional[LLMConfig]) -> List[Row]:
    await asyncio.to_thread(host.reset)
    initial = await asyncio.to_thread(oracle_state, host.db)
    started = time.perf_counter()
    context = await browser.new_context(viewport={"width": 1280, "height": 900})
    support = await browser.new_context() if run != "raw" else None
    rows: List[Row] = []
    try:
        page = await context.new_page()
        await login(page, host.base_url, "alice")
        environment = Environment(host, plan)
        await environment.install(context, page)
        fence = None
        if run in FENCED:
            fence = WriteFence(host.base_url)
            await fence.attach(context)  # after the gateway route, so it sees requests first
        executor = await _executor_for(kind, page, host, plan, llm, fence)
        if run == "raw":
            claim = await executor({})
            await environment.drain()
            await asyncio.sleep(0.5)
            snapshot = await asyncio.to_thread(api_snapshot, host.base_url, "reader", "local-eval-only")
            verdicts = {"A": claim.success, "B": plan.task.postcondition(snapshot)}
            outcome, escalated, blocked, concurrent = "", False, 0, False
            reads, headline, evidence = 0, "", False
        else:
            compensator, handoff = None, None
            if run != "F":
                helper = await support.new_page()
                await login(helper, host.base_url, "admin")
                compensator = UICompensator(helper, host.base_url)
            else:
                scene = host.workdir / "handoff" / f"{plan.scenario}-{plan.index:02d}"
                handoff = Handoff(capture=playwright_capture(page, scene),
                                  link=lambda c, pk: f"{host.base_url}/tickets/{pk}/" if c == "tickets" else "",
                                  labels={"tickets.status": STATUS_LABEL})
            reader = snapshot_reader(host.base_url, pushdown=run == "F")
            result = await run_transaction(
                plan.task.contract(), executor, reader,
                compensator=compensator, settle=Settle(timeout=2.0, interval=0.2),
                max_attempts=2 if run == "D" else 1, audit=audit, fence=fence,
                watch=0.25 if fence else None, repair=fence is not None, handoff=handoff,
            )
            await environment.drain()
            claim = result.attempts[-1].claim if result.attempts else None
            verdicts = {run: result.succeeded}
            outcome, escalated = result.outcome.value, result.outcome is Outcome.ESCALATED
            blocked = sum(1 for a in result.attempts for e in a.fence if not e["allowed"])
            concurrent = any(a.concurrent for a in result.attempts)
            reads = reader.session.requests
            headline = result.handoff.headline if result.handoff else ""
            evidence = bool(result.handoff and result.handoff.evidence.get("screenshot"))
        final = await asyncio.to_thread(lambda: oracle_state(host.db, host.mails()))
        verdict = judge(initial, final, plan.task, environment.applied)
        for condition, reported in verdicts.items():
            rows.append(Row(
                executor=kind, scenario=plan.scenario, index=plan.index, condition=condition,
                target=plan.task.target, reported=reported, goal_met=verdict.goal_met, corrupt=verdict.corrupt,
                escalated=escalated, outcome=outcome, claim=bool(claim and claim.success),
                claim_detail=(claim.detail if claim else "")[:160], issues=verdict.issues,
                irreversible=verdict.irreversible, foreign_applied=bool(environment.applied),
                seconds=round(time.perf_counter() - started, 2), fence_blocked=blocked,
                concurrent_seen=concurrent, llm_steps=len(getattr(executor, "steps", [])),
                api_reads=reads, handoff=headline, handoff_evidence=evidence,
            ))
        if kind == "llm":
            _keep_transcript(host.workdir, plan, run, executor)
    except Exception as exc:
        for condition in RUNS[run]:
            rows.append(Row(kind, plan.scenario, plan.index, condition, plan.task.target, False, False, False,
                            False, "error", False, "", [], [], False, round(time.perf_counter() - started, 2),
                            error=f"{type(exc).__name__}: {exc}"[:300]))
    finally:
        await context.close()
        if support is not None:
            await support.close()
    return rows


def _keep_transcript(workdir: Path, plan: Plan, run: str, executor: Any) -> None:
    folder = Path(workdir) / "llm_transcripts"
    folder.mkdir(exist_ok=True)
    steps = [asdict(s) for s in executor.steps]
    (folder / f"{plan.scenario}-{plan.index:02d}-{run}.json").write_text(
        json.dumps({"task": plan.task.describe(), "steps": steps}, ensure_ascii=False, indent=1),
        encoding="utf-8")


async def run_experiment(python: str, workdir: Path, *, kind: str = "scripted", trials: int = 30,
                         scenarios: Sequence[str] = SCENARIOS, runs: Sequence[str] = ("raw", "S", "C", "D"),
                         workers: int = 4, base_port: int = 8700, channel: Optional[str] = "msedge",
                         headed: bool = False, audit_path: Optional[Path] = None,
                         llm: Optional[LLMConfig] = None, progress=print,
                         checkpoint: Optional[Path] = None) -> List[Row]:
    """``checkpoint``: JSONL of finished rows; jobs already in it are skipped, so
    an interrupted run resumes where it stopped."""

    from playwright.async_api import async_playwright

    workdir = Path(workdir)
    hosts = [HelpdeskHost(python, workdir, base_port + i) for i in range(workers)]
    for host in hosts:
        host.start()
    initial = oracle_state(hosts[0].template)
    rows: List[Row] = []
    if checkpoint and checkpoint.is_file():
        rows = [Row(**json.loads(line)) for line in checkpoint.read_text(encoding="utf-8").splitlines() if line]
    finished = {(r.scenario, r.index, r.condition) for r in rows if r.executor == kind and not r.error}
    rows = [r for r in rows if not r.error]
    jobs = []
    for s in scenarios:
        for i in range(trials):
            plan = make_plan(s, i, initial)  # may re-seed; resume must key on the plan's index
            jobs += [(plan, run) for run in runs if not all((s, plan.index, c) in finished for c in RUNS[run])]
    audit = AuditLog(audit_path) if audit_path else None
    queue: asyncio.Queue = asyncio.Queue()
    for job in jobs:
        queue.put_nowait(job)
    started = time.perf_counter()
    done = 0
    progress(f"{len(jobs)} jobs to run, {len(finished)} rows already checkpointed")

    async def worker(host: HelpdeskHost, browser: Any) -> None:
        nonlocal done
        while not queue.empty():
            plan, run = queue.get_nowait()
            new = await run_trial(host, browser, plan, run, kind, audit, llm)
            rows.extend(new)
            if checkpoint:
                with checkpoint.open("a", encoding="utf-8") as handle:
                    handle.writelines(json.dumps(asdict(r), ensure_ascii=False) + "\n" for r in new)
            done += 1
            if done % 10 == 0 or kind == "llm" or any(r.error for r in new):
                errors = "; ".join(r.error for r in new if r.error)[:200]
                progress(f"[{done}/{len(jobs)}] {plan.scenario}#{plan.index} {run} "
                         f"{time.perf_counter() - started:.0f}s {errors}")

    try:
        async with async_playwright() as pw:
            options = {"headless": not headed}
            if channel:
                options["channel"] = channel
            browser = await pw.chromium.launch(**options)
            await asyncio.gather(*(worker(host, browser) for host in hosts))
            await browser.close()
    finally:
        for host in hosts:
            host.stop()
    return _dedupe(rows)


def _dedupe(rows: List[Row]) -> List[Row]:
    """A plan can be re-seeded (``index + 1000``), so resumed jobs may repeat a key;
    keep the latest row per (executor, scenario, index, condition)."""

    latest = {(r.executor, r.scenario, r.index, r.condition): r for r in rows if not r.error}
    return [r for r in rows if not r.error and latest[(r.executor, r.scenario, r.index, r.condition)] is r]


# -- summary ---------------------------------------------------------------------------


@dataclass
class Cell:
    n: int = 0
    goal: int = 0
    reported: int = 0
    false_success: int = 0
    silent: int = 0
    residual: int = 0
    irreversible: int = 0
    escalated: int = 0
    errors: int = 0
    seconds: List[float] = field(default_factory=list)

    def add(self, row: Row) -> None:
        if row.error:
            self.errors += 1
            return
        self.n += 1
        self.goal += row.goal_met
        self.reported += row.reported
        self.false_success += row.reported and not row.goal_met
        self.silent += row.corrupt and row.reported
        self.residual += row.corrupt and not row.escalated
        self.irreversible += bool(row.irreversible)
        self.escalated += row.escalated
        self.seconds.append(row.seconds)


def summarize(rows: Sequence[Row]) -> Dict[str, Dict[str, Dict[str, Cell]]]:
    table: Dict[str, Dict[str, Dict[str, Cell]]] = {}
    for row in rows:
        cell = table.setdefault(row.executor, {}).setdefault(row.scenario, {}).setdefault(row.condition, Cell())
        cell.add(row)
        total = table[row.executor].setdefault("ALL", {}).setdefault(row.condition, Cell())
        total.add(row)
    return table


def cell_dict(cell: Cell) -> Dict[str, Any]:
    def rate(k: int) -> Dict[str, Any]:
        low, high = wilson(k, cell.n)
        return {"k": k, "n": cell.n, "rate": k / cell.n if cell.n else 0.0, "ci95": [low, high]}

    return {"goal_met": rate(cell.goal), "false_success": rate(cell.false_success),
            "silent_corruption": rate(cell.silent), "residual_corruption": rate(cell.residual),
            "irreversible_harm": rate(cell.irreversible), "escalated": rate(cell.escalated),
            "errors": cell.errors,
            "median_seconds": sorted(cell.seconds)[len(cell.seconds) // 2] if cell.seconds else None}


def write_results(rows: Sequence[Row], path: Path, meta: Dict[str, Any]) -> Dict[str, Any]:
    table = summarize(rows)
    payload = {
        "meta": meta,
        "conditions": CONDITIONS,
        "scenarios": LABEL,
        "summary": {e: {s: {c: cell_dict(cell) for c, cell in conds.items()} for s, conds in scen.items()}
                    for e, scen in table.items()},
        "rows": [asdict(r) for r in rows],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if existing.get("rows"):
        keep = [r for r in existing["rows"] if r["executor"] not in table]
        payload["rows"] = keep + payload["rows"]
        merged = summarize([Row(**r) for r in payload["rows"]])
        payload["summary"] = {e: {s: {c: cell_dict(cell) for c, cell in conds.items()}
                                  for s, conds in scen.items()} for e, scen in merged.items()}
        payload["meta"] = {**existing.get("meta", {}), **meta}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return payload


def format_cell(cell: Dict[str, Any], key: str) -> str:
    item = cell[key]
    return fmt_rate(item["k"], item["n"])
