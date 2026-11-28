"""Record the verified-transaction demo from real runs on the ServiceDesk.

    python scripts/showcase/make_txn_demo.py     # -> docs/assets/txn-shell.gif

Every screenshot is a real headless-Edge capture and every caption is printed
from the ``TxnResult`` the shell returned - nothing is typed in by hand.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from make_assets import ROOT, font, save_gif, save_jpg  # noqa: E402

from step_rl.refsys.servicedesk import DeskStore, ServiceDeskServer  # noqa: E402
from step_rl.refsys.servicedesk_agent import (  # noqa: E402
    DeskCompensator,
    DeskExecutor,
    DeskTask,
    judge,
    snapshot_reader,
)
from step_rl.txn import Outcome, Settle, TxnResult, run_transaction  # noqa: E402

W, H, BAR = 1280, 720, 64
SHOT_W = 760
INK, MUTED, PANEL, LINE = (17, 24, 39), (100, 116, 139), (248, 250, 252), (226, 232, 240)
OUTCOME_COLOR = {
    Outcome.COMMITTED: (22, 163, 74), Outcome.COMPENSATED: (37, 99, 235),
    Outcome.REFUSED: (202, 138, 4), Outcome.NO_EFFECT: (100, 116, 139), Outcome.ESCALATED: (220, 38, 38),
}
OUTCOME_ZH = {
    Outcome.COMMITTED: "已提交", Outcome.COMPENSATED: "已补偿（回到原状）", Outcome.REFUSED: "拒绝执行（零动作）",
    Outcome.NO_EFFECT: "无效果", Outcome.ESCALATED: "升级给人",
}


@dataclass
class Scenario:
    title: str
    task: DeskTask
    setup: Callable[[DeskStore], None]
    attempts: int = 1


@dataclass
class Shot:
    label: str
    image: Image.Image


@dataclass
class Run:
    scenario: Scenario
    result: TxnResult
    final: str
    shots: List[Shot] = field(default_factory=list)
    compensations: List[str] = field(default_factory=list)


def _faults(*names: str) -> Callable[[DeskStore], None]:
    def setup(store: DeskStore) -> None:
        store.faults = set(names)
    return setup


def _drift(store: DeskStore) -> None:
    store.drift = True


def _twin(store: DeskStore) -> None:
    store.seed_twin("T-101")


SCENARIOS = [
    Scenario("改版后多了一个按钮", DeskTask("assign", "VPN 无法连接", "T-101", assignee="李娜"), _drift),
    Scenario("提示成功，其实没写进去", DeskTask("reprioritize", "打印机卡纸", "T-102", priority="P2"),
             _faults("lost_write"), attempts=2),
    Scenario("两张同名工单", DeskTask("resolve", "VPN 无法连接", "T-101"), _twin),
    Scenario("表单悄悄改了隐藏字段", DeskTask("assign", "报销系统登录失败", "T-104", assignee="陈静"),
             _faults("collateral")),
]


async def _shot(page, label: str, shots: List[Shot]) -> None:
    png = await page.screenshot()
    shots.append(Shot(label, Image.open(BytesIO(png)).convert("RGB")))


async def record(channel: Optional[str]) -> List[Run]:
    from playwright.async_api import async_playwright

    runs: List[Run] = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel=channel, headless=True)
        page = await browser.new_page(viewport={"width": 1100, "height": 760})
        page.set_default_timeout(5000)
        with ServiceDeskServer() as server:
            for scenario in SCENARIOS:
                store = server.store
                store.reset()
                scenario.setup(store)
                initial = store.state()
                shots: List[Shot] = []
                await page.goto(server.base_url + "/")
                await _shot(page, "开始前：工单列表", shots)
                inner = DeskExecutor(page, server.base_url, scenario.task)
                comp = DeskCompensator(page, server.base_url)

                async def executor(bindings, inner=inner, shots=shots):
                    claim = await inner(bindings)
                    await _shot(page, f"执行者自述：{'成功' if claim.success else '失败'}（{claim.detail}）", shots)
                    return claim

                async def compensator(delta, before, comp=comp, shots=shots):
                    await comp(delta, before)
                    await _shot(page, "补偿后：按记录主键逐项回退", shots)

                result = await run_transaction(
                    scenario.task.contract(), executor, snapshot_reader(server.base_url),
                    compensator=compensator, settle=Settle(timeout=1.5, interval=0.1),
                    max_attempts=scenario.attempts,
                )
                store.flush()
                runs.append(Run(scenario, result, judge(initial, store.state(), scenario.task), shots, comp.log))
        await browser.close()
    return runs


# -- composition -------------------------------------------------------------------------

def _wrap(draw: ImageDraw.ImageDraw, text: str, size: int, width: int) -> List[str]:
    f = font("cjk", size)
    lines, line = [], ""
    for ch in text:
        if ch == "\n" or draw.textlength(line + ch, font=f) > width:
            lines.append(line)
            line = "" if ch == "\n" else ch
        else:
            line += ch
    if line:
        lines.append(line)
    return lines


def _violations(result: TxnResult, attempt: int) -> List[str]:
    rows = []
    for v in result.attempts[attempt].violations:
        kind = {"missing": "未达成", "collateral": "副作用", "duplicate": "重复"}.get(v["kind"], v["kind"])
        rows.append(f"× {kind} {v['collection']}/{v['pk']}：{v['detail']}")
    return rows or ["√ 契约满足，且没有任何其他变化"]


def frame(index: int, total: int, run: Run, shot: Optional[Shot], panel: List[Tuple[str, Tuple[int, int, int], int]],
          badge: Optional[Outcome] = None) -> Image.Image:
    canvas = Image.new("RGB", (W, H), PANEL)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle([0, 0, W, BAR], fill=(255, 255, 255))
    draw.text((24, 10), f"{index}/{total}  {run.scenario.title}", font=font("cjk", 23), fill=INK)
    draw.text((24, 39), run.result.intent, font=font("cjk", 15), fill=MUTED)
    draw.line([0, BAR, W, BAR], fill=LINE)
    if shot is not None:
        img = shot.image.resize((SHOT_W, round(shot.image.height * SHOT_W / shot.image.width)),
                                Image.Resampling.LANCZOS)
        img = img.crop((0, 0, SHOT_W, min(img.height, H - BAR - 64)))
        canvas.paste(img, (16, BAR + 16))
        draw.rectangle([16, BAR + 16, 16 + SHOT_W, BAR + 16 + img.height], outline=LINE)
        draw.text((20, BAR + 24 + img.height), shot.label[:60], font=font("cjk", 15), fill=MUTED)
    x, y, width = SHOT_W + 40, BAR + 20, W - SHOT_W - 60
    for text, color, size in panel:
        for line in _wrap(draw, text, size, width):
            draw.text((x, y), line, font=font("cjk", size), fill=color)
            y += size + 8
        y += 6
    if badge is not None:
        color = OUTCOME_COLOR[badge]
        draw.rounded_rectangle([x, H - 120, W - 24, H - 40], 14, fill=color)
        draw.text((x + 20, H - 108), badge.value.upper(), font=font("mono", 26), fill=(255, 255, 255))
        draw.text((x + 20, H - 74), OUTCOME_ZH[badge] + f" · 裁判：{run.final}", font=font("cjk", 18),
                  fill=(255, 255, 255))
    return canvas


def compose(runs: List[Run]) -> Tuple[List[Image.Image], List[int]]:
    frames, durations = [], []
    for n, run in enumerate(runs, 1):
        result = run.result
        before = run.shots[0]
        require = f"前置：标题「{run.scenario.task.title}」在后端恰好 1 条"
        effect = "效果：" + "; ".join(
            f"{k}={v}" for k, v in (run.scenario.task.changes() or {"新增备注": run.scenario.task.text}).items())
        intro = [("可验证事务", INK, 22), (require, INK, 16), (effect, INK, 16),
                 ("帧条件：除此之外，任何数据都不许变", INK, 16)]
        frames.append(frame(n, len(runs), run, before, intro))
        durations.append(2600)

        if result.outcome is Outcome.REFUSED:
            detail = result.refusal[0]["detail"] if result.refusal else ""
            panel = intro + [("× 前置条件不成立：" + detail, (202, 138, 4), 17),
                             ("意图有歧义 → 不猜，执行者一次都没被调用", INK, 17)]
            frames.append(frame(n, len(runs), run, before, panel, badge=result.outcome))
            durations.append(3600)
            continue

        shots = iter(run.shots[1:])
        for i, attempt in enumerate(result.attempts):
            shot = next(shots, None)
            claim = "成功" if attempt.claim.success else "失败"
            panel = [(f"第 {i + 1} 次执行", INK, 22), (f"执行者自述：{claim}（{attempt.claim.detail}）", MUTED, 16),
                     ("后端真实差分 → 契约裁决：", INK, 17)]
            panel += [(row, (220, 38, 38) if row.startswith("×") else (22, 163, 74), 15)
                      for row in _violations(result, i)]
            if attempt.verdict_ok and attempt.polls > 1:
                panel.append((f"等待落库：轮询 {attempt.polls} 次", MUTED, 14))
            frames.append(frame(n, len(runs), run, shot, panel))
            durations.append(3400)
            if attempt.compensated is not None:
                shot = next(shots, None)
                lines = [("补偿（按记录主键锚定，候选≠1 就拒绝）", INK, 20)]
                lines += [(f"• {step}", INK, 16) for step in run.compensations] or [("• 无可用界面操作", INK, 16)]
                if attempt.compensated:
                    lines.append(("√ 补偿后与开始前差分为空", (22, 163, 74), 17))
                else:
                    residual = [f"{col}/{pk} {name}: {old} → {new}"
                                for col, rows in (attempt.residual.get("updated") or {}).items()
                                for pk, fields in rows.items() for name, (old, new) in fields.items()]
                    lines.append(("× 仍有残留：" + ("; ".join(residual) or str(attempt.residual)),
                                  (220, 38, 38), 16))
                    lines.append(("界面没有能改回的控件 → 交给人，而不是假装成功", INK, 16))
                frames.append(frame(n, len(runs), run, shot, lines))
                durations.append(3400)
        last = run.shots[-1]
        summary = [("结局", INK, 22),
                   (f"执行者说：{'成功' if result.claimed_success else '失败'}", MUTED, 17),
                   (f"事务层说：{OUTCOME_ZH[result.outcome]}", INK, 17)]
        if result.claim_mismatch:
            summary.append(("! 自述与事实不符（claim_mismatch）", (220, 38, 38), 16))
        frames.append(frame(n, len(runs), run, last, summary, badge=result.outcome))
        durations.append(3600)
    return frames, durations


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "assets" / "txn-shell.gif")
    ap.add_argument("--channel", default="msedge")
    args = ap.parse_args()
    runs = asyncio.run(record(None if args.channel == "chromium" else args.channel))
    for run in runs:
        print(f"  {run.scenario.title:<14} → {run.result.outcome.value:<12} oracle={run.final} "
              f"attempts={len(run.result.attempts)} mismatch={run.result.claim_mismatch}")
    frames, durations = compose(runs)
    save_gif(frames, durations, args.out, colors=128)
    still = next(f for f, r in zip(frames, durations) if r == 3400)
    save_jpg(still, args.out.with_name("txn-shell-verdict.jpg"))


if __name__ == "__main__":
    main()
