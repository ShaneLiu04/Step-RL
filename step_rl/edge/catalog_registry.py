"""Site-neutral product catalog registry (AR035).

Core modules (verifier, induction, hierarchy, observation, expert, memory)
look products up here instead of importing a concrete site's ``PRODUCTS``.
Two layers:

* **resident** - written at import time by sites (``site.py`` registers the
  local shop).  Process-wide, write-once per pid.
* **overlay** - written by :func:`scoped_catalog` for one execution context.
  It lives in a :class:`contextvars.ContextVar`, so every asyncio task and
  every thread sees only its own overlay; concurrent sessions never leak
  catalog entries into each other.

This module must not import any ``step_rl.edge`` module (sites import it).
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, Iterable, Iterator, Mapping, NamedTuple, Optional, Tuple


class CatalogEntry(NamedTuple):
    name: str
    keywords: Tuple[str, ...]


_RESIDENT: Dict[str, CatalogEntry] = {}
_RESIDENT_LOCK = threading.Lock()
_OVERLAY: ContextVar[Optional[Mapping[str, CatalogEntry]]] = ContextVar(
    "step_rl_catalog_overlay", default=None
)


def _entry(item: Any) -> Tuple[str, CatalogEntry]:
    return str(item.pid), CatalogEntry(str(item.name), tuple(item.keywords))


def _conflict(pid: str, existing: CatalogEntry, new: CatalogEntry) -> ValueError:
    return ValueError(
        f"catalog conflict for pid {pid!r}: {existing} already registered, got {new}"
    )


def register_catalog(items: Iterable[Any]) -> None:
    """Register ``items`` (objects with ``pid``/``name``/``keywords``) permanently."""

    entries = [_entry(item) for item in items]
    with _RESIDENT_LOCK:
        for pid, entry in entries:
            existing = _RESIDENT.get(pid)
            if existing is not None and existing != entry:
                raise _conflict(pid, existing, entry)
        for pid, entry in entries:
            _RESIDENT[pid] = entry


@contextmanager
def scoped_catalog(items: Iterable[Any]) -> Iterator[None]:
    """Make ``items`` visible to :func:`lookup` in this execution context only."""

    overlay = _OVERLAY.get() or {}
    added: Dict[str, CatalogEntry] = {}
    for pid, entry in (_entry(item) for item in items):
        existing = _RESIDENT.get(pid) or overlay.get(pid) or added.get(pid)
        if existing is not None:
            if existing != entry:
                raise _conflict(pid, existing, entry)
            continue
        added[pid] = entry
    token = _OVERLAY.set({**overlay, **added}) if added else None
    try:
        yield
    finally:
        if token is not None:
            _OVERLAY.reset(token)


def lookup(pid: str) -> Optional[CatalogEntry]:
    """Overlay of the current context first, then the resident layer."""

    if not pid:
        return None
    return (_OVERLAY.get() or {}).get(pid) or _RESIDENT.get(pid)
