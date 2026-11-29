"""Write fence: the shell decides which writes may leave the browser (AR037).

Verification after the fact cannot unsend an e-mail.  The fence sits on the
executor's browser context and lets through only the mutating requests the
contract declares, each at most ``count`` times, on the record the contract
bound from the system of record.  Everything else is answered with a 409
before it reaches the server: a wrong-record write or a double submit never
happens instead of being repaired.

Playwright is duck-typed (``context.route`` / ``route.fallback`` /
``route.fulfill``), so this module stays standard-library only.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from .contract import Write

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

BLOCK_PAGE = (
    "<!doctype html><title>Blocked by write fence</title>"
    "<h1>Write blocked by the Step-RL write fence</h1><p>{reason}</p>"
    "<p>This request was not sent to the server. Nothing was changed by it.</p>"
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


class WriteFence:
    def __init__(self, origin: str, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.origin = origin.rstrip("/")
        self.clock = clock
        self.armed = False
        self.events: List[FenceEvent] = []
        self._budget: Dict[Tuple[str, str], int] = {}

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
        self.armed = True

    def disarm(self) -> None:
        self.armed = False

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
        self.events.append(FenceEvent(self.clock(), method, path, allowed, reason))
        return allowed, reason

    @property
    def first_write(self) -> Optional[float]:
        times = [e.at for e in self.events if e.allowed]
        return min(times) if times else None

    @property
    def blocked(self) -> List[FenceEvent]:
        return [e for e in self.events if not e.allowed]

    async def attach(self, context: Any) -> None:
        await context.route("**/*", self._handle)

    async def _handle(self, route: Any) -> None:
        request = route.request
        allowed, reason = self.decide(request.method, request.url)
        if allowed:
            await route.fallback()
        else:
            await route.fulfill(status=409, content_type="text/html",
                                body=BLOCK_PAGE.format(reason=reason))
