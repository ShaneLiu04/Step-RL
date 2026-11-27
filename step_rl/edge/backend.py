"""Site backend contract used by the unified runtime (AR035).

The runtime needs exactly four things from a site: its catalog, its coupons,
the authoritative state that feeds the verifier Φ, and a way to cancel an
order for Saga compensation.  ``LocalShopBackend`` serves the bundled shop;
any other system (an enterprise ticketing / approval backend) only has to
implement the same four methods.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, Iterable, List, Optional, Protocol

from .planner import CatalogItem, PromoInfo, fetch_catalog, fetch_promos


class SiteBackend(Protocol):
    def catalog(self) -> List[CatalogItem]: ...

    def promos(self) -> List[PromoInfo]: ...

    async def state(self) -> Dict[str, Any]: ...

    async def cancel_order(self, order_id: str) -> Dict[str, Any]: ...


class LocalShopBackend:
    """The bundled local shop.

    ``/api/state`` is scoped to the browser session cookie, so state and
    cancellation go through ``env``'s page rather than a separate client.
    """

    def __init__(self, env: Any) -> None:
        self.env = env

    def catalog(self) -> List[CatalogItem]:
        return fetch_catalog(self.env.server.base_url)

    def promos(self) -> List[PromoInfo]:
        return fetch_promos(self.env.server.base_url)

    async def state(self) -> Dict[str, Any]:
        return await self.env.get_state()

    async def cancel_order(self, order_id: str) -> Dict[str, Any]:
        return await self.env.cancel_order(order_id)


class InMemoryBackend:
    """A backend held entirely in memory (tests, enterprise-system stand-in)."""

    def __init__(
        self,
        catalog: Iterable[CatalogItem],
        promos: Iterable[PromoInfo] = (),
        state: Optional[Dict[str, Any]] = None,
    ) -> None:
        self._catalog = list(catalog)
        self._promos = list(promos)
        self._state: Dict[str, Any] = state if state is not None else {}
        self._state.setdefault("cart", {})
        self._state.setdefault("orders", [])

    def catalog(self) -> List[CatalogItem]:
        return list(self._catalog)

    def promos(self) -> List[PromoInfo]:
        return list(self._promos)

    async def state(self) -> Dict[str, Any]:
        return self._state

    async def cancel_order(self, order_id: str) -> Dict[str, Any]:
        for order in self._state.get("orders", []):
            if str(order.get("id")) == str(order_id):
                order["status"] = "cancelled"
                return {"ok": True, "order": copy.deepcopy(order)}
        return {"ok": False, "error": f"order not found: {order_id}"}


def resolve_backend(env: Any, backend: Optional[SiteBackend]) -> SiteBackend:
    """Explicit backend first, else the local shop behind ``env.server``."""

    if backend is not None:
        return backend
    server = getattr(env, "server", None)
    if server is not None and getattr(server, "base_url", ""):
        return LocalShopBackend(env)
    raise ValueError(
        "run_task requires a SiteBackend: pass backend=... "
        "or an env with a local shop server"
    )
