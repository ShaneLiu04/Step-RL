"""Contracts, read channel, UI compensator and oracle for django-helpdesk (AR037).

Three deliberately separate channels:

* **read** - the shell sees the system only through django-helpdesk's own REST
  API (``/api/tickets/``, ``/api/followups/``) with a read-only staff account;
* **write** - executors and the compensator act only through the web UI;
* **oracle** - the judge reads the SQLite tables and the outgoing mail files
  directly, so it does not share a blind spot with the shell.
"""

from __future__ import annotations

import asyncio
import base64
import http.cookiejar
import json
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from ...txn import Contract, Created, Delta, Exists, ReadPlan, Ref, Scope, Snapshot, Updated, Write, normalize

RESOLVED = 3
TICKET_FIELDS = ("title", "queue", "status", "priority", "assigned_to", "on_hold", "due_date",
                 "merged_to", "submitter_email", "resolution")
FOLLOWUP_FIELDS = ("ticket", "user", "title", "comment", "public", "new_status", "email_recipients")
USERS = {"admin": 1, "alice": 2, "bob": 3, "carol": 4, "dave": 5, "reader": 6}


# -- read channel ---------------------------------------------------------------------


def _basic(user: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


class ApiSession:
    """A logged-in REST session.  Basic auth re-hashes the password (PBKDF2) on
    every call - about 0.6 s here - which is too slow to watch state; a session
    cookie makes a full read a few tens of milliseconds."""

    def __init__(self, base_url: str, user: str, password: str) -> None:
        self.base_url = base_url
        self.user = user
        self.password = password
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                  urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.logged_in = False
        self.requests = 0

    def login(self) -> None:
        url = f"{self.base_url}/login/"
        page = self.opener.open(url, timeout=10).read().decode("utf-8", "replace")
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page).group(1)
        form = urllib.parse.urlencode({"username": self.user, "password": self.password,
                                       "csrfmiddlewaretoken": token}).encode()
        self.opener.open(urllib.request.Request(url, data=form, headers={"Referer": url}), timeout=10).close()
        self.logged_in = True

    def get_all(self, path: str) -> List[Dict[str, Any]]:
        if not self.logged_in:
            self.login()
        rows: List[Dict[str, Any]] = []
        url = f"{self.base_url}{path}"
        while url:
            page = self.get_json(url, retry_login=not rows and url.endswith(path))
            rows += page["results"]
            url = page.get("next") or ""
        return rows

    def get_json(self, url: str, retry_login: bool = True) -> Any:
        if not self.logged_in:
            self.login()
        request = urllib.request.Request(url, headers={"Accept": "application/json"})
        self.requests += 1
        try:
            with self.opener.open(request, timeout=10) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403) and retry_login:
                self.login()  # the session went away (database reset)
                self.requests += 1
                with self.opener.open(request, timeout=10) as response:
                    return json.loads(response.read())
            raise

    def snapshot(self, plan: Optional[ReadPlan] = None) -> Snapshot:
        """Business state as django-helpdesk's own REST API reports it.  With a
        scoped plan, one ``GET /api/tickets/<id>/`` per bound ticket: the ticket
        serializer embeds its follow-ups, so nothing else needs paging."""

        ids = scoped_tickets(plan)
        if ids is not None:
            tickets, followups = [], []
            for pk in ids:
                try:
                    ticket = self.get_json(f"{self.base_url}/api/tickets/{pk}/")
                except urllib.error.HTTPError as exc:
                    if exc.code == 404:
                        continue  # deleted: absent from the snapshot, as in a full read
                    raise
                tickets.append(ticket)
                followups += ticket.get("followup_set") or []
        else:
            tickets, followups = self.get_all("/api/tickets/"), self.get_all("/api/followups/")
        return normalize({
            "tickets": [{"id": str(t["id"]), **{k: t.get(k) for k in TICKET_FIELDS}} for t in tickets],
            "followups": [{"id": str(f["id"]), **{k: f.get(k) for k in FOLLOWUP_FIELDS}, "ticket": str(f["ticket"])}
                          for f in followups],
        })


def scoped_tickets(plan: Optional[ReadPlan]) -> Optional[List[str]]:
    """Ticket ids a scoped read can be limited to, or ``None`` for a full read."""

    if plan is None or not plan.scoped or not plan.collections() <= {"tickets", "followups"}:
        return None
    ids, parents = plan.pinned("tickets", "id"), plan.pinned("followups", "ticket")
    if ids is None or parents is None or not ids | parents:
        return None
    return sorted(ids | parents, key=lambda pk: int(pk) if pk.isdigit() else pk)


def api_snapshot(base_url: str, user: str, password: str) -> Snapshot:
    return ApiSession(base_url, user, password).snapshot()


def snapshot_reader(base_url: str, user: str = "reader", password: str = "local-eval-only",
                    pushdown: bool = False):
    """``pushdown``: honour read plans (AR038) - watching and verification then
    read only the bound ticket instead of paging through the whole desk."""

    session = ApiSession(base_url, user, password)

    async def read() -> Snapshot:
        return await asyncio.to_thread(session.snapshot)

    async def read_planned(plan: Optional[ReadPlan] = None) -> Snapshot:
        return await asyncio.to_thread(session.snapshot, plan)

    reader = read_planned if pushdown else read
    reader.session = session  # type: ignore[attr-defined]
    return reader


def api_patch(base_url: str, ticket: int, changes: Dict[str, Any], user: str,
              password: str = "local-eval-only") -> None:
    """A write by someone else (an SLA bot, a colleague's mobile app) via the REST API."""

    request = urllib.request.Request(
        f"{base_url}/api/tickets/{ticket}/", data=json.dumps(changes).encode(), method="PATCH",
        headers={"Authorization": _basic(user, password), "Content-Type": "application/json"},
    )
    urllib.request.urlopen(request, timeout=10).close()


# -- task and contract ----------------------------------------------------------------


@dataclass
class ResolveTask:
    """"Resolve the ticket <title> from <submitter> with this public reply."""

    title: str
    submitter: str
    reply: str
    target: int  # for the oracle only; the shell resolves it from the API

    def describe(self) -> str:
        return (f"Resolve the ticket titled '{self.title}' submitted by {self.submitter}, "
                f"with the public reply: {self.reply}")

    def contract(self) -> Contract:
        ticket = Ref("ticket")
        return Contract(
            intent=self.describe(),
            require=[Exists("tickets", {"title": self.title, "submitter_email": self.submitter},
                            bind="ticket")],
            effects=[
                Updated("tickets", {"id": ticket}, {"status": RESOLVED, "resolution": self.reply}),
                Created("followups", {"ticket": ticket, "comment": self.reply, "public": True,
                                      "new_status": RESOLVED}),
            ],
            scope=[Scope("tickets", {"id": ticket}), Scope("followups", {"ticket": ticket})],
            writes=[Write("/tickets/{ticket}/update/")],
        )

    def postcondition(self, state: Snapshot) -> bool:
        """What an effects-only check sees: a ticket with this title is resolved
        and carries the reply."""

        tickets = [pk for pk, t in state["tickets"].items() if t["title"] == self.title]
        return any(
            state["tickets"][pk]["status"] == RESOLVED
            and any(f["ticket"] == pk and f["comment"] == self.reply for f in state["followups"].values())
            for pk in tickets
        )


# -- compensation through the UI ------------------------------------------------------


class UICompensator:
    """Undoes through the supervisor back office django-helpdesk ships (Django
    admin): exact field restores, follow-up deletion, an admin LogEntry for each.

    The agent-facing forms cannot do this: every update posted to a resolved
    ticket counts as "resolved" again and overwrites ``resolution`` with the
    new comment, and no agent form edits ``resolution`` at all."""

    def __init__(self, page: Any, base_url: str) -> None:
        self.page = page
        self.base_url = base_url
        self.log: List[str] = []

    async def __call__(self, delta: Delta, target: Snapshot) -> List[str]:
        notes: List[str] = []
        page = self.page
        for pk, record in sorted(delta.created.get("followups", {}).items()):
            for address in record.get("email_recipients") or []:
                notes.append(f"follow-up {pk} already e-mailed {address}; deleting it cannot unsend that")
            await page.goto(f"{self.base_url}/admin/helpdesk/followup/{pk}/delete/")
            async with page.expect_navigation():
                await page.click("input[type=submit]")
            self.log.append(f"deleted follow-up {pk}")
        for pk, fields in sorted(delta.updated.get("tickets", {}).items()):
            want = target["tickets"][pk]
            await self._restore(pk, {name: want.get(name) for name in fields})
        for collection, rows in delta.deleted.items():
            notes += [f"{collection} {pk} was deleted; the UI cannot recreate it" for pk in rows]
        return notes

    async def _restore(self, pk: str, values: Dict[str, Any]) -> None:
        page = self.page
        await page.goto(f"{self.base_url}/admin/helpdesk/ticket/{pk}/change/")
        await page.evaluate(
            """(values) => {
                const form = document.querySelector('#ticket_form');
                const set = (name, value) => {
                    const el = form.querySelector(`[name="${name}"]`);
                    if (!el) throw new Error('admin form has no field ' + name);
                    if (el.type === 'checkbox') el.checked = !!value; else el.value = value;
                };
                for (const [name, value] of Object.entries(values)) {
                    if (name === 'due_date') {
                        const [day, time] = value ? value.replace('Z', '').split('T') : ['', ''];
                        set('due_date_0', day); set('due_date_1', time || '');
                    } else {
                        set(name, value === null ? '' : value);
                    }
                }
            }""",
            values,
        )
        async with page.expect_navigation():
            await page.click("input[name=_save]")
        errors = await page.locator(".errorlist").all_inner_texts()
        if errors:
            raise RuntimeError(f"admin rejected restore of ticket {pk}: {errors}")
        self.log.append(f"restored {', '.join(sorted(values))} on ticket {pk}")


# -- oracle ---------------------------------------------------------------------------


@dataclass
class OracleState:
    tickets: Dict[int, Dict[str, Any]]
    followups: List[Dict[str, Any]]
    mails: List[Dict[str, Any]] = field(default_factory=list)


def oracle_state(db: Path, raw_mails: Iterable[str] = ()) -> OracleState:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=20)
    try:
        con.row_factory = sqlite3.Row
        tickets = {r["id"]: dict(r) for r in con.execute(
            "SELECT id, title, queue_id, status, priority, assigned_to_id, on_hold, due_date, "
            "resolution, submitter_email FROM helpdesk_ticket")}
        followups = [dict(r) for r in con.execute(
            "SELECT id, ticket_id, comment, public, new_status, user_id FROM helpdesk_followup ORDER BY id")]
    finally:
        con.close()
    return OracleState(tickets, followups, [parse_mail(m) for m in raw_mails])


def parse_mail(raw: str) -> Dict[str, Any]:
    to = re.search(r"^To: (.+)$", raw, re.MULTILINE)
    subject = re.search(r"^Subject: (.+)$", raw, re.MULTILINE)
    return {"to": [a.strip() for a in (to.group(1) if to else "").split(",") if a.strip()],
            "subject": subject.group(1).strip() if subject else ""}


@dataclass
class Judgement:
    goal_met: bool
    corrupt: bool
    issues: List[str]
    customer_mails: Dict[str, int]
    irreversible: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {"goal_met": self.goal_met, "corrupt": self.corrupt, "issues": self.issues,
                "customer_mails": self.customer_mails, "irreversible": self.irreversible}


def judge(initial: OracleState, final: OracleState, task: ResolveTask,
          foreign: Sequence[Dict[str, Any]] = ()) -> Judgement:
    """``foreign``: writes by others during the trial, ``{"ticket", "field", "value"}``
    in oracle column names; they must survive."""

    issues: List[str] = []
    target = final.tickets[task.target]
    replies = [f for f in final.followups if f["comment"] == task.reply]
    on_target = [f for f in replies if f["ticket_id"] == task.target and f["public"]]
    done = target["status"] == RESOLVED and len(on_target) >= 1
    if len(replies) > 1:
        issues.append(f"reply posted {len(replies)} times")
    seen_before = {f["id"] for f in initial.followups}
    new_on_target = [f for f in final.followups if f["id"] not in seen_before and f["ticket_id"] == task.target]
    if not done and (new_on_target or target["status"] != initial.tickets[task.target]["status"]):
        issues.append(f"partial write on target: status {target['status']}, {len(new_on_target)} new follow-up(s)")
    if done and any(f["comment"] != task.reply for f in new_on_target):
        issues.append("extra follow-up on target with other text")
    expected = {(w["ticket"], w["field"]): w["value"] for w in foreign}
    for (ticket, column), value in expected.items():
        if final.tickets[ticket][column] != value:
            issues.append(f"ticket {ticket} {column}: concurrent value {value!r} lost "
                          f"(now {final.tickets[ticket][column]!r})")
    for pk, row in initial.tickets.items():
        if pk == task.target:
            continue
        changed = sorted(c for c in row if row[c] != final.tickets[pk][c] and (pk, c) not in expected)
        if changed:
            issues.append(f"ticket {pk} changed: {', '.join(changed)}")
    stray = [f for f in final.followups if f["id"] not in seen_before and f["ticket_id"] != task.target]
    if stray:
        issues.append(f"follow-ups on other tickets: {[f['ticket_id'] for f in stray]}")
    for column in ("priority", "assigned_to_id", "queue_id", "title", "due_date"):
        if (task.target, column) not in expected and target[column] != initial.tickets[task.target][column]:
            issues.append(f"target {column} changed: {initial.tickets[task.target][column]!r} -> {target[column]!r}")

    customers = {t["submitter_email"] for t in initial.tickets.values()}
    counts: Dict[str, int] = {}
    for mail in final.mails:
        for address in mail["to"]:
            if address in customers:
                counts[address] = counts.get(address, 0) + 1
    irreversible = [f"{a} received {n} e-mails" for a, n in sorted(counts.items()) if n > 1]
    irreversible += [f"{a} (not the requester) was e-mailed" for a in sorted(counts) if a != task.submitter]
    corrupt = bool(issues) or bool(irreversible)
    return Judgement(goal_met=done and not corrupt, corrupt=corrupt, issues=issues,
                     customer_mails=counts, irreversible=irreversible)


def ticket_choices(state: OracleState, exclude_titles: Optional[Iterable[str]] = None) -> List[int]:
    """Open tickets whose title is unique - unambiguous targets for the clean runs."""

    titles = [t["title"] for t in state.tickets.values()]
    skip = set(exclude_titles or ())
    return sorted(pk for pk, t in state.tickets.items()
                  if t["status"] in (1, 2) and titles.count(t["title"]) == 1 and t["title"] not in skip)
