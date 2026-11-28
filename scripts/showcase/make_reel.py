"""Compose the README overview reel from the real showcase GIFs.

    python scripts/showcase/make_reel.py        # -> docs/assets/showcase-reel.gif

Every frame is sampled from an existing recording in docs/assets or docs/images
(Studio CDP captures, the JD guard demo, AR034 real-Edge frames, real CLI output);
this script only resizes them and adds a chapter bar.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Tuple

from PIL import Image, ImageDraw, ImageSequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_assets import ROOT, font, save_gif  # noqa: E402

WIDTH, HEIGHT, BAR = 1200, 750, 64
INK, MUTED, ACCENT, PANEL = (17, 24, 39), (107, 114, 128), (37, 99, 235), (248, 250, 252)

CHAPTERS: List[Tuple[str, str, str, int]] = [
    ("docs/assets/studio-order.gif", "购物车 → 订单事务", "满减生效 · 下单前人工确认 · 服务端订单验证 · 0 LLM", 4),
    ("docs/assets/studio-budget.gif", "自由指令 → 约束规划", "“预算 650 元，无线充电器 + 蓝牙耳机各一件”", 4),
    ("docs/assets/studio-layout-v3.gif", "布局自适应", "v3 DOM 无 id、数量步进器：编译技能按实时控件生成动作", 3),
    ("docs/images/ar034_demo.gif", "失败驱动自愈", "LLM 兜底一次 → Φ 确认 → 归纳技能 → 下次 0 LLM（24.5 s → 0.84 s）", 4),
    ("docs/assets/jd-guard.gif", "真实站点护栏", "按 SKU 唯一定位 · 零动作失败 · dry-run 点击 / 网络层拦截", 5),
    ("docs/assets/cli-step-rl.gif", "step-rl CLI", "doctor → run → eval：客户现场一条命令链", 4),
]


def frames_of(path: Path) -> List[Image.Image]:
    with Image.open(path) as gif:
        return [frame.convert("RGB") for frame in ImageSequence.Iterator(gif)]


def sample(frames: List[Image.Image], count: int) -> List[Image.Image]:
    if len(frames) <= count:
        return frames
    step = (len(frames) - 1) / (count - 1)
    return [frames[round(i * step)] for i in range(count)]


def fit(frame: Image.Image) -> Image.Image:
    scale = min(WIDTH / frame.width, HEIGHT / frame.height)
    resized = frame.resize((round(frame.width * scale), round(frame.height * scale)), Image.Resampling.LANCZOS)
    stage = Image.new("RGB", (WIDTH, HEIGHT), PANEL)
    stage.paste(resized, ((WIDTH - resized.width) // 2, (HEIGHT - resized.height) // 2))
    return stage


def chapter_bar(index: int, title: str, caption: str) -> Image.Image:
    bar = Image.new("RGB", (WIDTH, BAR), (255, 255, 255))
    draw = ImageDraw.Draw(bar)
    draw.text((24, 10), f"{index + 1}/{len(CHAPTERS)}  {title}", font=font("cjk", 22), fill=INK)
    draw.text((24, 38), caption, font=font("cjk", 15), fill=MUTED)
    for dot in range(len(CHAPTERS)):
        x = WIDTH - 24 - (len(CHAPTERS) - dot) * 22
        fill = ACCENT if dot == index else (209, 213, 219)
        draw.rounded_rectangle([x, 26, x + 14, 38], 6, fill=fill)
    draw.line([0, BAR - 1, WIDTH, BAR - 1], fill=(229, 231, 235), width=1)
    return bar


def build(out: Path) -> None:
    frames: List[Image.Image] = []
    durations: List[int] = []
    for index, (rel, title, caption, count) in enumerate(CHAPTERS):
        bar = chapter_bar(index, title, caption)
        for frame in sample(frames_of(ROOT / rel), count):
            canvas = Image.new("RGB", (WIDTH, HEIGHT + BAR), PANEL)
            canvas.paste(bar, (0, 0))
            canvas.paste(fit(frame), (0, BAR))
            frames.append(canvas)
            durations.append(1300)
    save_gif(frames, durations, out, colors=128)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "assets" / "showcase-reel.gif")
    build(ap.parse_args().out)


if __name__ == "__main__":
    main()
