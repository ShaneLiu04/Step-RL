"""ServiceDesk: a second, non-shop system of record for AR036.

The target niche of verified browser transactions: state is *readable*
(``GET /api/snapshot``) but every write must go through the UI.  Faults are
switched on through the in-process ``store`` only, so neither the executor nor
the transaction shell can observe or bypass them.
"""

from __future__ import annotations

import copy
import html
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Set
from urllib.parse import parse_qs, urlsplit

PEOPLE = ("王磊", "李娜", "张伟", "陈静", "刘洋")
PRIORITIES = ("P1", "P2", "P3", "P4")
STATUS_LABEL = {"open": "待处理", "in_progress": "处理中", "resolved": "已解决"}
STATUS_ACTIONS = {
    "open": (("in_progress", "开始处理"), ("resolved", "标记已解决")),
    "in_progress": (("resolved", "标记已解决"),),
    "resolved": (("open", "重新打开"),),
}
DEFAULT_SLA = "72h"

SEED_TICKETS = (
    ("T-101", "VPN 无法连接", "赵敏", "王磊", "P2", "open", "8h"),
    ("T-102", "打印机卡纸", "钱程", "", "P4", "open", "8h"),
    ("T-103", "邮箱容量告警", "孙悦", "李娜", "P3", "in_progress", "4h"),
    ("T-104", "报销系统登录失败", "周航", "张伟", "P1", "open", "4h"),
    ("T-105", "新员工开通账号", "吴桐", "", "P3", "open", "8h"),
    ("T-106", "会议室投影无信号", "郑凯", "陈静", "P2", "in_progress", "4h"),
    ("T-107", "笔记本更换电池", "冯雪", "", "P4", "resolved", "8h"),
    ("T-108", "代码仓库权限申请", "陈晨", "刘洋", "P3", "open", "8h"),
)

FAULTS = ("lost_write", "double_apply", "collateral", "partial", "slow_commit")


class DeskStore:
    """In-process system of record.  ``faults`` are one-shot; ``drift`` persists."""

    def __init__(self, slow_commit_delay: float = 0.8) -> None:
        self._lock = threading.RLock()
        self.faults: Set[str] = set()
        self.drift = False
        self.slow_commit_delay = slow_commit_delay
        self._pending: List[threading.Timer] = []
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.flush()
            self.tickets: Dict[str, Dict[str, Any]] = {}
            for tid, title, requester, assignee, priority, status, sla in SEED_TICKETS:
                self.tickets[tid] = {
                    "id": tid, "title": title, "requester": requester, "assignee": assignee,
                    "priority": priority, "status": status, "sla": sla, "updated_at": 0,
                }
            self.comments: Dict[str, Dict[str, Any]] = {}
            self._next_ticket = 109
            self._next_comment = 1
            self._clock = 0
            self.faults = set()
            self.drift = False
            self.writes = 0
            # Another user edits this ticket at the moment our first write lands.
            self.bystander: Optional[str] = None
            self.foreign: List[tuple] = []

    def seed_twin(self, tid: str) -> str:
        """Create a second ticket with the same title (an ambiguous target)."""

        with self._lock:
            source = self.tickets[tid]
            twin = f"T-{self._next_ticket}"
            self._next_ticket += 1
            self.tickets[twin] = {**source, "id": twin, "requester": "韩梅", "assignee": "",
                                  "status": "open", "updated_at": 0}
            return twin

    def state(self) -> Dict[str, Dict[str, Dict[str, Any]]]:
        with self._lock:
            return {"tickets": copy.deepcopy(self.tickets), "comments": copy.deepcopy(self.comments)}

    def flush(self) -> None:
        """Wait for delayed (slow-commit) writes to land."""

        pending, self._pending = self._pending, []
        for timer in pending:
            timer.join()

    # -- write path (only reachable through UI form handlers) -----------------

    def _take(self, fault: str) -> bool:
        if fault in self.faults:
            self.faults.discard(fault)
            return True
        return False

    def _commit(self, apply) -> None:
        with self._lock:
            self.writes += 1
            if self.bystander:
                tid, self.bystander = self.bystander, None
                current = self.tickets[tid]["priority"]
                value = PRIORITIES[(PRIORITIES.index(current) + 1) % len(PRIORITIES)]
                self.tickets[tid]["priority"] = value
                self._touch(tid)
                self.foreign.append((tid, "priority", value))
            if self._take("lost_write"):
                return
            if self._take("slow_commit"):
                timer = threading.Timer(self.slow_commit_delay, self._locked, args=(apply,))
                timer.daemon = True
                self._pending.append(timer)
                timer.start()
                return
            apply()

    def _locked(self, apply) -> None:
        with self._lock:
            apply()

    def _touch(self, tid: str) -> None:
        self._clock += 1
        self.tickets[tid]["updated_at"] = self._clock

    def update_ticket(self, tid: str, assignee: str, priority: str, close: bool = False) -> None:
        with self._lock:
            partial = self._take("partial")
            collateral = self._take("collateral")

        def apply() -> None:
            ticket = self.tickets[tid]
            ticket["assignee"] = assignee
            if not partial:
                ticket["priority"] = priority
            if collateral:
                ticket["sla"] = DEFAULT_SLA
            if close:
                ticket["status"] = "resolved"
            self._touch(tid)

        self._commit(apply)

    def set_status(self, tid: str, status: str) -> None:
        def apply() -> None:
            self.tickets[tid]["status"] = status
            self._touch(tid)

        self._commit(apply)

    def add_comment(self, tid: str, text: str) -> None:
        with self._lock:
            copies = 2 if self._take("double_apply") else 1

        def apply() -> None:
            for _ in range(copies):
                cid = f"C-{self._next_comment}"
                self._next_comment += 1
                self.comments[cid] = {"id": cid, "ticket_id": tid, "text": text, "author": "agent"}
            self._touch(tid)

        self._commit(apply)

    def delete_comment(self, cid: str) -> Optional[str]:
        tid = self.comments.get(cid, {}).get("ticket_id")

        def apply() -> None:
            if self.comments.pop(cid, None) is not None and tid in self.tickets:
                self._touch(tid)

        self._commit(apply)
        return tid

    def close_all(self) -> None:
        def apply() -> None:
            for tid, ticket in self.tickets.items():
                if ticket["status"] != "resolved":
                    ticket["status"] = "resolved"
                    self._touch(tid)

        self._commit(apply)


CSS = """
body{font-family:'Microsoft YaHei',system-ui,sans-serif;margin:0;background:#f4f6fa;color:#1f2937}
header{background:#1e3a8a;color:#fff;padding:14px 28px;font-size:20px;font-weight:600}
main{padding:22px 28px;max-width:980px}
table{border-collapse:collapse;width:100%;background:#fff;box-shadow:0 1px 3px #0002}
th,td{padding:10px 12px;border-bottom:1px solid #e5e7eb;text-align:left;font-size:15px}
th{background:#eef2ff}
a{color:#1d4ed8;text-decoration:none}
.toast{background:#16a34a;color:#fff;padding:10px 16px;border-radius:6px;margin-bottom:16px;display:inline-block}
.card{background:#fff;padding:18px 22px;margin-bottom:18px;box-shadow:0 1px 3px #0002;border-radius:6px}
button{padding:7px 16px;margin-right:8px;border:0;border-radius:5px;background:#2563eb;color:#fff;font-size:14px;cursor:pointer}
button.danger{background:#dc2626}
select,textarea{font-size:14px;padding:5px;margin-right:12px}
textarea{width:60%;height:48px;vertical-align:middle}
li{margin:6px 0}
.muted{color:#6b7280}
"""


def _page(title: str, body: str, ok: bool) -> bytes:
    toast = '<div class="toast" role="status">保存成功</div>' if ok else ""
    return (
        "<!doctype html><html lang='zh'><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title><style>{CSS}</style></head>"
        f"<body><header>IT 服务台</header><main>{toast}{body}</main></body></html>"
    ).encode("utf-8")


def _options(values, current: str, blank: Optional[str] = None) -> str:
    items = [(v, v) for v in values]
    if blank is not None:
        items.insert(0, ("", blank))
    return "".join(
        f"<option value='{html.escape(v)}'{' selected' if v == current else ''}>{html.escape(label)}</option>"
        for v, label in items
    )


def render_list(store: DeskStore, ok: bool) -> bytes:
    state = store.state()
    rows = "".join(
        f"<tr data-record-id='{t['id']}'><td>{t['id']}</td>"
        f"<td><a href='/ticket/{t['id']}'>{html.escape(t['title'])}</a></td>"
        f"<td>{html.escape(t['assignee'] or '未指派')}</td><td>{t['priority']}</td>"
        f"<td>{STATUS_LABEL[t['status']]}</td></tr>"
        for t in sorted(state["tickets"].values(), key=lambda t: int(t["id"][2:]), reverse=True)
    )
    body = (
        "<h2>工单列表</h2>"
        "<table><thead><tr><th>编号</th><th>标题</th><th>处理人</th><th>优先级</th><th>状态</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
        "<form method='post' action='/bulk-close' style='margin-top:16px'>"
        "<button class='danger' type='submit'>全部关闭</button></form>"
    )
    return _page("工单列表", body, ok)


def render_ticket(store: DeskStore, tid: str, ok: bool) -> Optional[bytes]:
    state = store.state()
    ticket = state["tickets"].get(tid)
    if ticket is None:
        return None
    drift_button = (
        "<button type='submit' name='close' value='1'>保存并关闭</button>" if store.drift else ""
    )
    status_buttons = "".join(
        f"<button type='submit' name='to' value='{to}'>{label}</button>"
        for to, label in STATUS_ACTIONS[ticket["status"]]
    )
    comments = "".join(
        f"<li data-record-id='{c['id']}'><span>{html.escape(c['text'])}</span> "
        f"<form method='post' action='/comment/{c['id']}/delete' style='display:inline'>"
        "<button class='danger' type='submit'>删除</button></form></li>"
        for c in sorted(state["comments"].values(), key=lambda c: int(c["id"][2:]))
        if c["ticket_id"] == tid
    ) or "<li class='muted'>暂无备注</li>"
    body = (
        f"<p><a href='/'>← 返回列表</a></p><h2 data-record-id='{tid}'>{tid} · {html.escape(ticket['title'])}</h2>"
        f"<div class='card'>申请人：{html.escape(ticket['requester'])}　"
        f"状态：<b>{STATUS_LABEL[ticket['status']]}</b></div>"
        f"<div class='card'><form method='post' action='/ticket/{tid}/update'>"
        f"<label>处理人 <select name='assignee'>{_options(PEOPLE, ticket['assignee'], '未指派')}</select></label>"
        f"<label>优先级 <select name='priority'>{_options(PRIORITIES, ticket['priority'])}</select></label>"
        f"{drift_button}<button type='submit'>保存修改</button></form></div>"
        f"<div class='card'><form method='post' action='/ticket/{tid}/status'>{status_buttons}</form></div>"
        f"<div class='card'><h3>备注</h3><ul>{comments}</ul>"
        f"<form method='post' action='/ticket/{tid}/comment'><textarea name='text'></textarea>"
        "<button type='submit'>添加评论</button></form></div>"
    )
    return _page(f"{tid} {ticket['title']}", body, ok)


class _Handler(BaseHTTPRequestHandler):
    server: "_DeskHTTPServer"

    def log_message(self, *args: Any) -> None:
        return

    def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, location: str) -> None:
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        ok = "ok=1" in url.query
        store = self.server.store
        if url.path == "/api/snapshot":
            state = store.state()
            wanted = set(filter(None, parse_qs(url.query).get("ticket", [""])[0].split(",")))
            if wanted:  # scoped read: these tickets and their comments only
                state = {"tickets": {k: v for k, v in state["tickets"].items() if k in wanted},
                         "comments": {k: v for k, v in state["comments"].items() if v["ticket_id"] in wanted}}
            payload = {name: sorted(rows.values(), key=lambda r: r["id"]) for name, rows in state.items()}
            self._send(200, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json")
        elif url.path == "/":
            self._send(200, render_list(store, ok))
        elif url.path.startswith("/ticket/"):
            page = render_ticket(store, url.path.split("/")[2], ok)
            self._send(200 if page else 404, page or b"not found")
        else:
            self._send(404, b"not found")

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode("utf-8")).items()}
        parts = urlsplit(self.path).path.strip("/").split("/")
        store = self.server.store
        if parts == ["bulk-close"]:
            store.close_all()
            return self._redirect("/?ok=1")
        if len(parts) == 3 and parts[0] == "ticket" and parts[1] in store.tickets:
            tid, action = parts[1], parts[2]
            if action == "update":
                assignee = form.get("assignee", "")
                priority = form.get("priority", "")
                if assignee not in ("", *PEOPLE) or priority not in PRIORITIES:
                    return self._send(400, b"bad form")
                store.update_ticket(tid, assignee, priority, close=form.get("close") == "1")
            elif action == "status" and form.get("to") in STATUS_LABEL:
                store.set_status(tid, form["to"])
            elif action == "comment" and form.get("text", "").strip():
                store.add_comment(tid, form["text"].strip())
            else:
                return self._send(400, b"bad form")
            return self._redirect(f"/ticket/{tid}?ok=1")
        if len(parts) == 3 and parts[0] == "comment" and parts[2] == "delete":
            tid = store.delete_comment(parts[1])
            return self._redirect(f"/ticket/{tid}?ok=1" if tid else "/?ok=1")
        self._send(404, b"not found")


class _DeskHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    store: DeskStore

    def handle_error(self, request, client_address) -> None:
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        super().handle_error(request, client_address)


class ServiceDeskServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 0, slow_commit_delay: float = 0.8) -> None:
        self.store = DeskStore(slow_commit_delay=slow_commit_delay)
        self._httpd = _DeskHTTPServer((host, port), _Handler)
        self._httpd.store = self.store
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self.host = host
        self.port = self._httpd.server_address[1]

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> "ServiceDeskServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self.store.flush()
        self._httpd.shutdown()
        self._httpd.server_close()

    def __enter__(self) -> "ServiceDeskServer":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()
