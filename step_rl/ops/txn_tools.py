"""Browser-side tools around the transaction core (AR038).

* ``record`` - one correct run in a real browser becomes a contract draft
  (``step-rl txn record``);
* ``playwright_capture`` - the scene a hand-off bundle carries: screenshot,
  page, and the browser session so a human can take over;
* ``takeover`` - reopen that session in a visible browser at the right page
  (``step-rl txn takeover``).

Playwright is imported lazily: the core stays usable without the
``[browser]`` extra.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import time
import urllib.request
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Mapping, Optional
from urllib.parse import urlsplit

from ..txn import ReadPlan, Snapshot, normalize
from ..txn.plan import RESOLVE, planned
from ..txn.record import Draft, RequestRecorder, draft_contract

Reader = Callable[..., Awaitable[Snapshot]]


def load_callable(spec: str) -> Any:
    module, _, attr = spec.partition(":")
    if not module or not attr:
        raise ValueError(f"expected module:attribute, got {spec!r}")
    target: Any = importlib.import_module(module)
    for part in attr.split("."):
        target = getattr(target, part)
    return target


def url_reader(url: str, key: str = "id") -> Reader:
    """A JSON endpoint returning ``{collection: [record, ...]}``."""

    def fetch() -> Snapshot:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=15) as response:
            return normalize(json.loads(response.read().decode("utf-8")), key=key)

    async def read() -> Snapshot:
        return await asyncio.to_thread(fetch)

    return read


def browser_channel() -> Optional[str]:
    channel = os.environ.get("STEP_RL_BROWSER_CHANNEL", "msedge")
    return None if channel == "chromium" else channel


async def full_read(reader: Reader) -> Snapshot:
    return await planned(reader)(ReadPlan(RESOLVE))


async def record(
    url: str,
    reader: Reader,
    *,
    origin: str = "",
    drive: Optional[Callable[[Any, str], Awaitable[Any]]] = None,
    intent: str = "",
    storage_state: Optional[str] = None,
    headless: Optional[bool] = None,
    settle: float = 1.0,
    prompt: Callable[[str], str] = input,
) -> Dict[str, Any]:
    """Record one run and draft its contract.  Without ``drive`` a visible
    browser opens and a human does the task, then presses Enter here."""

    from playwright.async_api import async_playwright

    parts = urlsplit(url)
    origin = origin or f"{parts.scheme}://{parts.netloc}"
    recorder = RequestRecorder(origin)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel=browser_channel(),
                                           headless=bool(drive) if headless is None else headless)
        try:
            context = await browser.new_context(storage_state=storage_state, viewport={"width": 1280, "height": 900})
            page = await context.new_page()
            before = await full_read(reader)
            recorder.attach(context)
            await page.goto(url)
            if drive is not None:
                await drive(page, origin)
            else:
                await asyncio.to_thread(prompt, "Do the task once in the browser window, then press Enter here... ")
            await asyncio.sleep(settle)
            after = await full_read(reader)
        finally:
            await browser.close()
    draft = draft_contract(before, after, recorder.requests, intent=intent)
    return {"draft": draft, "before": before, "after": after, "requests": recorder.requests}


def save_recording(result: Mapping[str, Any], out: Path) -> Dict[str, Path]:
    draft: Draft = result["draft"]
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(draft.source, encoding="utf-8")
    raw = out.with_suffix(".recording.json")
    raw.write_text(json.dumps({
        "checks": draft.checks, "notes": draft.notes,
        "requests": [r.to_dict() for r in result["requests"]],
        "before": result["before"], "after": result["after"],
    }, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    _owner_only(raw)
    return {"contract": out, "recording": raw}


def _owner_only(path: Path) -> None:
    """Session files hold live cookies and recordings hold real records: keep them
    readable by the owner only (a no-op on filesystems without POSIX modes)."""

    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def playwright_capture(page: Any, folder: Path, *, keep: Optional[Callable[[], None]] = None):
    """``Handoff.capture`` for a Playwright page: screenshot, URL, title and the
    browser session (cookies + storage) a human can resume in ``takeover``."""

    folder = Path(folder)

    async def capture(outcome: str) -> Dict[str, str]:
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        shot = folder / f"{outcome}-{stamp}.png"
        state = folder / f"{outcome}-{stamp}.session.json"
        await page.screenshot(path=str(shot), full_page=True)
        await page.context.storage_state(path=str(state))
        _owner_only(state)
        if keep is not None:
            keep()
        return {"screenshot": str(shot), "page_url": page.url, "page_title": await page.title(),
                "storage_state": str(state)}

    return capture


def save_bundle(bundle: Any, folder: Path) -> Path:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"handoff-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(bundle.to_dict(), ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    path.with_suffix(".md").write_text(bundle.to_markdown(), encoding="utf-8")
    return path


def takeover_target(bundle: Mapping[str, Any]) -> str:
    links = bundle.get("links") or []
    evidence = bundle.get("evidence") or {}
    return (links[0]["url"] if links else "") or evidence.get("page_url", "")


async def takeover(bundle: Mapping[str, Any], *, wait: bool = True, url: str = "") -> str:
    """Open the hand-off scene in a visible browser with the executor's session."""

    from playwright.async_api import async_playwright

    target = url or takeover_target(bundle)
    if not target:
        raise ValueError("the bundle has no link or page to open")
    state = (bundle.get("evidence") or {}).get("storage_state")
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel=browser_channel(), headless=False)
        try:
            context = await browser.new_context(storage_state=state if state and Path(state).is_file() else None,
                                                no_viewport=True)
            page = await context.new_page()
            await page.goto(target)
            if wait:
                await page.wait_for_event("close", timeout=0)
        finally:
            await browser.close()
    return target
