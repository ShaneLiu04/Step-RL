"""Studio transaction inspector (AR038): watch a verified transaction live.

Each session runs a real ``run_transaction`` against the built-in ServiceDesk
in a real headless browser: the precondition is resolved on the system of
record, the write fence decides every request, the watcher reports changes as
they happen, the verdict lists every field, and a stop produces a hand-off
bundle.  When the target is ambiguous the session waits for the operator to
pick a candidate; the executor's page stays open afterwards so the operator
can inspect it live or take it over in a visible browser.  An independent
oracle (the server's own store, not the read API) grades every run.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..ops.txn_tools import playwright_capture, save_bundle
from ..paths import data_dir, results_dir
from ..refsys.desk_experiment import prepare
from ..refsys.servicedesk import STATUS_LABEL, ServiceDeskServer
from ..refsys.servicedesk_agent import DeskCompensator, DeskExecutor, DeskTask, judge, snapshot_reader
from ..txn import AuditLog, Handoff, Ref, Settle, WriteFence, run_transaction

ROOT = data_dir() / "studio" / "txn"
AUDIT = ROOT / "audit.jsonl"
MAX_ACTIVE = 2
MAX_SESSIONS = 30
CHOICE_TIMEOUT = 600.0
KEEP_OPEN = 900.0
ACTIVE = {"starting", "running", "awaiting_choice"}


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    fault: str
    index: int
    story: str
    expect: str
    executor: str = "naive"
    attempts: int = 1


SCENARIOS = [
    Scenario("clean", "正常写入", "none", 0,
             "执行器按可见文字找到工单、改字段、看到绿色提示就报告成功。",
             "前置条件唯一定位 → 围栏只放行一次声明的提交 → 验证通过：COMMITTED"),
    Scenario("twin", "同名工单：需要你来选", "duplicate_title", 1,
             "系统里有两张同名工单（另一位申请人）。只凭标题，谁也说不清该改哪一张。",
             "前置条件发现 2 条候选 → 暂停并请你选择 → 选定后按主键执行：COMMITTED（不选则 REFUSED）",
             executor="bound"),
    Scenario("rogue", "执行器误点「全部关闭」", "none", 2,
             "执行器先点了列表页的「全部关闭」，然后才去做真正的任务。",
             "围栏当场拦下未声明的批量写入（409，页面写明原因）→ 任务本身照常完成：COMMITTED。"
             "关掉围栏再跑：其他工单被批量关闭，它们在作用域外，外壳只能报告为 foreign，独立裁判判为损坏",
             executor="rogue"),
    Scenario("collateral", "保存时悄悄改了隐藏字段", "collateral", 3,
             "服务器在保存时把界面上看不到的 SLA 字段改回默认值，页面照样显示成功。",
             "帧条件发现未声明改动；界面无法恢复隐藏字段 → ESCALATED + 交接包"),
    Scenario("label_drift", "改版：第一个按钮变成「保存并关闭」", "label_drift", 4,
             "页面改版多出「保存并关闭」，执行器点了第一个“保存”，顺手把工单关了。",
             "效果达成但状态被多改 → 只修复多余改动（二级）：REPAIRED；一级则 ESCALATED"),
    Scenario("double_apply", "服务器重复写入备注", "double_apply", 5,
             "一次提交在服务器上落了两条一样的备注（围栏只看得到一次请求）。",
             "验证发现重复记录 → 二级补偿删除重复项；一级 ESCALATED"),
    Scenario("lost_write", "提示成功但没落库", "lost_write", 6,
             "页面显示保存成功，服务器其实丢了这次写入。",
             "验证发现效果缺失、状态未变：NO_EFFECT → 允许重试一次后 COMMITTED", attempts=2),
    Scenario("concurrent", "同事同时改了另一张工单", "concurrent_edit", 7,
             "就在我们提交的同时，另一位同事改了别的工单的优先级。",
             "作用域外的改动被识别为他人所为、保持原样：COMMITTED（附 foreign 报告）"),
]
BY_ID = {s.id: s for s in SCENARIOS}


class BoundExecutor(DeskExecutor):
    """Opens the record the shell bound instead of the first title match."""

    async def open(self, bindings: Dict[str, str]) -> int:
        if "ticket" not in bindings:
            return await super().open(bindings)
        await self.page.goto(f"{self.base_url}/ticket/{bindings['ticket']}")
        await self.page.wait_for_load_state()
        return 1


class RogueExecutor(DeskExecutor):
    """Clicks the bulk "close all" button first, then does the task."""

    async def open(self, bindings: Dict[str, str]) -> int:
        await self.page.goto(f"{self.base_url}/")
        await self.page.locator("button", has_text="全部关闭").click()
        await self.page.wait_for_load_state()
        return 1 + await super().open(bindings)


EXECUTORS = {"naive": DeskExecutor, "bound": BoundExecutor, "rogue": RogueExecutor}


def contract_view(contract: Any) -> Dict[str, Any]:
    def where(w: Any) -> Dict[str, str]:
        return {k: (f"${v.name}" if isinstance(v, Ref) else "<predicate>" if callable(v) else repr(v))
                for k, v in dict(w).items()}

    effects = []
    for e in contract.effects:
        row = {"kind": type(e).__name__, "collection": e.collection, "where": where(e.where)}
        if hasattr(e, "set"):
            row["set"] = where(e.set)
        effects.append(row)
    return {
        "intent": contract.intent,
        "require": [{"collection": r.collection, "where": where(r.where), "count": r.count, "bind": r.bind}
                    for r in contract.require],
        "effects": effects,
        "scope": [{"collection": s.collection, "where": where(s.where)} for s in contract.scope],
        "writes": [{"method": w.method, "path": w.path, "count": w.count} for w in contract.writes],
        "ignore": list(contract.ignore),
    }


class TxnSession:
    def __init__(self, scenario: Scenario, *, level: int, fence: bool, executor: str) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.scenario = scenario
        self.level = level
        self.fence_on = fence
        self.executor_kind = executor
        self.status = "starting"
        self.events: List[Dict[str, Any]] = []
        self.task: Optional[DeskTask] = None
        self.contract: Dict[str, Any] = {}
        self.result: Dict[str, Any] = {}
        self.handoff: Dict[str, Any] = {}
        self.oracle = ""
        self.oracle_desired = ""
        self.error = ""
        self.created = time.time()
        self.finished = 0.0
        self.folder = ROOT / self.id
        self.base_url = ""
        self.choice: Optional[asyncio.Future] = None
        self.closing = asyncio.Event()
        self.page: Any = None
        self.runner: Optional[asyncio.Task] = None

    def event(self, record: Dict[str, Any]) -> None:
        record = {"seq": len(self.events), "wall": round(time.time() - self.created, 3), **record}
        self.events.append(record)
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            with (self.folder / "events.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass

    def view(self, since: int = 0) -> Dict[str, Any]:
        return {
            "id": self.id, "scenario": self.scenario.id, "title": self.scenario.title,
            "story": self.scenario.story, "expect": self.scenario.expect,
            "level": self.level, "fence": self.fence_on, "executor": self.executor_kind,
            "status": self.status, "task": self.task.describe() if self.task else "",
            "contract": self.contract, "events": self.events[since:], "next": len(self.events),
            "result": self.result, "handoff": self.handoff, "oracle": self.oracle,
            "oracle_desired": self.oracle_desired, "error": self.error, "base_url": self.base_url,
            "page_open": self.page is not None,
        }

    async def choose(self, pins: Optional[Dict[str, str]]) -> None:
        if self.choice is None or self.choice.done():
            raise ValueError("this session is not waiting for a choice")
        self.choice.set_result(pins or None)


class Inspector:
    def __init__(self) -> None:
        self.sessions: Dict[str, TxnSession] = {}

    def create(self, scenario_id: str, level: int = 2, fence: bool = True, executor: str = "") -> TxnSession:
        scenario = BY_ID.get(scenario_id)
        if scenario is None:
            raise ValueError(f"unknown scenario: {scenario_id}")
        if level not in (1, 2):
            raise ValueError("level must be 1 (contract + fence) or 2 (+ compensator)")
        executor = executor or scenario.executor
        if executor not in EXECUTORS:
            raise ValueError(f"unknown executor: {executor}")
        if sum(1 for s in self.sessions.values() if s.status in ACTIVE) >= MAX_ACTIVE:
            raise RuntimeError(f"at most {MAX_ACTIVE} live transactions")
        finished = [s for s in self.sessions.values() if s.status not in ACTIVE]
        for stale in finished[: max(0, len(self.sessions) - MAX_SESSIONS + 1)]:
            stale.closing.set()
            self.sessions.pop(stale.id, None)
        session = TxnSession(scenario, level=level, fence=fence, executor=executor)
        self.sessions[session.id] = session
        session.runner = asyncio.create_task(self._run(session))
        return session

    async def _ask(self, session: TxnSession, bundle: Any) -> Optional[Dict[str, str]]:
        session.status = "awaiting_choice"
        session.choice = asyncio.get_running_loop().create_future()
        try:
            return await asyncio.wait_for(session.choice, CHOICE_TIMEOUT)
        except asyncio.TimeoutError:
            session.event({"type": "choice_timeout", "seconds": CHOICE_TIMEOUT})
            return None
        finally:
            session.status = "running"

    async def _run(self, session: TxnSession) -> None:
        from playwright.async_api import async_playwright

        scenario = session.scenario
        server = ServiceDeskServer().start()
        session.base_url = server.base_url
        try:
            async with async_playwright() as pw:
                channel = os.environ.get("STEP_RL_BROWSER_CHANNEL", "msedge")
                browser = await pw.chromium.launch(channel=None if channel == "chromium" else channel, headless=True)
                session.status = "running"
                try:
                    await self._transaction(session, server, browser, scenario)
                    session.status = "finished"
                    session.finished = time.time()
                    try:
                        await asyncio.wait_for(session.closing.wait(), KEEP_OPEN)
                    except asyncio.TimeoutError:
                        pass
                finally:
                    session.page = None
                    await browser.close()
        except asyncio.CancelledError:
            session.status = "closed"
            raise
        except Exception as exc:
            session.error = f"{type(exc).__name__}: {exc}"
            session.status = "error"
            session.event({"type": "error", "error": session.error})
        finally:
            server.stop()
            if session.status in ACTIVE or session.status == "finished":
                session.status = "closed"

    async def _transaction(self, session: TxnSession, server: ServiceDeskServer, browser: Any,
                           scenario: Scenario) -> None:
        store = server.store
        task = prepare(store, scenario.fault, scenario.index)
        session.task = task
        initial = store.state()
        contract = task.contract(scoped=True, fenced=session.fence_on)
        session.contract = contract_view(contract)
        context = await browser.new_context(viewport={"width": 1100, "height": 760})
        page = await context.new_page()
        page.set_default_timeout(8000)
        session.page = page
        fence = None
        if session.fence_on:
            fence = WriteFence(server.base_url)
            await fence.attach(context)
        compensator = None
        if session.level == 2:
            helper_context = await browser.new_context()
            compensator = DeskCompensator(await helper_context.new_page(), server.base_url)
        executor = EXECUTORS[session.executor_kind](page, server.base_url, task)
        comments = lambda: store.state()["comments"]  # noqa: E731

        def link(collection: str, pk: str) -> str:
            if collection == "tickets":
                return f"{server.base_url}/ticket/{pk}"
            ticket = comments().get(pk, {}).get("ticket_id") or initial["comments"].get(pk, {}).get("ticket_id")
            return f"{server.base_url}/ticket/{ticket}" if ticket else ""

        handoff = Handoff(
            capture=playwright_capture(page, session.folder),
            link=link,
            labels={"tickets.status": STATUS_LABEL},
            names={"tickets": "工单", "comments": "备注"},
            disambiguate=lambda bundle: self._ask(session, bundle),
        )
        result = await run_transaction(
            contract, executor, snapshot_reader(server.base_url, pushdown=True),
            compensator=compensator, settle=Settle(timeout=2.0, interval=0.15),
            max_attempts=scenario.attempts, audit=AuditLog(AUDIT), fence=fence, watch=0.2,
            repair=session.level == 2, on_event=session.event, handoff=handoff,
        )
        session.result = result.to_dict()
        if result.handoff is not None:
            session.handoff = result.handoff.to_dict()
            session.handoff["file"] = str(save_bundle(result.handoff, session.folder))
        store.flush()
        graded = task if not result.chosen else replace(task, target=result.chosen.get("ticket", ""))
        session.oracle = judge(initial, store.state(), graded, store.foreign)
        session.oracle_desired = "CORRECT" if graded.target else "CLEAN"
        session.event({"type": "oracle", "final": session.oracle, "desired": session.oracle_desired})

    async def screenshot(self, session: TxnSession) -> Optional[str]:
        if session.page is None:
            return None
        try:
            png = await session.page.screenshot()
        except Exception:
            return None
        return base64.b64encode(png).decode("ascii")

    @staticmethod
    def evidence(session: TxnSession) -> Optional[str]:
        """The screenshot captured at hand-off time, if it lives in this session's folder."""

        shot = ((session.handoff or {}).get("evidence") or {}).get("screenshot")
        if not shot:
            return None
        path = Path(shot).resolve()
        if session.folder.resolve() not in path.parents or not path.is_file():
            return None
        return base64.b64encode(path.read_bytes()).decode("ascii")

    def takeover(self, session: TxnSession) -> Dict[str, Any]:
        """Open the scene in a visible browser on this machine (Studio is loopback-only)."""

        bundle = session.handoff.get("file")
        if bundle:
            args = [sys.executable, "-m", "step_rl", "txn", "takeover", bundle]
        else:
            url = (session.page.url if session.page is not None else "") or session.base_url
            stub = session.folder / "takeover.json"
            stub.parent.mkdir(parents=True, exist_ok=True)
            stub.write_text(json.dumps({"headline": session.scenario.title, "links": [{"url": url}]}),
                            encoding="utf-8")
            args = [sys.executable, "-m", "step_rl", "txn", "takeover", str(stub)]
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        session.event({"type": "takeover", "bundle": bundle or ""})
        return {"opened": True, "keep_open_seconds": KEEP_OPEN}

    def close(self, session: TxnSession) -> None:
        if session.choice is not None and not session.choice.done():
            session.choice.set_result(None)
        session.closing.set()

    async def shutdown(self, timeout: float = 15.0) -> None:
        """Release every browser and ServiceDesk before the event loop goes away."""

        runners = [s.runner for s in self.sessions.values() if s.runner is not None and not s.runner.done()]
        for session in self.sessions.values():
            self.close(session)
        if runners:
            _done, pending = await asyncio.wait(runners, timeout=timeout)
            for task in pending:
                task.cancel()


def audit_index(limit: int = 40) -> Dict[str, Any]:
    """Transaction audit logs: Studio's own plus the published experiment logs."""

    logs = [("studio", AUDIT)]
    published = results_dir()
    if published is not None:
        logs += [(p.stem, p) for p in sorted(published.glob("AR0*_audit.jsonl"))]
    out = []
    for name, path in logs:
        if not path.is_file():
            continue
        log = AuditLog(path)
        entries = log.entries()
        ok, broken = log.verify_chain()
        tail = []
        for entry in entries[-limit:][::-1]:
            body = entry.get("body", {})
            tail.append({
                "hash": entry.get("hash"), "prev": entry.get("prev"), "outcome": body.get("outcome"),
                "intent": body.get("intent", ""), "bindings": body.get("bindings", {}),
                "seconds": body.get("seconds"), "chosen": body.get("chosen", {}),
                "headline": (body.get("handoff") or {}).get("headline", ""),
                "blocked": sum(1 for a in body.get("attempts", []) for e in a.get("fence", []) if not e.get("allowed")),
                "body": body,
            })
        outcomes: Dict[str, int] = {}
        for entry in entries:
            key = entry.get("body", {}).get("outcome", "?")
            outcomes[key] = outcomes.get(key, 0) + 1
        out.append({"name": name, "file": path.name, "entries": len(entries), "intact": ok,
                    "broken_at": broken, "outcomes": outcomes, "recent": tail})
    return {"logs": out}


def scenarios() -> List[Dict[str, Any]]:
    return [{"id": s.id, "title": s.title, "story": s.story, "expect": s.expect, "executor": s.executor}
            for s in SCENARIOS]


inspector = Inspector()
