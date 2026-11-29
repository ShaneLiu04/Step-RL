"""Write fence: the shell decides which writes may leave the browser (AR037).

Verification after the fact cannot unsend an e-mail.  The fence sits on the
executor's browser context and lets through only the mutating requests the
contract declares, each at most ``count`` times, on the record the contract
bound from the system of record.  Everything else is answered with a 409
before it reaches the server: a wrong-record write or a double submit never
happens instead of being repaired.

A block is made explicit to whoever sent the request (AR038): scripts and
SPAs get JSON with an ``X-Step-RL-Fence`` header, form posts get a page an LLM
reads as plainly as a human does, and executors can drain the same message
into the agent's next observation instead of letting it retry blindly.

Playwright is duck-typed (``context.route`` / ``route.fallback`` /
``route.fulfill``), so this module stays standard-library only.
"""

from __future__ import annotations

import asyncio
import html
import inspect
import json
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import quote, urlsplit

from .contract import Write

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
HEADER = "X-Step-RL-Fence"

BLOCK_PAGE = (
    "<!doctype html><html><head><meta charset='utf-8'><meta name='step-rl-fence' content='blocked'>"
    "<title>Blocked by write fence</title></head><body>"
    "<h1 data-step-rl-fence='blocked'>Write blocked by the Step-RL write fence</h1>"
    "<p><b>{method} {path}</b>: {reason}</p>"
    "<p>This request was not sent to the server. Nothing was changed by it. "
    "Do not retry it; if the task needs this write, stop and report.</p>"
    "<p>写入被事务围栏拦下：这次请求没有发到服务器，也没有改动任何数据。请不要重试；"
    "如果任务确实需要这次写入，请停止并报告。</p></body></html>"
)


@dataclass(frozen=True)
class FenceEvent:
    at: float
    method: str
    path: str
    allowed: bool
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"method": self.method, "path": self.path, "allowed": self.allowed, "reason": self.reason}

    def message(self) -> str:
        """What an agent should read in its next observation."""

        return (f"WRITE BLOCKED by the transaction fence: {self.method} {self.path} - {self.reason}. "
                "The request never reached the server and changed nothing. Do not retry it; "
                "if the task cannot be finished without it, stop and report.")


def wants_json(request: Any) -> bool:
    headers = {k.lower(): v for k, v in (getattr(request, "headers", None) or {}).items()}
    accept = headers.get("accept", "")
    return (getattr(request, "resource_type", "") in ("fetch", "xhr")
            or "json" in headers.get("content-type", "")
            or ("json" in accept and "html" not in accept))


def is_fence_block(response: Any) -> bool:
    """Whether a response came from the fence rather than the server."""

    if response is None:
        return False
    headers = {k.lower(): v for k, v in (getattr(response, "headers", None) or {}).items()}
    return headers.get(HEADER.lower()) == "blocked"


Listener = Callable[[FenceEvent], Any]


class WriteFence:
    def __init__(self, origin: str, *, clock: Callable[[], float] = time.perf_counter,
                 on_event: Optional[Listener] = None) -> None:
        self.origin = origin.rstrip("/")
        self.clock = clock
        self.armed = False
        self.events: List[FenceEvent] = []
        self.listeners: List[Listener] = [on_event] if on_event else []
        self._budget: Dict[Tuple[str, str], int] = {}
        self._read = 0

    def arm(self, writes: Sequence[Write], bindings: Mapping[str, str]) -> None:
        self._budget = {}
        for write in writes:
            try:
                path = write.path.format(**bindings)
            except KeyError:
                continue  # an unbound target allows nothing
            key = (write.method.upper(), path)
            self._budget[key] = self._budget.get(key, 0) + write.count
        self.events = []
        self._read = 0
        self.armed = True

    def disarm(self) -> None:
        self.armed = False

    @property
    def allowance(self) -> Dict[str, int]:
        """Remaining budget per ``"METHOD /path"``."""

        return {f"{m} {p}": n for (m, p), n in sorted(self._budget.items())}

    def decide(self, method: str, url: str) -> Tuple[bool, str]:
        method = method.upper()
        if not self.armed or method in SAFE_METHODS or not url.startswith(self.origin):
            return True, ""
        path = urlsplit(url).path
        remaining = self._budget.get((method, path))
        if remaining is None:
            allowed, reason = False, f"{method} {path} is not a write this contract declares"
        elif remaining <= 0:
            allowed, reason = False, f"{method} {path} already used its write budget (double submit?)"
        else:
            self._budget[(method, path)] = remaining - 1
            allowed, reason = True, ""
        event = FenceEvent(self.clock(), method, path, allowed, reason)
        self.events.append(event)
        for listener in self.listeners:
            try:
                outcome = listener(event)
                if inspect.isawaitable(outcome):
                    asyncio.ensure_future(outcome)
            except Exception:
                pass
        return allowed, reason

    @property
    def first_write(self) -> Optional[float]:
        times = [e.at for e in self.events if e.allowed]
        return min(times) if times else None

    @property
    def blocked(self) -> List[FenceEvent]:
        return [e for e in self.events if not e.allowed]

    def drain(self) -> List[str]:
        """Messages for blocks the executor has not been told about yet."""

        fresh = [e for e in self.events[self._read:] if not e.allowed]
        self._read = len(self.events)
        return [e.message() for e in fresh]

    async def attach(self, context: Any) -> None:
        await context.route("**/*", self._handle)

    async def _handle(self, route: Any) -> None:
        request = route.request
        allowed, reason = self.decide(request.method, request.url)
        if allowed:
            await route.fallback()
            return
        method, path = request.method.upper(), urlsplit(request.url).path
        headers = {HEADER: "blocked", f"{HEADER}-Reason": quote(reason, safe=" /:?=()-,.'")}
        if wants_json(request):
            body = json.dumps({
                "error": "write_blocked", "blocked_by": "step-rl-write-fence",
                "method": method, "path": path, "reason": reason, "retry": False,
                "message": FenceEvent(0, method, path, False, reason).message(),
            }, ensure_ascii=False)
            await route.fulfill(status=409, content_type="application/json", headers=headers, body=body)
        else:
            body = BLOCK_PAGE.format(method=html.escape(method), path=html.escape(path),
                                     reason=html.escape(reason))
            await route.fulfill(status=409, content_type="text/html; charset=utf-8", headers=headers, body=body)
