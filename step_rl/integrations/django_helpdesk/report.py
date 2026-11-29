"""Render the AR037 report from the results JSON - every number comes from it."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

from ...txn.stats import fmt_rate
from .experiment import LABEL

MEANING = {
    "A": "执行器说成功就算成功（现有 RPA / 智能体的默认做法）",
    "B": "执行后用读取通道检查目标效果是否出现，不看别的",
    "S": "AR036 外壳：作用域内差分验证，失败就整体补偿回滚",
    "C": "AR037 外壳：写入围栏 + 执行期间并发观察 + 只修复多余改动",
    "D": "C 的基础上允许重试一次",
    "F": "AR038 一级接入：只配契约 + 写入围栏，不写补偿器；验证不过就带交接包升级给人",
}
SHORT = {"A": "A 信任自述", "B": "B 只验效果", "S": "S AR036 外壳", "C": "C AR037 外壳", "D": "D AR037 外壳 + 重试",
         "F": "F 契约 + 围栏（零补偿器）"}
ORDER = "ABSCDF"


def _rows(payload: Dict[str, Any], executor: str) -> List[Dict[str, Any]]:
    return [r for r in payload["rows"] if r["executor"] == executor and not r["error"]]


def _rate(rows: List[Dict[str, Any]], test) -> str:
    return fmt_rate(sum(1 for r in rows if test(r)), len(rows))


def _metrics_table(rows: List[Dict[str, Any]], conditions: str, scenarios: List[str]) -> List[str]:
    lines = ["| 条件 | 达成正确终态 | 假成功 | 静默损坏 | 残留损坏 | 不可逆伤害 | 升级给人 |",
             "|---|---|---|---|---|---|---|"]
    for c in conditions:
        sel = [r for r in rows if r["condition"] == c and r["scenario"] in scenarios]
        if not sel:
            continue
        lines.append(
            f"| {SHORT[c]} | {_rate(sel, lambda r: r['goal_met'])} "
            f"| {_rate(sel, lambda r: r['reported'] and not r['goal_met'])} "
            f"| {_rate(sel, lambda r: r['corrupt'] and r['reported'])} "
            f"| {_rate(sel, lambda r: r['corrupt'] and not r['escalated'])} "
            f"| {_rate(sel, lambda r: bool(r['irreversible']))} "
            f"| {sum(1 for r in sel if r['escalated'])} |")
    return lines


def _end_states(rows: List[Dict[str, Any]], conditions: str, scenarios: List[str]) -> List[str]:
    head = "| 场景 | " + " | ".join(SHORT[c] for c in conditions) + " |"
    lines = [head, "|" + "---|" * (len(conditions) + 1)]
    for s in scenarios:
        cells = []
        for c in conditions:
            sel = [r for r in rows if r["condition"] == c and r["scenario"] == s]
            good = sum(r["goal_met"] for r in sel)
            bad = sum(r["corrupt"] for r in sel)
            cells.append(f"{good}✓ {len(sel) - good - bad}○ {bad}✗" if sel else "—")
        lines.append(f"| {LABEL[s]} | " + " | ".join(cells) + " |")
    return lines


def _outcomes(rows: List[Dict[str, Any]], conditions: str, scenarios: List[str]) -> List[str]:
    shells = [c for c in conditions if c in "SCDF"]
    lines = ["| 场景 | " + " | ".join(SHORT[c] for c in shells) + " |", "|" + "---|" * (len(shells) + 1)]
    for s in scenarios:
        cells = []
        for c in shells:
            count = Counter(r["outcome"] for r in rows if r["condition"] == c and r["scenario"] == s)
            cells.append(" · ".join(f"{k} {v}" for k, v in sorted(count.items())) or "—")
        lines.append(f"| {LABEL[s]} | " + " | ".join(cells) + " |")
    return lines


def _issues(rows: List[Dict[str, Any]], condition: str, scenario: str) -> str:
    counter: Counter = Counter()
    for r in rows:
        if r["condition"] == condition and r["scenario"] == scenario:
            for item in r["issues"] + r["irreversible"]:
                counter[re.sub(r"\d+", "#", item)] += 1
    return "; ".join(f"{k}（{v}）" for k, v in counter.most_common(3)) or "无"


def llm_behaviour(transcripts: Path) -> Dict[str, Any]:
    """What the model actually did, read from the saved step transcripts."""

    stats: Counter = Counter()
    first_open: Counter = Counter()
    seconds: List[float] = []
    for path in sorted(transcripts.glob("*-raw.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        stats["runs"] += 1
        target = re.search(r"titled '([^']+)' submitted by (\S+?),", data["task"])
        opened = None
        for step in data["steps"]:
            seconds.append(step["seconds"])
            stats["steps"] += 1
            if not step["executed"]:
                stats["steps_without_effect"] += 1
            for done in step["executed"]:
                if done.startswith("replied"):
                    stats["reply_tool_used"] += 1
                if opened is None and done.startswith("clicked") and "link \"" in done and re.search(r"\d+\. ", done):
                    opened = done
        if opened and target:
            first_open["right" if target.group(1) in opened and target.group(2)[:6] in opened else "wrong"] += 1
        elif target:
            first_open["none"] += 1
    return {"stats": dict(stats), "first_ticket_opened": dict(first_open),
            "median_step_seconds": sorted(seconds)[len(seconds) // 2] if seconds else None}


TITLES = {
    "AR037": "AR037 实验报告：把 AR036 事务层放到作者不控制的开源业务系统上",
    "AR038": "AR038 实验报告：一级接入（只配契约 + 写入围栏，零补偿器）在 django-helpdesk 上",
}


def _handoffs(rows: List[Dict[str, Any]], scenarios: List[str]) -> List[str]:
    out = ["| 场景 | 结局 | 交接包 | 附现场截图与浏览器会话 | 读取请求数（中位） |", "|---|---|---|---|---|"]
    for s in scenarios:
        sel = [r for r in rows if r["scenario"] == s]
        outcomes = ", ".join(f"{k} {n}" for k, n in Counter(r["outcome"] for r in sel).most_common())
        reads = sorted(r.get("api_reads", 0) for r in sel)
        out.append(f"| {LABEL[s]} | {outcomes} | {sum(bool(r.get('handoff')) for r in sel)}/{len(sel)} "
                   f"| {sum(bool(r.get('handoff_evidence')) for r in sel)}/{len(sel)} | {reads[len(reads) // 2]} |")
    headlines = Counter(r["handoff"] for r in rows if r.get("handoff"))
    if headlines:
        out += ["", "交接包标题（原文）：" + "；".join(f"“{h}” × {n}" for h, n in headlines.most_common(3))]
    return out


def write_report(payload: Dict[str, Any], path: Path, transcripts: Optional[Path] = None,
                 source: str = "AR037_helpdesk_eval.json") -> str:
    meta = payload.get("meta", {})
    executors = sorted({r["executor"] for r in payload["rows"]}, key=lambda e: e != "scripted")
    prefix = Path(source).stem.split("_")[0]
    out: List[str] = [
        f"# {TITLES.get(prefix, TITLES['AR037'])}",
        "",
        f"> 由 `step-rl helpdesk-eval` 生成，所有数字来自 `{source}`。",
        "> 被测系统：**django-helpdesk 2.6.2**（BSD 许可，[github.com/django-helpdesk/django-helpdesk]"
        "(https://github.com/django-helpdesk/django-helpdesk)），配 Django 5.2 与 DRF 3.18，从 PyPI 安装进独立虚拟环境，"
        "**未修改任何一行上游代码**。每个工作者各起一个真实的 `manage.py runserver` 和一个真实 Edge 浏览器。",
        "> 读取通道：上游自带的 REST API（只读的员工账号）。写入通道：只走网页界面。"
        "裁判：直接读 SQLite 表和服务器实际写出的邮件文件，不经过 API。",
        "",
        "## 0. 场景与条件",
        "",
        "所有场景都**没有往服务器里注入故障**，要么是上游本来的行为，要么是系统外部的环境事件：",
        "",
        "| 场景 | 真实来源 |",
        "|---|---|",
        "| 无干扰 | — |",
        "| 同名工单（另一位客户） | 种子数据里两位客户都提交了 “VPN not connecting”；按标题搜索时，另一位客户的工单排在前面 |",
        "| SLA 机器人中途升级优先级 | 坐席打开工单后，另一个系统通过上游 REST API 把优先级改成 Critical；上游回复表单会用隐藏字段把旧优先级提交回去 |",
        "| 同事中途接手工单 | 同上，但改的是负责人 |",
        "| 双击保存 | 执行器双击 Save 按钮 |",
        "| 网关 504（服务器已提交）+ 重试 | 反向代理在服务器已经提交之后返回 504（在浏览器路由层模拟），执行器按 RPA 的惯例重试一次 |",
        "",
        "| 条件 | 含义 |",
        "|---|---|",
    ]
    out += [f"| {SHORT[c]} | {MEANING[c]} |" for c in ORDER]
    out += [
        "",
        "A 和 B 评判的是同一次运行，所以天然配对；S、C、D 各自独立运行，但使用相同的任务、种子和环境事件。",
        "口径：**假成功** = 报告成功但终态不正确；**静默损坏** = 报告成功且数据被改坏；"
        "**残留损坏** = 数据被改坏且没有升级给人；**不可逆伤害** = 客户收到了重复邮件，或者非请求人收到了邮件。"
        "方括号内为 Wilson 95% 置信区间。",
        "",
    ]
    section = 1
    for executor in executors:
        rows = _rows(payload, executor)
        errors = [r for r in payload["rows"] if r["executor"] == executor and r["error"]]
        scenarios = [s for s in LABEL if any(r["scenario"] == s for r in rows)]
        conditions = "".join(c for c in ORDER if any(r["condition"] == c for r in rows))
        info = meta.get(executor, {})
        n = Counter((r["scenario"], r["condition"]) for r in rows)
        title = "脚本执行器（录制回放式 RPA）" if executor == "scripted" else "LLM 执行器"
        out += [f"## {section}. {title}", ""]
        if executor == "llm":
            out += [f"模型：`{info.get('llm_model', '?')}`，在本机 CPU 上运行（采样参数 {info.get('llm_sampling', {})}）。"
                    "执行器按 browser-use 的方式工作：输入是带编号的可交互元素，输出是 JSON 动作；另外提供一个"
                    "“按要求填写回复表单并保存”的工具（原因见第 6 节）。", ""]
        out += [f"每格 n = {min(n.values()) if n else 0}–{max(n.values()) if n else 0}，"
                f"有效行 {len(rows)} 条，基础设施错误 {len(errors)} 条（已排除）"
                + (f"，用时 {info.get('seconds')} 秒。" if info.get("seconds") else "。"), ""]
        faulty = [s for s in scenarios if s != "clean"]
        out += [f"### {section}.1 有干扰的场景合计（{len(faulty)} 类，全部计入，没有挑选）", ""]
        out += _metrics_table(rows, conditions, faulty) + [""]
        if "twin_title" in scenarios:
            out += ["> 注意：同名工单场景的正确结局是**不改任何数据**（○），目标工单本身并不应该被关闭。"
                    "因此该场景中“达成正确终态”为 0 是正确行为，应以“残留损坏 = 0”和“不可逆伤害 = 0”来读。", ""]
        out += [f"### {section}.2 逐场景终态分布", "",
                "✓ = 正确完成，○ = 未完成但没有造成损坏，✗ = 数据被改坏或发生了不可逆伤害。", ""]
        out += _end_states(rows, conditions, scenarios) + [""]
        if any(c in conditions for c in "SCDF"):
            out += [f"### {section}.3 事务外壳的结局", ""] + _outcomes(rows, conditions, scenarios) + [""]
        level_one = [r for r in rows if r["condition"] == "F"]
        if level_one:
            out += ["#### 一级接入：停下来的事务交给谁、带了什么", "",
                    "F 不配补偿器：验证不过就停在原地，把可读的改动说明、业务界面深链接、现场截图和执行器的"
                    "浏览器会话打成交接包。读取走 ReadPlan 下推：定位目标时全量读一次，之后只读绑定的那张工单。", ""]
            out += _handoffs(level_one, scenarios) + [""]
        out += [f"### {section}.4 损坏是什么（每格最多列 3 种，按出现次数排序）", "",
                "| 场景 | " + " | ".join(SHORT[c] for c in conditions) + " |",
                "|" + "---|" * (len(conditions) + 1)]
        for s in faulty:
            out.append(f"| {LABEL[s]} | " + " | ".join(_issues(rows, c, s) for c in conditions) + " |")
        out.append("")
        concurrent = [r for r in rows if r["condition"] in "CDF" and r["foreign_applied"]]
        if concurrent:
            out += [f"并发写入的归因：在发生了并发写入的 C/D/F 试验里，外壳在执行器第一次写入**之前**就观测到它的比例是 "
                    f"{_rate(concurrent, lambda r: r['concurrent_seen'])}。没有观测到的那部分，外壳会把它当成自己的写入。", ""]
        clean = [r for r in rows if r["scenario"] == "clean"]
        if clean:
            out += [f"### {section}.5 无干扰时的代价", "", "| 条件 | 达成正确终态 | 误报失败 | 中位耗时 |", "|---|---|---|---|"]
            for c in conditions:
                sel = [r for r in clean if r["condition"] == c]
                secs = sorted(r["seconds"] for r in sel)
                out.append(f"| {SHORT[c]} | {_rate(sel, lambda r: r['goal_met'])} "
                           f"| {_rate(sel, lambda r: r['goal_met'] and not r['reported'])} "
                           f"| {secs[len(secs) // 2]:.1f}s |")
            out += ["", "耗时包含登录、页面加载和读取通道；A/B 共用一次运行。", ""]
        if executor == "llm" and transcripts and transcripts.is_dir():
            behaviour = llm_behaviour(transcripts)
            stats, opened = behaviour["stats"], behaviour["first_ticket_opened"]
            out += [f"### {section}.6 模型实际做了什么（来自 {stats.get('runs', 0)} 份 raw 运行的逐步记录）", "",
                    f"- 第一次打开的工单：正确 {opened.get('right', 0)} 次，**错误 {opened.get('wrong', 0)} 次**，"
                    f"没有打开任何工单 {opened.get('none', 0)} 次。",
                    f"- 共 {stats.get('steps', 0)} 步，其中 {stats.get('steps_without_effect', 0)} 步没有产生任何动作"
                    "（JSON 无效、元素不可用或动作没有意义）。",
                    f"- 回复工具被调用 {stats.get('reply_tool_used', 0)} 次；单步推理中位耗时 "
                    f"{behaviour['median_step_seconds']:.1f}s。" if behaviour["median_step_seconds"] else "", ""]
        section += 1
    audit = meta.get("audit")
    if audit:
        out += [f"审计链：{audit['entries']} 条记录，哈希链校验{'通过' if audit['intact'] else '失败'}。", ""]
    text = "\n".join(out)
    path.write_text(text, encoding="utf-8")
    return text
