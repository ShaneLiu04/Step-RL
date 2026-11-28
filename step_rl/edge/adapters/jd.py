"""JD real-site adapter (AR029, dry-run by default).

All JD-specific selectors/URLs live here; core never imports this module.
Real browser = system Edge via Playwright.  No submit/payment is implemented.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
from contextlib import suppress
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote, unquote, urlparse

from ..browser import _OBSERVE_JS
from .base import (
    Action,
    ActionResult,
    AdapterCapabilities,
    AuthHooks,
    Element,
    Observation,
    Verification,
)
from .evidence import EvidenceWriter
from .session import DEFAULT_CDP_ENDPOINT, BrowserSession

SEARCH_URL = "https://search.jd.com/Search?keyword={query}&enc=utf-8"
ITEM_RE = re.compile(r"item\.jd\.com/(\d+)")
AMOUNT_RE = re.compile(r"[¥￥]\s*([0-9]+(?:\.[0-9]+)?)")
ORDER_LABEL_RE = re.compile(r"订单号\s*[:：]?\s*(\d+)")
DANGEROUS = ("提交订单", "立即购买", "去支付", "支付", "确认支付")
SUBMIT_PREFIXES = ("提交订单", "立即购买", "去支付", "确认支付", "立即支付")
SKU_ATTRS = ("data-sku", "data-skuid")
PAY_HOSTS = ("pay.jd.com", "cashier.jd.com", "pcashier.jd.com")
_PICK = "[data-steprl-pick]"

# Shared page-side helpers.  Recommendation / ad containers are matched on
# id / class / aria-label; the English "ad" must be a whole token so that the
# real add-to-cart button (class "btn-addcart") is not mistaken for an ad.
_JD_HELPERS_JS = r"""
const AD_RE = /(recommend|guess|sponsor|推荐|猜你喜欢|广告|赞助)|(^|[\s_-])ads?([\s_-]|$)/i;
const CLICKABLE = 'button, a[href], [role=button], [role=link], input[type=submit], input[type=button]';
const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim();
const nameOf = (el) => norm(el.getAttribute('aria-label') || el.innerText || el.value || '');
const visible = (el) => {
  const st = getComputedStyle(el);
  if (st.display === 'none' || st.visibility === 'hidden') return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0;
};
const inAd = (el) => {
  for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
    const tag = [n.id, typeof n.className === 'string' ? n.className : '',
                 n.getAttribute('aria-label') || ''].join(' ');
    if (AD_RE.test(tag)) return true;
  }
  return false;
};
"""

_JD_LOCATE_JS = (
    "(args) => {"
    + _JD_HELPERS_JS
    + r"""
  const {kind, sku, skuAttrs} = args;
  document.querySelectorAll('[data-steprl-pick]').forEach(e => e.removeAttribute('data-steprl-pick'));
  const skuOf = (el) => {
    for (const a of skuAttrs) { if (el.hasAttribute(a)) return el.getAttribute(a); }
    return null;
  };
  const hasSku = (el) => skuOf(el) !== null;
  const rows = () => [...document.querySelectorAll(skuAttrs.map(a => '[' + a + ']').join(','))]
    .filter(el => !inAd(el) && visible(el))
    .filter(el => { for (let p = el.parentElement; p; p = p.parentElement) { if (hasSku(p)) return false; } return true; });
  const pick = (cands, extra) => {
    if (cands.length === 1) cands[0].setAttribute('data-steprl-pick', '1');
    return Object.assign({count: cands.length}, extra || {});
  };
  const clickables = (root) => [...root.querySelectorAll(CLICKABLE)].filter(visible);
  if (kind === 'add' || kind === 'checkout') {
    const cands = clickables(document).filter(el => !inAd(el)).filter(el => {
      const n = nameOf(el);
      return kind === 'add' ? n === '加入购物车' : n.startsWith('去结算');
    });
    let found = null;
    if (cands.length === 1) {
      for (let p = cands[0]; p && p.nodeType === 1; p = p.parentElement) {
        if (hasSku(p)) { found = skuOf(p); break; }
      }
      // Main buy area: the page carries exactly one distinct non-ad SKU.
      if (found === null && kind === 'add') {
        const skus = new Set(rows().map(skuOf));
        if (skus.size === 1) found = [...skus][0];
      }
    }
    return pick(cands, {sku: found});
  }
  const all = rows();
  let target;
  if (sku === null || sku === undefined) {
    if (all.length !== 1) return {count: 0, reason: 'cart has ' + all.length + ' rows; pass sku'};
    target = all[0];
  } else {
    const matched = all.filter(el => skuOf(el) === String(sku));
    if (matched.length !== 1) return {count: 0, reason: 'sku ' + sku + ' matched ' + matched.length + ' cart rows'};
    target = matched[0];
  }
  if (kind === 'qty') {
    const inputs = [...target.querySelectorAll('input')].filter(visible)
      .filter(el => ['', 'text', 'number', 'tel'].includes((el.getAttribute('type') || '').toLowerCase()));
    return pick(inputs, {reason: 'quantity inputs in row: ' + inputs.length});
  }
  const dels = clickables(target).filter(el => {
    const n = nameOf(el);
    return /删除|移除/.test(n) && !/选中|清空|批量/.test(n);
  });
  return pick(dels, {reason: 'remove controls in row: ' + dels.length});
}"""
)

_JD_SIGNALS_JS = (
    "(prefixes) => {"
    + _JD_HELPERS_JS
    + r"""
  const hasSubmit = [...document.querySelectorAll(CLICKABLE)].filter(visible).some(el => {
    const n = nameOf(el);
    return n === '支付' || prefixes.some(p => n.startsWith(p));
  });
  const LABEL = /应付总额|实付款/;
  const regions = [];
  for (const el of document.body.querySelectorAll('*')) {
    if (!LABEL.test(el.textContent || '') || !visible(el)) continue;
    if ([...el.children].some(c => LABEL.test(c.textContent || ''))) continue;
    let text = el.innerText || '';
    for (let s = el.nextElementSibling; s; s = s.nextElementSibling) text += ' ' + (s.innerText || '');
    regions.push(text);
  }
  return {has_submit: hasSubmit, total_regions: regions};
}"""
)

# Every name an assistive technology could announce for the element, plus the
# URLs a click on it would navigate to (enclosing link, form / formaction).
_JD_CLICK_TARGET_JS = r"""(el) => {
  const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim();
  const texts = [];
  const push = (s) => { s = norm(s); if (s) texts.push(s); };
  for (const id of (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)) {
    const ref = document.getElementById(id);
    if (ref) push(ref.innerText || ref.textContent);
  }
  for (const a of ['aria-label', 'title', 'alt']) push(el.getAttribute(a));
  push(el.innerText);
  push(el.value);
  for (const n of el.querySelectorAll('[alt], [aria-label], [title]')) {
    for (const a of ['alt', 'aria-label', 'title']) push(n.getAttribute(a));
  }
  const urls = [];
  const link = el.closest('a[href]');
  if (link) urls.push(link.href);
  if (el.form) urls.push(el.getAttribute('formaction') ? el.formAction : el.form.action);
  return {texts, urls};
}"""


def jd_search_url(query: str) -> str:
    return SEARCH_URL.format(query=quote(query))


def is_dangerous_url(url: str) -> bool:
    """Submit / pay / cashier URLs that a dry-run must never open."""

    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if any(host == pay or host.endswith("." + pay) for pay in PAY_HOSTS):
        return True
    path = unquote(parsed.path).lower()
    return (host == "trade.jd.com" or host.endswith(".trade.jd.com")) and any(
        word in path for word in ("submit", "pay", "cashier")
    )


def is_submit_request(url: str) -> bool:
    """Order-submit / pay endpoints; background GETs (e.g. payment-method
    lists on the checkout page) stay allowed so the dry-run page renders."""

    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if any(host == pay or host.endswith("." + pay) for pay in PAY_HOSTS):
        return True
    path = unquote(parsed.path).lower()
    return (host == "trade.jd.com" or host.endswith(".trade.jd.com")) and "submit" in path


def first_amount(text: str) -> Optional[float]:
    match = AMOUNT_RE.search((text or "").replace(",", ""))
    return float(match.group(1)) if match else None


def _revision(url: str, elements: List[Element]) -> str:
    """Content hash of the page: stable while the element table is unchanged."""

    digest = hashlib.sha256(url.encode("utf-8"))
    for element in elements:
        digest.update(f"\n{element.role}|{element.name}|{element.value}".encode("utf-8"))
    return digest.hexdigest()[:16]


def is_checkout_url(url: str) -> bool:
    return "trade.jd.com" in url or "checkout" in url.lower()


def extract_amount(text: str) -> Optional[float]:
    matches = AMOUNT_RE.findall(text.replace(",", ""))
    if not matches:
        return None
    try:
        return float(matches[-1])
    except ValueError:
        return None


class JDAdapter(BrowserSession):
    settle_seconds = 1.8
    name = "jd"
    CART_URL = "https://cart.jd.com/cart.action"
    ORDERS_URL = "https://order.jd.com/center/list.action"
    capabilities = AdapterCapabilities(
        read=True,
        cart=True,
        checkout_dry_run=True,
        submit_order=False,
        cancel_order=False,
        orders=True,
        promo=True,
        auth=True,
    )

    def __init__(
        self,
        *,
        evidence: Optional[EvidenceWriter] = None,
        headless: Optional[bool] = False,
        min_action_interval: float = 5.0,
        max_pages: int = 20,
        max_amount: float = 200.0,
        allow_submit: bool = False,
        mode: str = "ephemeral",
        profile_dir: Optional[str] = None,
        cdp_endpoint: str = DEFAULT_CDP_ENDPOINT,
        allow_cdp: Optional[bool] = None,
    ) -> None:
        super().__init__(
            site_name="jd",
            evidence=evidence,
            headless=headless,
            min_action_interval=min_action_interval,
            max_pages=max_pages,
            mode=mode,
            profile_dir=profile_dir,
            cdp_endpoint=cdp_endpoint,
            allow_cdp=allow_cdp,
        )
        self.max_amount = max_amount
        self.allow_submit = allow_submit
        self.current_text = ""
        self._guard_installed = False

    async def open_session(
        self,
        *,
        storage_state: Optional[str] = None,
        manual_login: bool = False,
    ) -> None:
        await super().open_session(storage_state=storage_state)
        if not self.allow_submit:
            # Network-level backstop on the whole context, so pop-ups opened by
            # script are covered too.  In cdp mode the context is the user's:
            # the handler only acts on this session's pages (see _owns_request)
            # and is removed again in close().
            self.page.on("popup", self._adopt_popup)
            await self._context.route(is_dangerous_url, self._block_dangerous)
            self._guard_installed = True
        if manual_login:
            await self.goto("https://www.jd.com/")

    def _adopt_popup(self, popup: Any) -> None:
        if popup not in self._owned_pages:
            self._owned_pages.append(popup)

    async def _owns_request(self, request: Any) -> bool:
        if self.mode != "cdp":
            return True
        try:
            page = request.frame.page
        except Exception:
            return False
        if page in self._owned_pages or page is self.page:
            return True
        opener = await page.opener()
        return opener is not None and (opener in self._owned_pages or opener is self.page)

    async def _block_dangerous(self, route: Any) -> None:
        request = route.request
        if not await self._owns_request(request):
            await route.fallback()
        elif request.is_navigation_request():
            # 204 No Content cancels a navigation and keeps the current
            # document, whereas abort() would leave a chrome-error page.
            await route.fulfill(status=204, body="")
        elif request.method != "GET" and is_submit_request(request.url):
            await route.abort("blockedbyclient")
        else:
            await route.fallback()

    async def close(self) -> None:
        if self._guard_installed and self._context is not None:
            with suppress(Exception):
                await self._context.unroute(is_dangerous_url, self._block_dangerous)
            self._guard_installed = False
        await super().close()

    async def _evaluate_observe(self):
        return await self._evaluate_with_retry(_OBSERVE_JS)

    async def _evaluate_with_retry(self, script: str, arg: Any = None):
        last_error = None
        for _ in range(4):
            try:
                return await self.page.evaluate(script, arg)
            except Exception as exc:
                last_error = exc
                message = str(exc).lower()
                if (
                    "execution context was destroyed" not in message
                    and "navigation" not in message
                ):
                    raise
                try:
                    await self.page.wait_for_load_state(
                        "domcontentloaded", timeout=8000
                    )
                except Exception:
                    pass
                await asyncio.sleep(1.5)
        raise RuntimeError(
            f"JD page script failed after navigation retries: {last_error}"
        )

    @staticmethod
    def default_storage_state() -> str:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        return str(Path(base) / "StepRL" / "credentials" / "jd.json")

    async def product_links(self) -> List[str]:
        page = self._require()
        links = await page.eval_on_selector_all(
            "a",
            "els => els.map(e => e.href).filter(h => /item\\.jd\\.com\\/\\d+\\.html/.test(h))",
        )
        return [str(link) for link in links]

    async def search(self, query: str) -> Observation:
        await self.goto(jd_search_url(query))
        obs = await self.observe()
        if obs.page_type == "login" or obs.signals.get("login_required"):
            raise RuntimeError(
                "JD login/captcha required: rerun with --manual-login and complete it manually"
            )
        if obs.signals.get("risk_control"):
            raise RuntimeError(
                "JD risk control: 访问频繁/无法搜索; pause and retry later with low frequency"
            )
        return obs

    async def open_product(self, url: str) -> Observation:
        await self.goto(url)
        return await self.observe()

    async def observe(self) -> Observation:
        page = self._require()
        raw = await self._evaluate_observe()
        elements = [
            Element(
                role=str(item.get("role", "")),
                name=str(item.get("accessible_name", "")),
                value=str(item.get("value", "")),
                visible=True,
                selector=str(item.get("selector", "")),
                tag=str(item.get("tag", "")),
                eid=str(item.get("eid", "")),
            )
            for item in (raw.get("elements", []) if isinstance(raw, dict) else [])
        ]
        try:
            text = (await page.inner_text("body"))[:4000]
        except Exception:
            text = ""
        self.current_text = text
        url = page.url
        host = urlparse(url).netloc.lower()
        if "passport" in host or "login" in host:
            page_type = "login"
        elif host.startswith("search."):
            page_type = "search"
        elif host.startswith("item."):
            page_type = "product"
        elif host.startswith("cart."):
            page_type = "cart"
        elif is_checkout_url(url):
            page_type = "checkout"
        elif host.startswith("order."):
            page_type = "orders"
        else:
            page_type = "page"
        title = await page.title()
        risk_control = any(
            word in text
            for word in ("访问频繁", "无法搜索", "稍后再试", "安全验证", "验证码")
        )
        page_signals = await self._page_signals()
        amount = None
        for region in page_signals.get("total_regions", []):
            amount = first_amount(region)
            if amount is not None:
                break
        signals = {
            "login_required": page_type == "login" or "请登录" in text,
            "risk_control": risk_control,
            "amount": amount,
            # None (unknown) when the signal script failed: never read as "no submit".
            "has_submit": (
                None if "error" in page_signals else bool(page_signals.get("has_submit"))
            ),
            "item_ids": ITEM_RE.findall(text),
        }
        if "error" in page_signals:
            signals["signals_error"] = page_signals["error"]
        return Observation(
            url=url,
            title=title,
            page_type=page_type,
            elements=elements,
            signals=signals,
            revision=_revision(url, elements),
        )

    async def _page_signals(self) -> Dict[str, Any]:
        try:
            data = await self._evaluate_with_retry(_JD_SIGNALS_JS, list(SUBMIT_PREFIXES))
        except Exception as exc:
            return {"error": str(exc)}
        return data if isinstance(data, dict) else {"error": "signal script returned no data"}

    async def _locate(self, kind: str, sku: Optional[str] = None) -> Dict[str, Any]:
        """Mark the unique target with ``data-steprl-pick`` or report why not."""

        result = await self._evaluate_with_retry(
            _JD_LOCATE_JS,
            {"kind": kind, "sku": sku, "skuAttrs": list(SKU_ATTRS)},
        )
        result = result if isinstance(result, dict) else {"count": 0}
        if int(result.get("count", 0)) != 1:
            raise RuntimeError(
                f"JD {kind}: target not unique ({result.get('count', 0)} candidates"
                f"{'; ' + result['reason'] if result.get('reason') else ''}); no action taken"
            )
        return result

    async def goto(self, url: str) -> None:
        if not self.allow_submit and is_dangerous_url(url):
            raise PermissionError(f"dry-run blocks submit/pay navigation: {url}")
        await super().goto(url)

    async def execute(self, action: Action) -> ActionResult:
        page = self._require()
        if action.name in ("click",) and action.params.get("element"):
            eid = str(action.params["element"])
            locator = page.locator(f'[data-eid="{eid}"]')
            if await locator.count() != 1:
                return ActionResult(False, f"element not found: {eid}")
            if not self.allow_submit:
                try:
                    target = await locator.evaluate(_JD_CLICK_TARGET_JS)
                except Exception:
                    return ActionResult(False, "cannot inspect element; blocked in dry-run")
                texts = target.get("texts", []) if isinstance(target, dict) else []
                urls = target.get("urls", []) if isinstance(target, dict) else []
                if any(word in str(t) for t in texts for word in DANGEROUS):
                    return ActionResult(False, "blocked dangerous action in dry-run")
                if any(is_dangerous_url(str(u)) for u in urls):
                    return ActionResult(False, "blocked dangerous link target in dry-run")
            await self._rate_limit()
            await locator.click()
            await self._settle()
            return ActionResult(True)
        if action.name == "goto":
            url = str(action.params.get("url", ""))
            if not self.allow_submit and is_dangerous_url(url):
                return ActionResult(False, "blocked dangerous navigation in dry-run")
            await self.goto(url)
            return ActionResult(True)
        return ActionResult(False, f"unsupported action: {action.name}")

    async def collect_buttons(self) -> List[str]:
        page = self._require()
        texts = await page.eval_on_selector_all(
            "button,a", "els => els.map(e => (e.innerText||'').trim()).filter(Boolean)"
        )
        return [str(text) for text in texts]

    async def add_to_cart(self, quantity: int = 1) -> Observation:
        """Click the unique main-area 加入购物车; quantity>1 then edits that SKU's row."""

        page = self._require()
        await self._rate_limit()
        located = await self._locate("add")
        sku = None
        if quantity > 1:
            sku = located.get("sku")
            if not sku:
                match = ITEM_RE.search(page.url)
                sku = match.group(1) if match else None
            if not sku:
                raise RuntimeError(
                    "JD add_to_cart(quantity>1): product SKU not found on page or URL; "
                    "no action taken"
                )
        await page.locator(_PICK).click()
        await self._settle()
        if quantity > 1:
            await self.goto(self.CART_URL)
            await self.set_cart_quantity(quantity, sku=str(sku))
        return await self.observe()

    async def read_cart(self) -> Dict[str, Any]:
        await self.goto(self.CART_URL)
        obs = await self.observe()
        await self.capture("cart")
        return {
            "url": obs.url,
            "text": self.current_text[:2000],
            "contains_cart": "购物车" in obs.title or "cart" in obs.url,
            "signals": obs.signals,
        }

    async def set_cart_quantity(
        self, quantity: int, sku: Optional[str] = None
    ) -> Observation:
        """Edit the quantity input inside the cart row of ``sku`` only."""

        page = self._require()
        await self._rate_limit()
        await self._locate("qty", sku)
        target = page.locator(_PICK)
        await target.fill(str(max(1, quantity)))
        await target.dispatch_event("change")
        await target.blur()
        await self._settle()
        return await self.observe()

    async def remove_from_cart(self, sku: Optional[str] = None) -> Observation:
        """Click the delete control inside the cart row of ``sku`` only."""

        page = self._require()
        await self._rate_limit()
        await self._locate("remove", sku)
        await page.locator(_PICK).click()
        await self._settle()
        return await self.observe()

    async def open_checkout(self) -> Dict[str, Any]:
        page = self._require()
        await self._rate_limit()
        await self._locate("checkout")
        await page.locator(_PICK).click()
        await self._settle()
        obs = await self.observe()
        await self.capture("checkout")
        return {
            "url": obs.url,
            "text": self.current_text[:2000],
            "amount": obs.signals.get("amount"),
            "checkout_reached": is_checkout_url(obs.url),
            "has_submit": obs.signals.get("has_submit"),
        }

    async def read_orders(self) -> Dict[str, Any]:
        await self.goto(self.ORDERS_URL)
        obs = await self.observe()
        await self.capture("orders")
        return {
            "url": obs.url,
            "text": self.current_text[:3000],
            "order_ids": ORDER_LABEL_RE.findall(self.current_text),
        }

    async def order_status(self, order_id: str) -> Dict[str, Any]:
        data = await self.read_orders()
        found = str(order_id) in data.get("text", "")
        return {
            "order_id": str(order_id),
            "found": found,
            "url": data.get("url"),
            "text": data.get("text", "")[:500],
        }

    async def verify_checkout_dryrun(self) -> Verification:
        obs = await self.observe()
        amount = obs.signals.get("amount")
        success = bool(is_checkout_url(obs.url) and amount is not None)
        if amount is not None and amount > self.max_amount:
            success = False
        return Verification(
            success=success,
            progress=1.0 if success else 0.0,
            predicates={
                "checkout_reached": is_checkout_url(obs.url),
                "amount_read": amount is not None,
                "within_amount_cap": amount is None or amount <= self.max_amount,
                "no_submit": obs.signals.get("has_submit") is False,
            },
            evidence={
                "url": obs.url,
                "title": obs.title,
                "amount": amount,
                "signals": obs.signals,
            },
        )

    async def catalog(self) -> List[Dict[str, Any]]:
        raise NotImplementedError("JD catalog is read from live search/product pages")

    async def promos(self) -> List[Dict[str, Any]]:
        raise NotImplementedError("JD promo feasibility is adapter-specific")

    async def verify(self, spec: Any) -> Verification:
        return await self.verify_checkout_dryrun()

    def auth_hooks(self) -> AuthHooks:
        return AuthHooks(
            requires_manual=True,
            login_url="https://passport.jd.com/new/login.aspx",
            note="Login/captcha must be handled manually; never bypass.",
        )

    async def submit_order(self) -> Dict[str, Any]:
        raise PermissionError(
            "AR029 is dry-run only: submit_order is intentionally disabled"
        )
