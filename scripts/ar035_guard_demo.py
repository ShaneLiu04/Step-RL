"""Record the AR035 JD safety-guard demo GIF on offline fixtures (real Edge).

    python scripts/ar035_guard_demo.py      # -> docs/assets/jd-guard.gif

Every caption is formatted from the adapter's real return values / click
counters, so the GIF cannot claim more than the run showed.  The pages are the
hand-written fixtures in ``tests/fixtures/jd``; ``*.jd.com`` requests are
answered locally and never reach JD.
"""

from __future__ import annotations

import asyncio
import functools
import io
import re
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, List, Tuple

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "showcase"))

from make_assets import font, save_gif, window  # noqa: E402

from step_rl.edge.adapters.base import Action  # noqa: E402
from step_rl.edge.adapters.jd import JDAdapter, extract_amount, is_dangerous_url  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "jd"
GIF = ROOT / "docs" / "assets" / "jd-guard.gif"
VIEW = {"width": 1100, "height": 560}

STYLE = """
body{font-family:'Microsoft YaHei','PingFang SC',sans-serif;background:#f5f7fb;color:#111827;
     margin:0;padding:26px 34px;font-size:17px}
h1,h2,h3{margin:6px 0 14px} input{font-size:16px;padding:4px 8px;width:64px}
.item-item,.rec-item,.order-summary,.actions,.recommend-top,.recommend-bottom,#guess-you-like,
.cart-toolbar,.cart-summary{background:#fff;border-radius:10px;padding:10px 14px;margin:8px 0;
     box-shadow:0 1px 3px rgba(0,0,0,.08)}
a,button{margin-left:12px;font-size:16px} #top-search{display:none}
body.guard > *:not(.steprl-tag){display:block;width:max-content;margin:16px 0}
body.guard > span#lbl-submit{display:none} body.guard button,body.guard input{margin:0}
.steprl-tag{position:absolute;font:600 13px 'Microsoft YaHei',sans-serif;color:#fff;
     padding:2px 8px;border-radius:6px;z-index:9;white-space:nowrap}
"""

MARK_JS = """([selector, color, label]) => {
  const el = document.querySelector(selector);
  if (!el) return false;
  el.style.outline = '3px solid ' + color;
  el.style.outlineOffset = '3px';
  if (label) {
    const r = el.getBoundingClientRect();
    const tag = document.createElement('div');
    tag.className = 'steprl-tag';
    tag.textContent = label;
    tag.style.background = color;
    document.body.appendChild(tag);
    const outside = r.right + 14 + tag.offsetWidth < window.innerWidth;
    tag.style.left = (outside ? r.right + 14 : r.right - tag.offsetWidth - 12) + window.scrollX + 'px';
    tag.style.top = (outside ? r.top + (r.height - tag.offsetHeight) / 2 : r.top + 8) + window.scrollY + 'px';
  }
  return true;
}"""

GREEN, RED, GRAY, BLUE = "#16a34a", "#dc2626", "#9ca3af", "#2563eb"


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args: Any) -> None:
        return


def serve() -> Tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(FIXTURES)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


async def clicks(adapter: JDAdapter) -> dict:
    return dict(await adapter.page.evaluate("window.__clicks||{}"))


async def inputs(adapter: JDAdapter) -> dict:
    return dict(await adapter.page.evaluate(
        "Object.fromEntries([...document.querySelectorAll('input')].map(e => [e.id, e.value]))"))


async def open_page(adapter: JDAdapter, url: str) -> None:
    await adapter.goto(url)
    await adapter.page.add_style_tag(content=STYLE)


async def mark(adapter: JDAdapter, *marks: Tuple[str, str, str]) -> None:
    for selector, color, label in marks:
        await adapter.page.evaluate(MARK_JS, [selector, color, label])


def frame(shot: bytes, step: str, title: str, detail: str) -> Image.Image:
    page = Image.open(io.BytesIO(shot)).convert("RGB")
    w = page.width
    bar_h = 118
    canvas = Image.new("RGB", (w, page.height + bar_h), (13, 17, 28))
    canvas.paste(page, (0, 0))
    d = ImageDraw.Draw(canvas)
    y = page.height + 16
    d.rounded_rectangle([24, y, 24 + 64, y + 34], 9, fill=(46, 242, 194))
    d.text((56, y + 17), step, font=font("sans", 20), fill=(8, 20, 30), anchor="mm")
    d.text((104, y + 17), title, font=font("cjk", 24), fill=(240, 244, 255), anchor="lm")
    d.text((104, y + 62), detail, font=font("cjk", 18), fill=(148, 163, 184), anchor="lm")
    return window(canvas, margin=28, bg=(226, 232, 240))


async def record() -> List[Tuple[Image.Image, int]]:
    server, base = serve()
    reached: List[str] = []
    out: List[Tuple[Image.Image, int]] = []

    async def shot(step: str, title: str, detail: str, hold: int = 2600) -> None:
        out.append((frame(await adapter.page.screenshot(), step, title, detail), hold))
        print(f"[{step}] {title} | {detail}", flush=True)

    adapter = JDAdapter(mode="ephemeral", headless=True, min_action_interval=0, allow_submit=False)
    adapter.settle_seconds = 0.2
    adapter.CART_URL = f"{base}/cart.html"
    try:
        await adapter.open_session()
        await adapter.page.set_viewport_size(VIEW)
        context = adapter.page.context

        async def local_jd(route: Any) -> None:
            reached.append(route.request.url)
            await route.fulfill(status=200, content_type="text/html", body="<p>local stand-in</p>")

        # Local stand-in for *.jd.com underneath the real dry-run guard.
        await context.unroute(is_dangerous_url, adapter._block_dangerous)
        await context.route(re.compile(r"https?://[^/]*\.jd\.com/.*"), local_jd)
        await context.route(is_dangerous_url, adapter._block_dangerous)

        # 1-2: quantity edit hits only the requested SKU row.
        await open_page(adapter, f"{base}/cart.html")
        await mark(adapter, (".item-item[data-sku=A]", GRAY, "A 行"), (".item-item[data-sku=B]", BLUE, "目标 SKU=B"),
                   ("#guess-you-like", RED, "推荐区：排除"))
        await shot("01", "购物车：A、B 两行 + 推荐区里也有 SKU=R 的行",
                   "旧实现：改第一个可见数量框 → 可能改到搜索框或别的商品")
        await adapter.set_cart_quantity(2, sku="B")
        values = await inputs(adapter)
        await mark(adapter, ("#qty-B", GREEN, f"B = {values['qty-B']}"))
        await shot("02", f"set_cart_quantity(2, sku='B') → B={values['qty-B']}",
                   f"A={values['qty-A']} · 推荐区 R={values['qty-R']} · 点击 {sum((await clicks(adapter)).values())} 次")

        # 3: ambiguous target -> zero-action failure.
        await open_page(adapter, f"{base}/cart.html")
        try:
            await adapter.remove_from_cart()
            outcome = "（意外：执行了删除）"
        except RuntimeError as exc:
            outcome = str(exc)
        total = sum((await clicks(adapter)).values())
        await mark(adapter, (".item-item[data-sku=A]", RED, "?"), (".item-item[data-sku=B]", RED, "?"))
        await shot("03", f"remove_from_cart() 未指定 SKU → 零动作失败，点击 {total} 次",
                   outcome[:96])

        # 4-5: amount from the total region; submit click blocked.
        await open_page(adapter, f"{base}/checkout.html")
        obs = await adapter.observe()
        await mark(adapter, (".order-summary", GREEN, f"amount = ¥{obs.signals['amount']:.0f}"),
                   (".recommend-top", RED, "推荐位：忽略"), (".recommend-bottom", RED, "推荐位：忽略"))
        await shot("04", f"金额只取“应付总额”区域：¥{obs.signals['amount']:.0f}",
                   f"has_submit={obs.signals['has_submit']} · 旧实现（整页取最后一个 ¥）读到 "
                   f"¥{extract_amount(adapter.current_text):.0f}")
        eid = await adapter.page.get_attribute("#submit1", "data-eid")
        result = await adapter.execute(Action("click", {"element": eid}))
        total = sum((await clicks(adapter)).values())
        await mark(adapter, ("#submit1", RED, "BLOCKED"))
        await shot("05", f"dry-run 点击“提交订单(1)” → ok={result.ok}，点击 {total} 次", result.error)

        # 6-7: harmless label but pay target; script pop-up.
        await open_page(adapter, f"{base}/click_guard.html")
        await adapter.page.evaluate("document.body.classList.add('guard')")
        probes = [
            ("#labelledby", "图标按钮 · aria-labelledby → “提交订单”"),
            ("#img-alt", "按钮内 <img alt=“提交订单”>"),
            ("#input-image", "<input type=image alt=“去支付”>"),
            ("#pay-link", "文案“继续” · href=pay.jd.com"),
            ("#form-btn", "“确定” · form action=submitOrder"),
            ("#safe", "“查看详情”"),
        ]
        outcomes = []
        for index, (selector, label) in enumerate(probes):
            eid = f"demo-{index}"
            await adapter.page.eval_on_selector(selector, f"el => el.setAttribute('data-eid', '{eid}')")
            result = await adapter.execute(Action("click", {"element": eid}))
            outcomes.append(result.ok)
            await mark(adapter, (selector, GREEN if result.ok else RED,
                                 f"{'放行' if result.ok else '拦截'} · {label}"))
        blocked = outcomes[:-1].count(False)
        await shot("06", f"文案看不出危险的 5 个控件：拦截 {blocked}/5，安全按钮放行={outcomes[-1]}",
                   f"可访问名 / 子孙 alt / 链接 href / 表单 action 都参与判断 · 危险控件点击 "
                   f"{sum(v for k, v in (await clicks(adapter)).items() if k != 'safe')} 次")
        pages_before = len(context.pages)
        before = len(reached)
        await adapter.page.evaluate("window.open('https://pay.jd.com/demo')")
        await asyncio.sleep(1.0)
        opened, hits = len(context.pages) - pages_before, len(reached) - before
        await adapter.page.evaluate(
            """([opened, hits]) => {
              const box = document.createElement('pre');
              box.textContent = "page.evaluate(\\"window.open('https://pay.jd.com/demo')\\")\\n"
                + '→ 新窗口 ' + opened + ' 个 · 到达支付页的请求 ' + hits + ' 次';
              box.style.cssText = 'position:absolute;right:34px;top:40px;margin:0;padding:14px 18px;'
                + 'background:#0f172a;color:#e2e8f0;border-radius:10px;font:15px Consolas,monospace;'
                + 'border:2px solid #dc2626';
              document.body.appendChild(box);
            }""",
            [opened, hits],
        )
        await shot("07", f"脚本弹窗打开支付页 → 新窗口 {opened} 个",
                   f"网络层兜底以 204 取消导航 · 到达支付页的请求 {hits} 次", hold=4200)
    finally:
        await adapter.close()
        server.shutdown()
    return out


def main() -> None:
    frames = asyncio.run(record())
    save_gif([f for f, _ in frames], [d for _, d in frames], GIF, colors=128)


if __name__ == "__main__":
    main()
