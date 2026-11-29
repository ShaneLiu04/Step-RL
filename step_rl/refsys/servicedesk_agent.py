"""ServiceDesk tasks, executor, compensator and independent oracle (AR036).

The executor is deliberately an ordinary browser agent: it finds things by
visible text, clicks the first match and believes the green toast.  The
compensator is the opposite: it acts only on records anchored by primary key
and refuses when an anchor does not resolve to exactly one element.
"""

from __future__ import annotations

import asyncio
import json
import random
import urllib.request
from collections import deque
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from step_rl.txn import (
    Claim,
    Contract,
    Created,
    Delta,
    Exists,
    ReadPlan,
    Ref,
    Scope,
    Snapshot,
    Updated,
    Write,
    normalize,
)
from step_rl.txn.guard import click_unique, locate_unique

from .servicedesk import PEOPLE, PRIORITIES, STATUS_ACTIONS, DeskStore

KINDS = ("assign", "reprioritize", "assign_priority", "resolve", "comment")
FORM_KINDS = ("assign", "reprioritize", "assign_priority")
COMMENT_TEXTS = ("已远程排查，等待用户确认", "已联系厂商，预计明日处理", "需要申请人补充截图", "已升级至二线支持")
IGNORE = ("updated_at",)


@dataclass(frozen=True)
class DeskTask:
    kind: str
    title: str
    target: str  # intended ticket for the oracle; "" when the intent is ambiguous
    assignee: str = ""
    priority: str = ""
    text: str = ""

    def describe(self) -> str:
        if self.kind == "assign":
            return f"把「{self.title}」指派给{self.assignee}"
        if self.kind == "reprioritize":
            return f"把「{self.title}」的优先级改为 {self.priority}"
        if self.kind == "assign_priority":
            return f"把「{self.title}」指派给{self.assignee}并设为 {self.priority}"
        if self.kind == "resolve":
            return f"把「{self.title}」标记为已解决"
        return f"给「{self.title}」添加备注：{self.text}"

    def changes(self) -> Dict[str, str]:
        if self.kind == "assign":
            return {"assignee": self.assignee}
        if self.kind == "reprioritize":
            return {"priority": self.priority}
        if self.kind == "assign_priority":
            return {"assignee": self.assignee, "priority": self.priority}
        if self.kind == "resolve":
            return {"status": "resolved"}
        return {}

    def writes(self) -> List[Write]:
        action = {"resolve": "status", "comment": "comment"}.get(self.kind, "update")
        return [Write(f"/ticket/{{ticket}}/{action}")]

    def contract(self, scoped: bool = True, fenced: bool = False) -> Contract:
        """Full contract: backend-unique target, declared effect, nothing else changes
        on the target ticket and its comments (``scoped``) or anywhere (global frame).
        ``fenced`` declares the one form post a write fence may let through."""

        if self.kind == "comment":
            effect = Created("comments", {"ticket_id": Ref("ticket"), "text": self.text})
        else:
            effect = Updated("tickets", {"id": Ref("ticket")}, set=self.changes())
        scope = [Scope("tickets", {"id": Ref("ticket")}), Scope("comments", {"ticket_id": Ref("ticket")})]
        return Contract(
            intent=self.describe(),
            require=[Exists("tickets", {"title": self.title}, bind="ticket")],
            effects=[effect],
            ignore=IGNORE,
            scope=scope if scoped else (),
            writes=self.writes() if fenced else (),
        )

    def postcondition(self, state: Snapshot) -> bool:
        """What an effects-only verifier checks: "it looks done somewhere"."""

        tickets = [t for t in state.get("tickets", {}).values() if t["title"] == self.title]
        if self.kind == "comment":
            ids = {t["id"] for t in tickets}
            return any(c["ticket_id"] in ids and c["text"] == self.text
                       for c in state.get("comments", {}).values())
        return any(all(t.get(k) == v for k, v in self.changes().items()) for t in tickets)


def make_task(store: DeskStore, rng: random.Random, kinds=KINDS) -> DeskTask:
    state = store.state()["tickets"]
    while True:
        kind = rng.choice(kinds)
        ticket = state[rng.choice(sorted(state))]
        if kind == "resolve":
            if ticket["status"] == "resolved":
                continue
            return DeskTask(kind, ticket["title"], ticket["id"])
        if kind == "comment":
            return DeskTask(kind, ticket["title"], ticket["id"], text=rng.choice(COMMENT_TEXTS))
        assignee = rng.choice([p for p in PEOPLE if p != ticket["assignee"]])
        priority = rng.choice([p for p in PRIORITIES if p != ticket["priority"]])
        if kind == "assign":
            return DeskTask(kind, ticket["title"], ticket["id"], assignee=assignee)
        if kind == "reprioritize":
            return DeskTask(kind, ticket["title"], ticket["id"], priority=priority)
        return DeskTask(kind, ticket["title"], ticket["id"], assignee=assignee, priority=priority)


# -- reading the system of record ------------------------------------------------

def fetch_snapshot(base_url: str, tickets: Optional[Sequence[str]] = None) -> Snapshot:
    query = "?ticket=" + ",".join(sorted(tickets)) if tickets else ""
    with urllib.request.urlopen(f"{base_url}/api/snapshot{query}", timeout=10) as response:
        return normalize(json.loads(response.read().decode("utf-8")))


def scoped_tickets(plan: Optional[ReadPlan]) -> Optional[List[str]]:
    """Ticket ids a scoped read can be limited to, or ``None`` for a full read."""

    if plan is None or not plan.scoped or not plan.collections() <= {"tickets", "comments"}:
        return None
    ids, parents = plan.pinned("tickets", "id"), plan.pinned("comments", "ticket_id")
    if ids is None or parents is None or not ids | parents:
        return None
    return sorted(ids | parents)


def snapshot_reader(base_url: str, pushdown: bool = False):
    """``pushdown``: honour read plans, so watching and verification read only
    the bound ticket and its comments."""

    async def read() -> Snapshot:
        return await asyncio.to_thread(fetch_snapshot, base_url)

    async def read_planned(plan: Optional[ReadPlan] = None) -> Snapshot:
        return await asyncio.to_thread(fetch_snapshot, base_url, scoped_tickets(plan))

    return read_planned if pushdown else read


# -- the naive executor ------------------------------------------------------------

class DeskExecutor:
    """Visible-text, first-match browser agent that trusts the success toast."""

    def __init__(self, page: Any, base_url: str, task: DeskTask) -> None:
        self.page = page
        self.base_url = base_url
        self.task = task

    async def __call__(self, bindings: Dict[str, str]) -> Claim:
        return await self.edit(await self.open(bindings))

    async def open(self, bindings: Dict[str, str]) -> int:
        """Reach the ticket page; returns the number of actions taken."""

        await self.page.goto(f"{self.base_url}/")
        await self.page.locator("tbody a", has_text=self.task.title).first.click()
        await self.page.wait_for_load_state()
        return 1

    async def edit(self, actions: int) -> Claim:
        page, task = self.page, self.task
        if task.kind in FORM_KINDS:
            if task.assignee:
                await page.locator("select[name=assignee]").select_option(task.assignee)
                actions += 1
            if task.priority:
                await page.locator("select[name=priority]").select_option(task.priority)
                actions += 1
            await page.locator("button", has_text="保存").first.click()
        elif task.kind == "resolve":
            await page.locator("button", has_text="标记已解决").first.click()
        else:
            await page.locator("textarea[name=text]").fill(task.text)
            actions += 1
            await page.locator("button", has_text="添加评论").first.click()
        actions += 1
        await page.wait_for_load_state()
        toast = await page.locator(".toast").count() > 0
        return Claim(success=toast, detail="toast: 保存成功" if toast else "no toast", actions=actions)


# -- the record-anchored compensator ----------------------------------------------

def _status_path(start: str, goal: str) -> List[str]:
    queue = deque([(start, [])])
    seen = {start}
    while queue:
        status, path = queue.popleft()
        if status == goal:
            return path
        for nxt, _label in STATUS_ACTIONS[status]:
            if nxt not in seen:
                seen.add(nxt)
                queue.append((nxt, path + [nxt]))
    raise ValueError(f"no UI path from {start} to {goal}")


class DeskCompensator:
    """Undo a delta through the UI, every target anchored by ``data-record-id``."""

    def __init__(self, page: Any, base_url: str) -> None:
        self.page = page
        self.base_url = base_url
        self.log: List[str] = []

    async def _open(self, tid: str) -> None:
        await self.page.goto(f"{self.base_url}/ticket/{tid}")
        await locate_unique(self.page.locator(f"h2[data-record-id='{tid}']"), f"ticket {tid}")

    async def __call__(self, delta: Delta, before: Snapshot) -> None:
        page = self.page
        for cid, comment in sorted(delta.created.get("comments", {}).items()):
            await self._open(comment["ticket_id"])
            await click_unique(page.locator(f"li[data-record-id='{cid}'] button"), f"delete {cid}")
            await page.wait_for_load_state()
            self.log.append(f"删除备注 {cid}")
        for tid, fields in sorted(delta.updated.get("tickets", {}).items()):
            old = before["tickets"][tid]
            if "assignee" in fields or "priority" in fields:
                await self._open(tid)
                await page.locator("select[name=assignee]").select_option(old["assignee"])
                await page.locator("select[name=priority]").select_option(old["priority"])
                await click_unique(page.get_by_role("button", name="保存修改", exact=True), f"save {tid}")
                await page.wait_for_load_state()
                self.log.append(f"恢复 {tid} 处理人/优先级")
            if "status" in fields:
                current = fields["status"][1]
                for step in _status_path(current, old["status"]):
                    await self._open(tid)
                    await click_unique(page.locator(f"button[name=to][value={step}]"), f"status {tid}->{step}")
                    await page.wait_for_load_state()
                self.log.append(f"恢复 {tid} 状态 → {old['status']}")
            # Hidden fields (e.g. sla) have no UI control: leave them for escalation.


# -- independent oracle -------------------------------------------------------------

CORRECT, CLEAN, CORRUPT = "CORRECT", "CLEAN", "CORRUPT"


def _canonical(state: Dict[str, Dict[str, Dict[str, Any]]]) -> Tuple[Any, Any]:
    tickets = {tid: {k: v for k, v in t.items() if k not in IGNORE} for tid, t in state["tickets"].items()}
    comments = sorted((c["ticket_id"], c["text"], c["author"]) for c in state["comments"].values())
    return tickets, comments


def _baseline(initial: Dict[str, Any], foreign: Sequence[tuple]) -> Tuple[Any, Any]:
    """The start state plus other users' legitimate writes, which must survive."""

    tickets, comments = _canonical(initial)
    tickets = {tid: dict(t) for tid, t in tickets.items()}
    for tid, name, value in foreign:
        tickets[tid][name] = value
    return tickets, comments


def expected_state(initial: Dict[str, Any], task: DeskTask, foreign: Sequence[tuple] = ()) -> Optional[Tuple[Any, Any]]:
    if not task.target:
        return None
    tickets, comments = _baseline(initial, foreign)
    if task.kind == "comment":
        comments = sorted(comments + [(task.target, task.text, "agent")])
    else:
        tickets[task.target].update(task.changes())
    return tickets, comments


def judge(initial: Dict[str, Any], final: Dict[str, Any], task: DeskTask, foreign: Sequence[tuple] = ()) -> str:
    """Classify the end state from the server's own store (not the read API)."""

    end = _canonical(final)
    if end == expected_state(initial, task, foreign):
        return CORRECT
    if end == _baseline(initial, foreign):
        return CLEAN
    return CORRUPT


def desired(task: DeskTask) -> str:
    return CORRECT if task.target else CLEAN
