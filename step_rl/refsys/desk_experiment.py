"""AR036 experiment: how much does each verification layer actually buy?

Four conditions run the *same* naive executor on the *same* paired tasks:

* A  trust the executor's own report (the toast);
* B  re-read state and check the intended field holds (effects only);
* C  verified transaction: backend-unique target, frame condition, compensation;
* D  C plus one retry after a clean rollback.

The oracle never uses the read API: it diffs the server's in-process store.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from step_rl.txn import AuditLog, Claim, Outcome, Settle, run_transaction
from step_rl.txn.stats import fmt_rate, wilson

from .servicedesk import FAULTS, DeskStore, ServiceDeskServer
from .servicedesk_agent import (
    CLEAN,
    CORRECT,
    CORRUPT,
    FORM_KINDS,
    KINDS,
    DeskCompensator,
    DeskExecutor,
    DeskTask,
    desired,
    judge,
    make_task,
    snapshot_reader,
)

CONDITIONS = {
    "A": "信任自述",
    "B": "只验效果",
    "C": "事务外壳",
    "D": "事务外壳 + 重试",
    "G": "全局帧条件（消融）",
}
SHELL_CONDITIONS = "CDG"
FAULT_KINDS: Dict[str, Sequence[str]] = {
    "none": KINDS,
    "lost_write": KINDS,
    "double_apply": ("comment",),
    "collateral": FORM_KINDS,
    "partial": ("assign_priority",),
    "duplicate_title": KINDS,
    "label_drift": FORM_KINDS,
    "slow_commit": KINDS,
    "concurrent_edit": KINDS,
}
FAULT_LABEL = {
    "none": "无故障",
    "lost_write": "丢写（提示成功但未落库）",
    "double_apply": "重复提交",
    "collateral": "隐藏字段被覆盖",
    "partial": "部分写入",
    "duplicate_title": "同名工单（意图多义）",
    "label_drift": "改版：多出「保存并关闭」",
    "slow_commit": "慢提交（0.8 秒后落库）",
    "concurrent_edit": "并发：同事同时改了另一张工单",
}


@dataclass
class Trial:
    condition: str
    fault: str
    index: int
    task: str
    kind: str
    claimed: bool
    reported: bool
    outcome: str
    escalated: bool
    final: str
    desired: str
    seconds: float
    attempts: int
    error: str = ""

    @property
    def goal_met(self) -> bool:
        return self.final == self.desired

    @property
    def false_success(self) -> bool:
        return self.reported and self.final != CORRECT

    @property
    def silent_corruption(self) -> bool:
        return self.final == CORRUPT and self.reported

    @property
    def residual_corruption(self) -> bool:
        return self.final == CORRUPT and not self.escalated


def prepare(store: DeskStore, fault: str, index: int) -> DeskTask:
    store.reset()
    task = make_task(store, random.Random(f"ar036:{fault}:{index}"), FAULT_KINDS[fault])
    if fault == "duplicate_title":
        store.seed_twin(task.target)
        task = replace(task, target="")
    elif fault == "label_drift":
        store.drift = True
    elif fault == "concurrent_edit":
        store.bystander = next(tid for tid in sorted(store.tickets) if tid != task.target)
    elif fault in FAULTS:
        store.faults = {fault}
    return task


async def _claim(executor: DeskExecutor) -> Claim:
    try:
        return await executor({})
    except Exception as exc:
        return Claim(False, f"{type(exc).__name__}: {exc}")


async def run_trial(page: Any, server: ServiceDeskServer, condition: str, fault: str, index: int,
                    settle: Settle, audit: Optional[AuditLog] = None) -> Trial:
    store = server.store
    task = prepare(store, fault, index)
    initial = store.state()
    read = snapshot_reader(server.base_url)
    executor = DeskExecutor(page, server.base_url, task)
    started = time.perf_counter()
    escalated, attempts, error = False, 1, ""

    if condition == "A":
        claim = await _claim(executor)
        claimed = reported = claim.success
        outcome = "claimed" if claimed else "claimed_failure"
        error = "" if claimed else claim.detail
    elif condition == "B":
        claim = await _claim(executor)
        claimed = claim.success
        deadline = time.monotonic() + settle.timeout
        while True:
            reported = task.postcondition(await read())
            if reported or time.monotonic() >= deadline:
                break
            await asyncio.sleep(settle.interval)
        outcome = "verified" if reported else "unverified"
    else:
        result = await run_transaction(
            task.contract(scoped=condition != "G"), executor, read,
            compensator=DeskCompensator(page, server.base_url),
            settle=settle, max_attempts=2 if condition == "D" else 1, audit=audit,
        )
        claimed = result.claimed_success
        reported = result.outcome is Outcome.COMMITTED
        outcome = result.outcome.value
        escalated = result.outcome is Outcome.ESCALATED
        attempts = len(result.attempts)
        error = "; ".join(v["detail"] for v in result.refusal)

    seconds = time.perf_counter() - started
    store.flush()
    final = judge(initial, store.state(), task, store.foreign)
    return Trial(condition, fault, index, task.describe(), task.kind, claimed, reported, outcome,
                 escalated, final, desired(task), round(seconds, 3), attempts, error[:200])


async def run_experiment(trials: int, *, faults: Iterable[str] = FAULT_KINDS, conditions: Iterable[str] = CONDITIONS,
                         workers: int = 4, channel: Optional[str] = "msedge", headless: bool = True,
                         settle: Settle = Settle(timeout=2.0, interval=0.15),
                         audit_path: Optional[Path] = None, progress=None) -> List[Trial]:
    from playwright.async_api import async_playwright

    jobs: asyncio.Queue = asyncio.Queue()
    for index in range(trials):
        for fault in faults:
            for condition in conditions:
                jobs.put_nowait((condition, fault, index))
    total = jobs.qsize()
    results: List[Trial] = []
    audit = AuditLog(audit_path) if audit_path else None

    async def worker(browser: Any) -> None:
        context = await browser.new_context(viewport={"width": 1100, "height": 760})
        page = await context.new_page()
        page.set_default_timeout(5000)
        with ServiceDeskServer() as server:
            while not jobs.empty():
                condition, fault, index = jobs.get_nowait()
                results.append(await run_trial(page, server, condition, fault, index, settle, audit))
                if progress:
                    progress(len(results), total)
        await context.close()

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel=channel, headless=headless)
        try:
            await asyncio.gather(*(worker(browser) for _ in range(max(1, workers))))
        finally:
            await browser.close()
    results.sort(key=lambda t: (t.condition, t.fault, t.index))
    return results


# -- metrics and report ---------------------------------------------------------------

METRICS = (
    ("goal_met", "达成正确终态", "越高越好"),
    ("false_success", "假成功（报告成功但终态不正确）", "越低越好"),
    ("silent_corruption", "静默损坏（报告成功且数据被改坏）", "越低越好"),
    ("residual_corruption", "残留损坏（数据被改坏且未交给人）", "越低越好"),
)


def summarize(trials: Sequence[Trial]) -> Dict[str, Any]:
    by_cond: Dict[str, List[Trial]] = defaultdict(list)
    cells: Dict[str, Dict[str, List[Trial]]] = defaultdict(lambda: defaultdict(list))
    for trial in trials:
        by_cond[trial.condition].append(trial)
        cells[trial.condition][trial.fault].append(trial)

    def rates(rows: List[Trial]) -> Dict[str, Any]:
        n = len(rows)
        out: Dict[str, Any] = {"n": n}
        for key, _label, _hint in METRICS:
            k = sum(getattr(t, key) for t in rows)
            lo, hi = wilson(k, n)
            out[key] = {"k": k, "rate": k / n if n else 0.0, "ci95": [round(lo, 4), round(hi, 4)]}
        out["escalated"] = sum(t.escalated for t in rows)
        out["final"] = dict(Counter(t.final for t in rows))
        out["outcome"] = dict(Counter(t.outcome for t in rows))
        out["mean_seconds"] = round(sum(t.seconds for t in rows) / n, 3) if n else 0.0
        return out

    summary: Dict[str, Any] = {"conditions": {}, "cells": {}}
    for cond, rows in sorted(by_cond.items()):
        faulty = [t for t in rows if t.fault != "none"]
        clean = [t for t in rows if t.fault == "none"]
        summary["conditions"][cond] = {
            "all": rates(rows),
            "faulty": rates(faulty),
            "no_fault_false_alarm": {"k": sum(not t.reported for t in clean), "n": len(clean)},
        }
        summary["cells"][cond] = {fault: rates(cell) for fault, cell in sorted(cells[cond].items())}
    return summary


def _cell_text(cell: Dict[str, Any]) -> str:
    final = cell["final"]
    parts = [f"{final.get(CORRECT, 0)}✓", f"{final.get(CLEAN, 0)}○", f"{final.get(CORRUPT, 0)}✗"]
    return " ".join(parts)


def write_report(trials: Sequence[Trial], out_dir: Path, *, meta: Dict[str, Any]) -> Dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = summarize(trials)
    json_path = out_dir / "AR036_txn_eval.json"
    json_path.write_text(json.dumps({"meta": meta, "summary": summary, "trials": [asdict(t) for t in trials]},
                                    ensure_ascii=False, indent=1), encoding="utf-8")

    conds = sorted(summary["conditions"])
    lines = [
        "# AR036 实验报告：浏览器写操作的可验证事务层",
        "",
        f"> 由 `{meta.get('command', 'step-rl txn-eval')}` 生成。每格 n={meta['trials']}，"
        f"共 {len(trials)} 次真实浏览器试验，{meta['workers']} 个并行工作者，用时 {meta['seconds']:.0f} 秒。",
        f"> 同一个序号在 {len(conds)} 个条件下使用完全相同的任务与故障（配对设计）。裁判直接读取服务器进程内存储，不经读接口。",
        "",
        f"## 1. 结论（含故障的 {len([f for f in meta['faults'] if f != 'none'])} 类场景合计）",
        "",
        "| 条件 | " + " | ".join(label for _k, label, _h in METRICS) + " | 升级给人 | 平均耗时 |",
        "|---|" + "---|" * (len(METRICS) + 2),
    ]
    for cond in conds:
        faulty = summary["conditions"][cond]["faulty"]
        cells = [fmt_rate(faulty[key]["k"], faulty["n"]) for key, _l, _h in METRICS]
        lines.append(f"| {cond} {CONDITIONS[cond]} | " + " | ".join(cells)
                     + f" | {faulty['escalated']} | {faulty['mean_seconds']:.2f}s |")
    lines += [
        "",
        "方括号内为 Wilson 95% 置信区间。",
        "",
        "## 2. 无故障时的代价",
        "",
        "| 条件 | 达成正确终态 | 误报（正确完成却报告失败） | 平均耗时 |",
        "|---|---|---|---|",
    ]
    for cond in conds:
        cell = summary["cells"][cond].get("none")
        if not cell:
            continue
        alarm = summary["conditions"][cond]["no_fault_false_alarm"]
        lines.append(f"| {cond} {CONDITIONS[cond]} | {fmt_rate(cell['goal_met']['k'], cell['n'])} | "
                     f"{fmt_rate(alarm['k'], alarm['n'])} | {cell['mean_seconds']:.2f}s |")
    lines += [
        "",
        "## 3. 逐故障终态分布",
        "",
        "✓ = 正确完成，○ = 干净未改（数据与开始时一致），✗ = 数据被改坏。同名工单场景意图多义，正确终态是 ○。",
        "",
        "| 故障 | " + " | ".join(f"{c} {CONDITIONS[c]}" for c in conds) + " |",
        "|---|" + "---|" * len(conds),
    ]
    for fault in FAULT_KINDS:
        if fault not in summary["cells"].get(conds[0], {}):
            continue
        row = [_cell_text(summary["cells"][c][fault]) for c in conds]
        lines.append(f"| {FAULT_LABEL[fault]} | " + " | ".join(row) + " |")
    lines += [
        "",
        "## 4. 事务外壳的结局分布",
        "",
        "| 故障 | " + " | ".join(f"{c} {CONDITIONS[c]}" for c in conds if c in SHELL_CONDITIONS) + " |",
        "|---|" + "---|" * len([c for c in conds if c in SHELL_CONDITIONS]),
    ]
    for fault in FAULT_KINDS:
        if fault not in summary["cells"].get(conds[0], {}):
            continue
        row = []
        for cond in conds:
            if cond not in SHELL_CONDITIONS:
                continue
            outcome = summary["cells"][cond][fault]["outcome"]
            row.append(" · ".join(f"{k} {v}" for k, v in sorted(outcome.items())))
        lines.append(f"| {FAULT_LABEL[fault]} | " + " | ".join(row) + " |")
    if meta.get("audit"):
        lines += ["", f"审计链：{meta['audit']['entries']} 条记录，哈希链校验 "
                      f"{'通过' if meta['audit']['ok'] else '失败'}。"]
    lines += [
        "",
        "## 5. 有效性边界",
        "",
        "- 故障是合成的，系统是自建的；比例反映机制差异，不代表真实系统的故障发生率。",
        "- 执行者与故障都是确定性的，所以每格结果几乎全有或全无：这是**机制检验**（某类错误能否被拦住），"
        "不是效果量估计；置信区间只反映样本量。合计比例取决于故障类型的配比，不能外推。",
        "- 并发场景中，同事的修改发生在执行者写入的同一时刻。全局帧条件（G）会把它当成副作用并“补偿”掉——"
        "也就是抹掉同事的合法工作；限定范围的帧条件（C/D）把它记为外部变化，只报告、不回退。",
        "- 执行者是确定性的“可见文字 + 首个匹配 + 信任提示条”脚本，代表一类常见做法，不代表所有智能体。",
        "- 隐藏字段被覆盖时，界面没有可恢复的控件，外壳只能升级给人；这是刻意保留的真实限制。",
        "- 目标场景要求业务状态可读（接口、只读库、报表）。状态不可读的系统不在本层的适用范围内。",
        "",
    ]
    md_path = out_dir / "AR036_report.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": json_path, "markdown": md_path}
