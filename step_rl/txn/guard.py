"""Unique-target guard: act on exactly one element or do nothing (AR036)."""

from __future__ import annotations

import re
from typing import Any, Optional, Pattern


class AmbiguousTarget(RuntimeError):
    def __init__(self, description: str, count: int) -> None:
        super().__init__(f"{description}: {count} candidate(s), expected exactly 1 - no action taken")
        self.count = count


class DangerousTarget(PermissionError):
    pass


async def locate_unique(locator: Any, description: str) -> Any:
    """Return ``locator`` if it resolves to exactly one element, else raise before acting."""

    count = await locator.count()
    if count != 1:
        raise AmbiguousTarget(description, count)
    return locator


async def accessible_text(locator: Any) -> str:
    return await locator.evaluate(
        """el => [el.getAttribute('aria-label'), el.getAttribute('title'), el.value,
                  el.innerText].filter(Boolean).join(' ')"""
    )


async def click_unique(locator: Any, description: str, forbid: Optional[Pattern[str]] = None) -> None:
    target = await locate_unique(locator, description)
    if forbid is not None:
        text = await accessible_text(target)
        if forbid.search(text):
            raise DangerousTarget(f"{description}: refused dangerous control {text.strip()!r}")
    await target.click()


BULK_DANGER = re.compile(r"全部|批量|清空|删除所有|close all|delete all", re.IGNORECASE)
