"""Shared real-browser session lifecycle for remote adapters (AR030+).

AR035 access modes:

* ``ephemeral``  - launch + fresh context (tests / CI; the historical default).
* ``persistent`` - a dedicated on-disk profile, headed by default, so a manual
  login survives across runs and the browser looks like a normal user's.
* ``cdp``        - attach to an Edge the user started with
  ``--remote-debugging-port``.  Explicit opt-in, loopback endpoints only, and
  closing the session only closes the pages this session opened.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from .evidence import EvidenceWriter

MODES = ("ephemeral", "persistent", "cdp")
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
DEFAULT_CDP_ENDPOINT = "http://127.0.0.1:9222"


def default_profile_dir(site: str) -> Path:
    """Dedicated browser profile outside the repository."""

    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / "StepRL" / "profiles" / site
    return Path.home() / ".step_rl" / "profiles" / site


def _ensure_writable_dir(path: Path) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
        if not path.is_dir():
            raise NotADirectoryError(str(path))
        with tempfile.TemporaryFile(dir=path):
            pass
    except OSError as exc:
        raise RuntimeError(
            f"browser profile directory is not usable: {path} ({exc})"
        ) from exc


class BrowserSession:
    """Owns one Playwright context/page; subclasses add site semantics."""

    settle_seconds = 1.5

    def __init__(
        self,
        *,
        site_name: str,
        evidence: Optional[EvidenceWriter] = None,
        headless: Optional[bool] = None,
        min_action_interval: float = 5.0,
        max_pages: int = 20,
        mode: str = "ephemeral",
        profile_dir: Optional[str] = None,
        cdp_endpoint: str = DEFAULT_CDP_ENDPOINT,
        allow_cdp: Optional[bool] = None,
    ) -> None:
        if mode not in MODES:
            raise ValueError(f"unknown browser mode {mode!r}; expected one of {MODES}")
        self.name = site_name
        self.evidence = evidence
        self.mode = mode
        self.headless = (mode != "persistent") if headless is None else headless
        self.profile_dir = profile_dir
        self.cdp_endpoint = cdp_endpoint or DEFAULT_CDP_ENDPOINT
        if allow_cdp is None:
            allow_cdp = os.environ.get("STEP_RL_ALLOW_CDP") == "1"
        self.allow_cdp = allow_cdp
        self.min_action_interval = min_action_interval
        self.max_pages = max_pages
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._owns_context = True
        self._owned_pages: List[Any] = []
        self.page: Any = None
        self.pages_loaded = 0
        self._last_action = 0.0

    async def open_session(
        self,
        *,
        storage_state: Optional[str] = None,
        manual_login: bool = False,
    ) -> None:
        if self.mode == "cdp":
            await self._open_cdp()
        elif self.mode == "persistent":
            await self._open_persistent()
        else:
            await self._open_ephemeral(storage_state)
        self.page.set_default_timeout(15000)
        self._last_action = time.monotonic()

    def _launch_kwargs(self) -> Dict[str, Any]:
        kwargs: Dict[str, Any] = {"headless": self.headless}
        executable = os.environ.get("STEP_RL_BROWSER_PATH")
        if executable:
            kwargs["executable_path"] = executable
        else:
            kwargs["channel"] = "msedge"
        return kwargs

    async def _open_ephemeral(self, storage_state: Optional[str]) -> None:
        from playwright.async_api import async_playwright

        self._pw = await async_playwright().start()
        self._browser = await self._pw.chromium.launch(**self._launch_kwargs())
        context_kwargs: Dict[str, Any] = {"viewport": {"width": 1280, "height": 900}}
        if storage_state and Path(storage_state).exists():
            context_kwargs["storage_state"] = storage_state
        self._context = await self._browser.new_context(**context_kwargs)
        self.page = await self._context.new_page()

    async def _open_persistent(self) -> None:
        profile = Path(self.profile_dir) if self.profile_dir else default_profile_dir(self.name)
        _ensure_writable_dir(profile)
        from playwright.async_api import async_playwright

        self._pw = await async_playwright().start()
        self._context = await self._pw.chromium.launch_persistent_context(
            str(profile),
            viewport={"width": 1280, "height": 900},
            **self._launch_kwargs(),
        )
        pages = self._context.pages
        self.page = pages[0] if pages else await self._context.new_page()

    async def _open_cdp(self) -> None:
        if not self.allow_cdp:
            raise PermissionError(
                "cdp mode attaches to your own browser and must be enabled "
                "explicitly: pass allow_cdp=True or set STEP_RL_ALLOW_CDP=1"
            )
        parsed = urlparse(self.cdp_endpoint)
        host = (parsed.hostname or "").lower()
        if host not in LOOPBACK_HOSTS:
            raise ValueError(
                f"cdp endpoint host {host or self.cdp_endpoint!r} is not local; "
                f"only {', '.join(LOOPBACK_HOSTS)} are allowed"
            )
        from playwright.async_api import async_playwright

        self._pw = await async_playwright().start()
        try:
            self._browser = await self._pw.chromium.connect_over_cdp(
                self.cdp_endpoint, timeout=5000
            )
        except Exception as exc:
            with suppress(Exception):
                await self._pw.stop()
            self._pw = None
            port = parsed.port or 9222
            raise RuntimeError(
                f"cannot attach to {self.cdp_endpoint}: {exc}. Start Edge with "
                f"msedge --remote-debugging-port={port} and retry"
            ) from exc
        if self._browser.contexts:
            self._context = self._browser.contexts[0]
            self._owns_context = False
        else:
            self._context = await self._browser.new_context()
        self.page = await self._context.new_page()
        self._owned_pages.append(self.page)

    async def save_storage_state(self, path: str) -> None:
        if self._context is None:
            raise RuntimeError(f"{self.name} session not open")
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        await self._context.storage_state(path=str(target))

    async def close(self) -> None:
        if self.mode == "cdp":
            for page in self._owned_pages:
                with suppress(Exception):
                    await page.close()
            self._owned_pages.clear()
            if self._owns_context and self._context is not None:
                with suppress(Exception):
                    await self._context.close()
        else:
            for obj in (self._context, self._browser):
                if obj:
                    with suppress(Exception):
                        await obj.close()
        if self._pw:
            with suppress(Exception):
                await self._pw.stop()
        self._pw = self._browser = self._context = self.page = None

    def _require(self):
        if self.page is None:
            raise RuntimeError(f"{self.name} session not open")
        return self.page

    async def _rate_limit(self) -> None:
        elapsed = time.monotonic() - self._last_action
        if elapsed < self.min_action_interval:
            await asyncio.sleep(self.min_action_interval - elapsed)
        self._last_action = time.monotonic()

    def _count_page(self) -> None:
        if self.pages_loaded >= self.max_pages:
            raise RuntimeError(f"page budget exceeded: {self.pages_loaded}")
        self.pages_loaded += 1

    async def _settle(self) -> None:
        try:
            await self.page.wait_for_load_state("domcontentloaded", timeout=8000)
        except Exception:
            pass
        await asyncio.sleep(self.settle_seconds)

    async def goto(self, url: str) -> None:
        self._require()
        await self._rate_limit()
        self._count_page()
        await self.page.goto(url, wait_until="domcontentloaded")
        await self._settle()

    async def capture(self, name: str) -> Dict[str, str]:
        page = self._require()
        result: Dict[str, str] = {}
        if self.evidence is not None:
            with suppress(Exception):
                result["screenshot"] = str(
                    self.evidence.screenshot(
                        await page.screenshot(full_page=False), name
                    )
                )
            with suppress(Exception):
                result["html"] = str(self.evidence.html(await page.content(), name))
        return result
