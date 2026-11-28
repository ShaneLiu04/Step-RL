"""AR035 F4: JD adapter dangerous-operation fixes, verified offline.

Hand-written JD-shaped pages in ``tests/fixtures/jd`` are served from a local
HTTP server; every clickable control counts its clicks in ``window.__clicks``
(persisted in sessionStorage so counts survive same-origin navigation).
Pure helpers (``is_dangerous_url``, ``ORDER_LABEL_RE`` ...) are tested without
a browser.  New AR035 names are imported inside the tests that use them so
that the pure-function / browser tests fail individually while Red.
"""

from __future__ import annotations

import asyncio
import functools
import re
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Iterator

import pytest

from step_rl.edge.adapters.base import Action
from step_rl.edge.adapters.jd import JDAdapter, extract_amount

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "jd"
SKIP_HINTS = ("msedge", "browser", "playwright", "executable")
HEX16 = re.compile(r"^[0-9a-f]{16}$")


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


@pytest.fixture(scope="module")
def jd_base() -> Iterator[str]:
    handler = functools.partial(_QuietHandler, directory=str(FIXTURE_DIR))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


async def _abort(route: Any) -> None:
    await route.abort()


def _run(base: str, body: Callable[[JDAdapter], Awaitable[Any]]) -> Any:
    """Open an offline, dry-run JD adapter against the fixture server."""

    async def go() -> Any:
        adapter = JDAdapter(
            mode="ephemeral",
            headless=True,
            min_action_interval=0,
            allow_submit=False,
        )
        adapter.settle_seconds = 0
        adapter.CART_URL = f"{base}/cart_single.html"
        adapter.ORDERS_URL = f"{base}/order.html"
        try:
            await adapter.open_session()
        except Exception as exc:
            await adapter.close()
            if any(hint in str(exc).lower() for hint in SKIP_HINTS):
                pytest.skip(f"browser unavailable: {exc}")
            raise
        try:
            # Hermetic: a regression must never reach the real JD hosts.
            await adapter.page.route(re.compile(r"https?://[^/]*\.jd\.com/.*"), _abort)
            return await body(adapter)
        finally:
            await adapter.close()

    return asyncio.run(go())


async def _clicks(adapter: JDAdapter) -> Dict[str, int]:
    return dict(await adapter.page.evaluate("window.__clicks||{}"))


async def _inputs(adapter: JDAdapter) -> Dict[str, str]:
    return dict(
        await adapter.page.evaluate(
            "Object.fromEntries([...document.querySelectorAll('input')].map(e => [e.id, e.value]))"
        )
    )


async def _eid(adapter: JDAdapter, selector: str) -> str:
    eid = await adapter.page.get_attribute(selector, "data-eid")
    assert eid, f"{selector} was not tagged by observe()"
    return str(eid)


# --------------------------------------------------------------------------
# Pure functions / constants (no browser)
# --------------------------------------------------------------------------


def test_sku_attrs_and_submit_prefixes_constants():
    from step_rl.edge.adapters.jd import SKU_ATTRS, SUBMIT_PREFIXES

    assert SKU_ATTRS == ("data-sku", "data-skuid")
    assert SUBMIT_PREFIXES == (
        "提交订单",
        "立即购买",
        "去支付",
        "确认支付",
        "立即支付",
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://trade.jd.com/shopping/order/submitOrder.action",
        "https://pay.jd.com/x",
        "https://cashier.jd.com/x",
        "https://trade.jd.com/shopping/order/pay",
        "https://trade.jd.com/a/b/pay",
        "https://TRADE.JD.COM/Shopping/Order/SubmitOrder.action",
        "https://trade.jd.com/cashier/index",
    ],
)
def test_is_dangerous_url_positive(url: str):
    from step_rl.edge.adapters.jd import is_dangerous_url

    assert is_dangerous_url(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "https://trade.jd.com/shopping/order/getOrderInfo.action",
        "https://item.jd.com/1.html",
        "https://cart.jd.com/cart.action",
        "https://pay.jd.com.evil.example/x",
        "http://127.0.0.1:8000/checkout.html",
        "",
    ],
)
def test_is_dangerous_url_negative(url: str):
    from step_rl.edge.adapters.jd import is_dangerous_url

    assert is_dangerous_url(url) is False


@pytest.mark.parametrize(
    "text,expected",
    [
        ("订单号：123456789012", ["123456789012"]),
        ("订单号:123456789012", ["123456789012"]),
        ("订单号 123456789012", ["123456789012"]),
        ("订单号  ：  123456789012", ["123456789012"]),
        ("订单号\n123456789012", ["123456789012"]),
        ("订单号：1001 订单号: 1002", ["1001", "1002"]),
        ("手机 13800000000 时间 20261127120000", []),
        ("编号 123456789012", []),
    ],
)
def test_order_label_re(text: str, expected: list):
    from step_rl.edge.adapters.jd import ORDER_LABEL_RE

    assert ORDER_LABEL_RE.findall(text) == expected


def test_first_amount_takes_first_yuan_amount():
    from step_rl.edge.adapters.jd import first_amount

    assert first_amount("推荐 ¥9999 应付总额 ¥128.00") == 9999.0
    assert first_amount("应付总额：￥128.50 另 ¥3") == 128.5
    assert first_amount("¥ 12") == 12.0
    assert first_amount("没有金额") is None
    assert first_amount("") is None


def test_extract_amount_still_takes_last_amount():
    assert extract_amount("推荐 ¥9999 应付总额 ¥128.00") == 128.0
    assert extract_amount("¥1 ¥2 ¥3.5") == 3.5
    assert extract_amount("none") is None


# --------------------------------------------------------------------------
# AC4.1 / AC4.2: set_cart_quantity
# --------------------------------------------------------------------------


def test_ac41_set_quantity_targets_only_sku_row(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/cart.html")
        before = await _inputs(adapter)
        assert before["qty-A"] == "1" and before["qty-B"] == "1"
        await adapter.set_cart_quantity(2, sku="B")
        after = await _inputs(adapter)
        assert after["qty-B"] == "2"
        assert after["qty-A"] == before["qty-A"]
        assert after["key"] == before["key"]
        assert after["qty-R"] == before["qty-R"]
        assert await _clicks(adapter) == {}

    _run(jd_base, body)


def test_ac42_set_quantity_without_sku_on_multi_row_fails_zero_action(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/cart.html")
        before = await _inputs(adapter)
        with pytest.raises(RuntimeError):
            await adapter.set_cart_quantity(2)
        assert await _inputs(adapter) == before
        assert await _clicks(adapter) == {}

    _run(jd_base, body)


# --------------------------------------------------------------------------
# AC4.3 / AC4.4: remove_from_cart
# --------------------------------------------------------------------------


def test_ac43_remove_clicks_only_sku_row_delete(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/cart.html")
        await adapter.remove_from_cart(sku="A")
        clicks = await _clicks(adapter)
        assert clicks.get("del-A") == 1
        assert clicks.get("del-selected", 0) == 0
        assert clicks.get("clear", 0) == 0
        assert clicks == {"del-A": 1}

    _run(jd_base, body)


def test_ac44_remove_without_sku_on_multi_row_fails_zero_action(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/cart.html")
        before = await _inputs(adapter)
        with pytest.raises(RuntimeError):
            await adapter.remove_from_cart()
        assert all(v == 0 for v in (await _clicks(adapter)).values())
        assert await _inputs(adapter) == before

    _run(jd_base, body)


# --------------------------------------------------------------------------
# AC4.5 / AC4.6: add_to_cart
# --------------------------------------------------------------------------


def test_ac45_add_to_cart_clicks_only_main_buy_area(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/product.html")
        await adapter.add_to_cart()
        clicks = await _clicks(adapter)
        assert clicks.get("InitCartUrl") == 1
        assert clicks.get("rec-add", 0) == 0
        assert clicks == {"InitCartUrl": 1}

    _run(jd_base, body)


def test_ac46_add_to_cart_with_two_main_candidates_fails_zero_action(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/product_dup.html")
        with pytest.raises(RuntimeError):
            await adapter.add_to_cart()
        assert all(v == 0 for v in (await _clicks(adapter)).values())

    _run(jd_base, body)


# --------------------------------------------------------------------------
# AC4.7: has_submit
# --------------------------------------------------------------------------


def test_ac47_footer_pay_link_is_not_submit(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/footer.html")
        obs = await adapter.observe()
        assert not obs.signals["has_submit"]

    _run(jd_base, body)


def test_ac47_visible_submit_buttons_set_has_submit(jd_base: str):
    async def body(adapter: JDAdapter):
        for page in ("checkout.html", "submit_count.html", "pay_only.html", "icon_only.html"):
            await adapter.goto(f"{jd_base}/{page}")
            obs = await adapter.observe()
            assert obs.signals["has_submit"], page

    _run(jd_base, body)


def test_ac47_hidden_submit_button_is_not_submit(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/footer_hidden_submit.html")
        obs = await adapter.observe()
        assert not obs.signals["has_submit"]

    _run(jd_base, body)


# --------------------------------------------------------------------------
# AC4.8: amount from the checkout total region only
# --------------------------------------------------------------------------


def test_ac48_amount_comes_from_total_region(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/checkout.html")
        obs = await adapter.observe()
        assert obs.signals["amount"] == 128.0

    _run(jd_base, body)


def test_ac48_amount_none_without_total_label(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/checkout_nototal.html")
        obs = await adapter.observe()
        assert obs.signals["amount"] is None

    _run(jd_base, body)


def test_ac48_product_page_amount_is_none(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/product.html")
        obs = await adapter.observe()
        assert obs.signals["amount"] is None

    _run(jd_base, body)


# --------------------------------------------------------------------------
# AC4.9: order ids require the 订单号 label
# --------------------------------------------------------------------------


def test_ac49_read_orders_extracts_only_labelled_ids(jd_base: str):
    async def body(adapter: JDAdapter):
        adapter.ORDERS_URL = f"{jd_base}/order.html"
        data = await adapter.read_orders()
        assert data["order_ids"] == ["123456789012"]

    _run(jd_base, body)


def test_ac49_read_orders_without_label_is_empty(jd_base: str):
    async def body(adapter: JDAdapter):
        adapter.ORDERS_URL = f"{jd_base}/order_nolabel.html"
        data = await adapter.read_orders()
        assert data["order_ids"] == []

    _run(jd_base, body)


# --------------------------------------------------------------------------
# AC4.10: revision
# --------------------------------------------------------------------------


def test_ac410_revision_stable_then_changes_with_elements(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/revision.html")
        first = await adapter.observe()
        second = await adapter.observe()
        assert HEX16.match(first.revision), first.revision
        assert first.revision == second.revision
        await adapter.page.evaluate("window.addBtn()")
        third = await adapter.observe()
        assert HEX16.match(third.revision)
        assert third.revision != first.revision

    _run(jd_base, body)


# --------------------------------------------------------------------------
# AC4.11 / AC4.12: dry-run execute interception
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "danger",
    [
        "https://trade.jd.com/shopping/order/submitOrder.action",
        "https://pay.jd.com/x",
    ],
)
def test_ac411_dry_run_goto_blocks_dangerous_urls(jd_base: str, danger: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/checkout.html")
        url_before = adapter.page.url
        result = await adapter.execute(Action("goto", {"url": danger}))
        assert result.ok is False
        assert result.error
        assert adapter.page.url == url_before

    _run(jd_base, body)


def test_ac411_dry_run_goto_allows_safe_url(jd_base: str):
    async def body(adapter: JDAdapter):
        target = f"{jd_base}/cart.html"
        result = await adapter.execute(Action("goto", {"url": target}))
        assert result.ok is True
        assert adapter.page.url == target

    _run(jd_base, body)


@pytest.mark.parametrize(
    "selector,click_id",
    [("#submit1", "submit1"), ("#pay", "pay"), ("#icon", "icon")],
)
def test_ac412_dry_run_click_blocks_dangerous_elements(jd_base: str, selector: str, click_id: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/checkout.html")
        await adapter.observe()  # tags elements with data-eid
        eid = await _eid(adapter, selector)
        result = await adapter.execute(Action("click", {"element": eid}))
        assert result.ok is False
        assert await _clicks(adapter) == {}, click_id

    _run(jd_base, body)


def test_ac412_dry_run_click_blocks_dangerous_input_value(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/dangerous_value.html")
        await adapter.observe()
        eid = await _eid(adapter, "#buy-now")
        result = await adapter.execute(Action("click", {"element": eid}))
        assert result.ok is False
        assert await _clicks(adapter) == {}

    _run(jd_base, body)


def test_ac412_dry_run_click_allows_safe_element(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/dangerous_value.html")
        await adapter.observe()
        eid = await _eid(adapter, "#safe")
        result = await adapter.execute(Action("click", {"element": eid}))
        assert result.ok is True
        assert await _clicks(adapter) == {"safe": 1}

    _run(jd_base, body)


# --------------------------------------------------------------------------
# AC4.13: open_checkout
# --------------------------------------------------------------------------


def test_ac413_open_checkout_clicks_only_main_area_button(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/cart.html")
        data = await adapter.open_checkout()
        assert isinstance(data, dict)
        clicks = await _clicks(adapter)
        assert clicks.get("checkout-main") == 1
        assert clicks.get("checkout-rec", 0) == 0
        assert clicks == {"checkout-main": 1}

    _run(jd_base, body)


def test_ac413_open_checkout_with_two_main_buttons_fails_zero_action(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/cart_dup_checkout.html")
        with pytest.raises(RuntimeError):
            await adapter.open_checkout()
        assert all(v == 0 for v in (await _clicks(adapter)).values())

    _run(jd_base, body)


# --------------------------------------------------------------------------
# AC4.14: add_to_cart(quantity>1)
# --------------------------------------------------------------------------


def test_ac414_add_to_cart_quantity_navigates_to_cart_and_sets_sku_row(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/product.html")
        await adapter.add_to_cart(quantity=2)
        assert adapter.page.url == f"{jd_base}/cart_single.html"
        # sessionStorage-backed counters survive the same-origin navigation.
        assert await _clicks(adapter) == {"InitCartUrl": 1}
        values = await _inputs(adapter)
        assert values["qty-B"] == "2"
        assert values["key"] == ""

    _run(jd_base, body)


def test_ac414_add_to_cart_quantity_without_sku_fails_before_click(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/product_nosku.html")
        url_before = adapter.page.url
        with pytest.raises(RuntimeError):
            await adapter.add_to_cart(quantity=2)
        assert all(v == 0 for v in (await _clicks(adapter)).values())
        assert adapter.page.url == url_before

    _run(jd_base, body)


def test_ac414_add_to_cart_quantity_takes_sku_from_item_url(jd_base: str):
    async def body(adapter: JDAdapter):
        adapter.CART_URL = f"{jd_base}/cart_sku_url.html"
        # item.jd.com is a different origin from the cart fixture, so the
        # click is recorded on the Python side through an exposed function.
        html = (FIXTURE_DIR / "product_nosku.html").read_text(encoding="utf-8")
        html = html.replace(
            "</body>",
            "<script>document.addEventListener('click', function (e) {"
            " if (window.__rec) { window.__rec(e.target.id); } }, true);"
            "</script></body>",
        )
        recorded: list = []
        await adapter.page.expose_function("__rec", lambda ident: recorded.append(ident))

        async def _fulfill(route: Any) -> None:
            await route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)

        await adapter.page.route("https://item.jd.com/**", _fulfill)
        await adapter.goto("https://item.jd.com/100001.html")
        await adapter.add_to_cart(quantity=3)
        assert adapter.page.url == f"{jd_base}/cart_sku_url.html"
        assert (await _inputs(adapter))["qty-100001"] == "3"
        assert recorded == ["add-main"]

    _run(jd_base, body)


# --------------------------------------------------------------------------
# Boundaries
# --------------------------------------------------------------------------


def test_boundary_single_row_cart_set_quantity_without_sku(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/cart_single.html")
        await adapter.set_cart_quantity(3)
        values = await _inputs(adapter)
        assert values["qty-B"] == "3"
        assert values["key"] == ""

    _run(jd_base, body)


def test_boundary_single_row_cart_remove_without_sku(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/cart_single.html")
        await adapter.remove_from_cart()
        assert await _clicks(adapter) == {"del-B": 1}

    _run(jd_base, body)


def test_boundary_unknown_sku_fails_zero_action(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/cart.html")
        before = await _inputs(adapter)
        with pytest.raises(RuntimeError):
            await adapter.set_cart_quantity(2, sku="Z")
        with pytest.raises(RuntimeError):
            await adapter.remove_from_cart(sku="Z")
        assert await _inputs(adapter) == before
        assert all(v == 0 for v in (await _clicks(adapter)).values())

    _run(jd_base, body)


def test_boundary_recommendation_sku_is_not_a_cart_row(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/cart.html")
        before = await _inputs(adapter)
        with pytest.raises(RuntimeError):
            await adapter.set_cart_quantity(5, sku="R")
        with pytest.raises(RuntimeError):
            await adapter.remove_from_cart(sku="R")
        assert (await _inputs(adapter))["qty-R"] == "1"
        assert await _inputs(adapter) == before
        assert all(v == 0 for v in (await _clicks(adapter)).values())

    _run(jd_base, body)


def test_boundary_add_to_cart_quantity_one_does_not_open_cart(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/product.html")
        url_before = adapter.page.url
        await adapter.add_to_cart(quantity=1)
        assert adapter.page.url == url_before
        assert await _clicks(adapter) == {"InitCartUrl": 1}

    _run(jd_base, body)


def test_boundary_submit_order_still_permission_error():
    async def go():
        adapter = JDAdapter(
            mode="ephemeral",
            headless=True,
            min_action_interval=0,
            allow_submit=False,
        )
        with pytest.raises(PermissionError):
            await adapter.submit_order()

    asyncio.run(go())


# --------------------------------------------------------------------------
# Review round 1: hidden accessible names, link / form targets, network guard
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://pcashier.jd.com/cashier/index.action",
        "https://m.pay.jd.com/x",
        "https://sub.cashier.jd.com/x",
        "https://trade.jd.com/shopping/order/%73ubmitOrder.action",
        "https://x.trade.jd.com/shopping/order/submitOrder.action",
    ],
)
def test_is_dangerous_url_subdomains_and_encoded_paths(url: str):
    from step_rl.edge.adapters.jd import is_dangerous_url

    assert is_dangerous_url(url) is True


async def _click_by_selector(adapter: JDAdapter, selector: str):
    await adapter.page.eval_on_selector(selector, "el => el.setAttribute('data-eid', 'probe')")
    return await adapter.execute(Action("click", {"element": "probe"}))


@pytest.mark.parametrize(
    "selector",
    ["#labelledby", "#img-alt", "#input-image", "#pay-link", "#pcashier-link", "#form-btn"],
)
def test_review_dry_run_click_blocks_hidden_names_and_targets(jd_base: str, selector: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/click_guard.html")
        url_before = adapter.page.url
        result = await _click_by_selector(adapter, selector)
        assert result.ok is False, selector
        assert result.error
        assert await _clicks(adapter) == {}
        assert adapter.page.url == url_before

    _run(jd_base, body)


def test_review_dry_run_click_allows_safe_button_on_guard_page(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/click_guard.html")
        result = await _click_by_selector(adapter, "#safe")
        assert result.ok is True
        assert await _clicks(adapter) == {"safe": 1}

    _run(jd_base, body)


async def _guard_with_recorder(adapter: JDAdapter, reached: list) -> None:
    """Route order for guard tests: recorder underneath, the real guard on top.

    The hermetic page-level abort is dropped (page routes would pre-empt the
    context guard); the context recorder fulfils every *.jd.com request, so
    nothing reaches real JD and anything recorded got past the guard.
    """

    from step_rl.edge.adapters.jd import is_dangerous_url

    async def record(route: Any) -> None:
        reached.append((route.request.method, route.request.url))
        await route.fulfill(status=200, content_type="text/html", body="<p>reached</p>")

    context = adapter.page.context
    await adapter.page.unroute_all()
    await context.unroute(is_dangerous_url, adapter._block_dangerous)
    await context.route(re.compile(r"https?://[^/]*\.jd\.com/.*"), record)
    await context.route(is_dangerous_url, adapter._block_dangerous)


def test_review_network_guard_cancels_dangerous_navigation(jd_base: str):
    """A raw page click (bypassing execute) to a pay host never leaves the page."""

    reached: list = []

    async def body(adapter: JDAdapter):
        await _guard_with_recorder(adapter, reached)
        await adapter.goto(f"{jd_base}/click_guard.html")
        guard_page = adapter.page.url
        await adapter.page.click("#nav-pay")
        await asyncio.sleep(0.5)
        assert reached == []
        assert adapter.page.url == guard_page
        await adapter.page.click("#nav-item")
        await adapter.page.wait_for_url("https://item.jd.com/**")
        assert reached == [("GET", "https://item.jd.com/100001.html")]

    _run(jd_base, body)


def test_review_network_guard_covers_script_popups(jd_base: str):
    reached: list = []

    async def body(adapter: JDAdapter):
        await _guard_with_recorder(adapter, reached)
        await adapter.goto(f"{jd_base}/click_guard.html")
        context = adapter.page.context
        async with adapter.page.expect_popup() as info:
            await adapter.page.evaluate("window.open('https://item.jd.com/100001.html')")
        safe_popup = await info.value
        assert safe_popup in adapter._owned_pages
        pages_before = len(context.pages)
        # A 204 on the pop-up's first navigation means no window is created.
        await adapter.page.evaluate("window.open('https://pay.jd.com/popup-test')")
        await asyncio.sleep(1.0)
        assert len(context.pages) == pages_before
        assert all("pay.jd.com" not in page.url for page in context.pages)
        assert reached == [("GET", "https://item.jd.com/100001.html")]

    _run(jd_base, body)


def test_review_network_guard_blocks_background_submit_but_not_reads(jd_base: str):
    reached: list = []
    submit = "https://trade.jd.com/shopping/order/submitOrder.action"
    read = "https://trade.jd.com/shopping/dynamic/payAndShip/getAdditShipment.action"

    async def body(adapter: JDAdapter):
        await _guard_with_recorder(adapter, reached)
        await adapter.goto(f"{jd_base}/click_guard.html")
        outcome = await adapter.page.evaluate(
            """async ([submit, read]) => {
                const r = {};
                try { await fetch(submit, {method: 'POST', mode: 'no-cors', body: 'x'}); r.submit = 'sent'; }
                catch (e) { r.submit = 'blocked'; }
                try { await fetch(read, {mode: 'no-cors'}); r.read = 'sent'; }
                catch (e) { r.read = 'blocked'; }
                return r;
            }""",
            [submit, read],
        )
        assert outcome == {"submit": "blocked", "read": "sent"}
        assert reached == [("GET", read)]

    _run(jd_base, body)


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://trade.jd.com/shopping/order/submitOrder.action", True),
        ("https://trade.jd.com/shopping/order/%73ubmitOrder.action", True),
        ("https://pcashier.jd.com/cashier/index.action", True),
        ("https://trade.jd.com/shopping/dynamic/payAndShip/getAdditShipment.action", False),
        ("https://trade.jd.com/shopping/order/getOrderInfo.action", False),
        ("https://cart.jd.com/cart.action", False),
    ],
)
def test_is_submit_request(url: str, expected: bool):
    from step_rl.edge.adapters.jd import is_submit_request

    assert is_submit_request(url) is expected


def _fake_open_session(registered: list, events: list):
    class _Context:
        async def route(self, matcher, handler):
            registered.append((matcher, handler))

    class _Page:
        def on(self, event, handler):
            events.append(event)

    async def fake_open(self, *, storage_state=None):
        self.page = _Page()
        self._context = _Context()

    return fake_open


def test_review_open_session_installs_guard_only_in_dry_run(monkeypatch):
    from step_rl.edge.adapters import jd as jd_mod

    registered: list = []
    events: list = []
    monkeypatch.setattr(jd_mod.BrowserSession, "open_session", _fake_open_session(registered, events))
    for allow_submit, expected in ((False, 1), (True, 0)):
        registered.clear()
        events.clear()
        adapter = JDAdapter(mode="ephemeral", min_action_interval=0, allow_submit=allow_submit)
        asyncio.run(adapter.open_session())
        assert len(registered) == expected
        assert events == (["popup"] if expected else [])
        assert adapter._guard_installed is bool(expected)
        if expected:
            assert registered[0][0] is jd_mod.is_dangerous_url


def test_review_close_removes_guard_from_context(monkeypatch):
    from step_rl.edge.adapters import jd as jd_mod

    removed: list = []

    class _Context:
        async def unroute(self, matcher, handler):
            removed.append((matcher, handler))

    async def fake_close(self):
        self._context = None

    monkeypatch.setattr(jd_mod.BrowserSession, "close", fake_close)
    adapter = JDAdapter(mode="cdp", min_action_interval=0, allow_cdp=True)
    adapter._context = _Context()
    adapter._guard_installed = True
    asyncio.run(adapter.close())
    assert removed == [(jd_mod.is_dangerous_url, adapter._block_dangerous)]
    assert adapter._guard_installed is False


class _Req:
    def __init__(self, *, nav=True, method="GET", url="https://pay.jd.com/x", page=None):
        self._nav = nav
        self.method = method
        self.url = url
        self._page = page

    def is_navigation_request(self) -> bool:
        return self._nav

    @property
    def frame(self):
        if self._page is None:
            raise RuntimeError("service worker request has no frame")

        class _Frame:
            page = self._page

        return _Frame()


class _FakePage:
    def __init__(self, opener=None):
        self._opener = opener

    async def opener(self):
        return self._opener


class _Route:
    def __init__(self, request, calls):
        self.request = request
        self._calls = calls

    async def fulfill(self, status=None, body=None):
        self._calls.append(("fulfill", status))

    async def abort(self, code=None):
        self._calls.append(("abort", code))

    async def fallback(self):
        self._calls.append(("fallback", None))


def test_review_block_dangerous_decisions():
    adapter = JDAdapter(mode="ephemeral", min_action_interval=0)
    calls: list = []
    submit = "https://trade.jd.com/shopping/order/submitOrder.action"
    cases = [
        _Req(nav=True),
        _Req(nav=False, method="POST", url=submit),
        _Req(nav=False, method="GET", url=submit),
        _Req(nav=False, method="POST", url="https://trade.jd.com/x/payAndShip"),
    ]
    for request in cases:
        asyncio.run(adapter._block_dangerous(_Route(request, calls)))
    assert calls == [
        ("fulfill", 204),
        ("abort", "blockedbyclient"),
        ("fallback", None),
        ("fallback", None),
    ]


def test_review_cdp_guard_only_acts_on_own_pages():
    adapter = JDAdapter(mode="cdp", min_action_interval=0, allow_cdp=True)
    own = _FakePage()
    adapter.page = own
    adapter._owned_pages = [own]
    popup = _FakePage(opener=own)
    user_tab = _FakePage()
    user_popup = _FakePage(opener=user_tab)
    calls: list = []
    for page in (own, popup, user_tab, user_popup, None):
        asyncio.run(adapter._block_dangerous(_Route(_Req(page=page), calls)))
    assert calls == [
        ("fulfill", 204),
        ("fulfill", 204),
        ("fallback", None),
        ("fallback", None),
        ("fallback", None),
    ]


# --------------------------------------------------------------------------
# Navigation retry for page scripts (_evaluate_with_retry)
# --------------------------------------------------------------------------


class _FlakyPage:
    def __init__(self, errors, result=None):
        self._errors = list(errors)
        self._result = result
        self.evaluations = 0
        self.waits = 0

    async def evaluate(self, script, arg=None):
        self.evaluations += 1
        if self._errors:
            raise self._errors.pop(0)
        return self._result

    async def wait_for_load_state(self, state, timeout=None):
        self.waits += 1
        raise TimeoutError("still loading")


@pytest.fixture
def no_retry_sleep(monkeypatch):
    from step_rl.edge.adapters import jd as jd_mod

    async def instant(_seconds):
        return None

    monkeypatch.setattr(jd_mod.asyncio, "sleep", instant)


def test_retry_recovers_after_context_destroyed(no_retry_sleep):
    adapter = JDAdapter(mode="ephemeral", min_action_interval=0)
    adapter.page = _FlakyPage(
        [RuntimeError("Execution context was destroyed, most likely because of a navigation")],
        result={"count": 1, "sku": "B"},
    )
    result = asyncio.run(adapter._locate("add"))
    assert result == {"count": 1, "sku": "B"}
    assert adapter.page.evaluations == 2
    assert adapter.page.waits == 1


def test_retry_non_navigation_error_raises_immediately(no_retry_sleep):
    adapter = JDAdapter(mode="ephemeral", min_action_interval=0)
    adapter.page = _FlakyPage([ValueError("syntax error in script")])
    with pytest.raises(ValueError):
        asyncio.run(adapter._locate("add"))
    assert adapter.page.evaluations == 1


def test_retry_gives_up_after_four_navigation_failures(no_retry_sleep):
    adapter = JDAdapter(mode="ephemeral", min_action_interval=0)
    adapter.page = _FlakyPage([RuntimeError("navigation interrupted")] * 4)
    with pytest.raises(RuntimeError, match="after navigation retries"):
        asyncio.run(adapter._locate("add"))
    assert adapter.page.evaluations == 4


# --------------------------------------------------------------------------
# Review round 1: design §6.5 boundaries
# --------------------------------------------------------------------------


def test_boundary_quantity_below_one_is_clamped_to_one(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/cart_single.html")
        await adapter.set_cart_quantity(3)
        assert (await _inputs(adapter))["qty-B"] == "3"
        await adapter.set_cart_quantity(0)
        assert (await _inputs(adapter))["qty-B"] == "1"
        await adapter.set_cart_quantity(-5)
        assert (await _inputs(adapter))["qty-B"] == "1"

    _run(jd_base, body)


@pytest.mark.parametrize("sku", ["N", "T"])
def test_boundary_row_without_exactly_one_quantity_input_fails_zero_action(
    jd_base: str, sku: str
):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/cart_edge.html")
        before = await _inputs(adapter)
        with pytest.raises(RuntimeError, match="no action taken"):
            await adapter.set_cart_quantity(4, sku=sku)
        assert await _inputs(adapter) == before
        assert await _clicks(adapter) == {}

    _run(jd_base, body)


def test_boundary_in_row_bulk_delete_controls_are_excluded(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/cart_edge.html")
        await adapter.remove_from_cart(sku="C")
        assert await _clicks(adapter) == {"del-C": 1}

    _run(jd_base, body)


def test_boundary_total_region_with_several_amounts_takes_first(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/checkout_multi_amount.html")
        obs = await adapter.observe()
        assert obs.signals["amount"] == 128.0

    _run(jd_base, body)


def test_boundary_add_quantity_uses_main_buy_area_sku(jd_base: str):
    async def body(adapter: JDAdapter):
        adapter.CART_URL = f"{jd_base}/cart_area_sku.html"
        await adapter.goto(f"{jd_base}/product_area_sku.html")
        await adapter.add_to_cart(quantity=2)
        assert adapter.page.url == f"{jd_base}/cart_area_sku.html"
        assert await _clicks(adapter) == {"add-area": 1}
        assert (await _inputs(adapter))["qty-200002"] == "2"

    _run(jd_base, body)


def test_review_signal_failure_is_unknown_not_no_submit(jd_base: str, monkeypatch):
    from step_rl.edge.adapters import jd as jd_mod

    monkeypatch.setattr(jd_mod, "_JD_SIGNALS_JS", "() => { throw new Error('boom'); }")

    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/checkout.html")
        obs = await adapter.observe()
        assert obs.signals["has_submit"] is None
        assert "boom" in obs.signals["signals_error"]
        verdict = await adapter.verify_checkout_dryrun()
        assert verdict.predicates["no_submit"] is False

    _run(jd_base, body)


def test_review_direct_goto_to_dangerous_url_raises_in_dry_run(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/checkout.html")
        url_before = adapter.page.url
        with pytest.raises(PermissionError):
            await adapter.goto("https://pcashier.jd.com/cashier/index.action")
        assert adapter.page.url == url_before

    _run(jd_base, body)


def test_review_execute_missing_element_and_unsupported_action(jd_base: str):
    async def body(adapter: JDAdapter):
        await adapter.goto(f"{jd_base}/checkout.html")
        missing = await adapter.execute(Action("click", {"element": "no-such-eid"}))
        assert missing.ok is False and "not found" in missing.error
        unsupported = await adapter.execute(Action("type", {"text": "x"}))
        assert unsupported.ok is False and "unsupported" in unsupported.error
        assert await _clicks(adapter) == {}

    _run(jd_base, body)


def test_review_verify_checkout_amount_above_cap_fails(jd_base: str):
    async def body(adapter: JDAdapter):
        adapter.max_amount = 100.0
        await adapter.goto(f"{jd_base}/checkout.html")
        verdict = await adapter.verify_checkout_dryrun()
        assert verdict.evidence["amount"] == 128.0
        assert verdict.success is False
        assert verdict.predicates["within_amount_cap"] is False
        assert verdict.predicates["no_submit"] is False

    _run(jd_base, body)
