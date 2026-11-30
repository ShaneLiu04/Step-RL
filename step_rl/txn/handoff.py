"""Hand-off bundles: what a human gets when the shell stops (AR038).

``ESCALATED`` and ``REFUSED`` used to be a JSON verdict.  An operator needs
something else: one sentence on what happened, the field-level changes in
words with business labels, the candidates when the target was ambiguous
(and a way to pick one), what cannot be taken back, deep links into the
system and the scene as the executor left it - a screenshot, the page, and a
browser session they can take over.  The core stays standard-library only:
capturing the scene is a callback the integration supplies.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional, Sequence

from .contract import Contract, Verdict, _bind, closest, select
from .snapshot import Snapshot

Evidence = Mapping[str, str]  # screenshot / page_url / storage_state / ...


@dataclass
class Change:
    kind: str  # effect · collateral · duplicate · missing · concurrent · foreign
    collection: str
    pk: str
    field: str = ""
    before: Any = None
    after: Any = None
    text: str = ""
    link: str = ""


@dataclass
class Candidate:
    bind: str
    collection: str
    pk: str
    fields: Dict[str, Any]
    why: List[str] = field(default_factory=list)  # near miss: what does not match
    link: str = ""


@dataclass
class HandoffBundle:
    outcome: str
    intent: str
    headline: str
    reasons: List[str]
    changes: List[Change]
    candidates: List[Candidate]
    irreversible: List[str]
    fence_blocked: List[Dict[str, Any]]
    actions: List[str]
    links: List[Dict[str, str]]
    evidence: Dict[str, str]
    bindings: Dict[str, str]
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_markdown(self) -> str:
        lines = [f"## {self.headline}", "", f"- 任务：{self.intent}", f"- 结局：`{self.outcome}`"]
        if self.reasons:
            lines += ["", "**原因**", *[f"- {r}" for r in self.reasons]]
        if self.candidates:
            lines += ["", "**候选记录**"]
            for c in self.candidates:
                shown = "，".join(f"{k}={v}" for k, v in c.fields.items())
                lines.append(f"- {c.collection} {c.pk}：{shown}" + (f"（{'; '.join(c.why)}）" if c.why else ""))
        relevant = [c for c in self.changes if c.kind != "effect"]
        if relevant:
            lines += ["", "**需要核对的改动**", *[f"- {c.text}" for c in relevant]]
        if self.irreversible:
            lines += ["", "**无法撤回**", *[f"- {n}" for n in self.irreversible]]
        if self.fence_blocked:
            lines += ["", "**被围栏拦下的写入**",
                      *[f"- {e['method']} {e['path']}：{e['reason']}" for e in self.fence_blocked]]
        if self.actions:
            lines += ["", "**下一步**", *[f"{i}. {a}" for i, a in enumerate(self.actions, 1)]]
        if self.evidence:
            lines += ["", "**现场**", *[f"- {k}: {v}" for k, v in self.evidence.items()]]
        return "\n".join(lines) + "\n"


@dataclass
class Handoff:
    """How to hand a stopped transaction to a human.

    ``capture(outcome)`` records the scene (screenshot path, page URL, saved
    browser session); ``link(collection, pk)`` builds a deep link into the
    business UI; ``labels["items.status"] = {3: "Resolved"}`` and
    ``names["items"] = "条目"`` make values readable; ``disambiguate`` is asked
    to pick ``{bind: pk}`` when the target is ambiguous (``None`` = refuse)."""

    capture: Optional[Callable[[str], Awaitable[Evidence]]] = None
    link: Optional[Callable[[str, str], str]] = None
    labels: Mapping[str, Mapping[Any, str]] = field(default_factory=dict)
    names: Mapping[str, str] = field(default_factory=dict)
    disambiguate: Optional[Callable[["HandoffBundle"], Awaitable[Optional[Mapping[str, str]]]]] = None
    max_candidates: int = 8


def _name(h: Handoff, collection: str) -> str:
    return h.names.get(collection, collection)


def _value(h: Handoff, collection: str, name: str, value: Any) -> str:
    labels = h.labels.get(f"{collection}.{name}", {})
    label = labels.get(value, labels.get(str(value))) if labels else None
    shown = "空" if value in (None, "") else repr(value) if isinstance(value, str) else str(value)
    return f"{shown}（{label}）" if label else shown


def _link(h: Handoff, collection: str, pk: str) -> str:
    try:
        return h.link(collection, pk) if h.link else ""
    except Exception:
        return ""


def describe_changes(verdict: Verdict, h: Handoff, concurrent: Optional[Mapping[str, Any]] = None) -> List[Change]:
    """Every watched change in words, classified against the contract."""

    out: List[Change] = []
    duplicates = {(v.collection, v.pk) for v in verdict.violations if v.kind == "duplicate"}
    excess = verdict.excess
    for kind, collection, pk, fields in verdict.delta.changes():
        who = f"{_name(h, collection)} {pk}"
        link = _link(h, collection, pk)
        if kind == "updated":
            extra = excess.updated.get(collection, {}).get(pk, {})
            for name, (old, new) in sorted(fields.items()):
                was, now = _value(h, collection, name, old), _value(h, collection, name, new)
                if name in extra:
                    out.append(Change("collateral", collection, pk, name, old, new,
                                      f"{who} 的「{name}」从 {was} 变成了 {now}——契约没有声明这个改动", link))
                else:
                    out.append(Change("effect", collection, pk, name, old, new,
                                      f"{who} 的「{name}」：{was} → {now}（声明的改动）", link))
            continue
        unexplained = pk in excess.created.get(collection, {}) or pk in excess.deleted.get(collection, {})
        if (collection, pk) in duplicates:
            out.append(Change("duplicate", collection, pk, text=f"{who} 是重复写入：同样的记录多出了一条", link=link))
        elif unexplained:
            verb = "多出了" if kind == "created" else "删除了"
            out.append(Change("collateral", collection, pk, text=f"{verb}{who}——契约没有声明", link=link))
        else:
            verb = "新建" if kind == "created" else "删除"
            out.append(Change("effect", collection, pk, text=f"{verb}{who}（声明的改动）", link=link))
    for v in verdict.violations:
        if v.kind == "missing":
            out.append(Change("missing", v.collection, v.pk, text=f"没有生效：{v.detail}",
                              link=_link(h, v.collection, v.pk.split(",")[0]) if v.pk else ""))
    for collection, rows in ((concurrent or {}).get("updated") or {}).items():
        for pk, fields in rows.items():
            for name, (old, new) in fields.items():
                out.append(Change("concurrent", collection, pk, name, old, new,
                                  f"执行期间有人把{_name(h, collection)} {pk} 的「{name}」改成了 "
                                  f"{_value(h, collection, name, new)}（不是本次执行写的）", _link(h, collection, pk)))
    verbs = {"created": "新建", "deleted": "删除", "updated": "改动"}
    for kind, collection, pk, _fields in verdict.foreign.changes():
        out.append(Change("foreign", collection, pk,
                          text=f"作用域外的{_name(h, collection)} {pk} 有{verbs[kind]}（不是本次任务的，保持原样）",
                          link=_link(h, collection, pk)))
    return out


def candidates_for(contract: Contract, snapshot: Snapshot, h: Handoff) -> List[Candidate]:
    """For each precondition that did not resolve to exactly one record: the
    records it matched (ambiguous) or the ones it nearly matched (not found)."""

    out: List[Candidate] = []
    bound: Dict[str, str] = {}
    for rule in contract.require:
        where = _bind(rule.where, bound)
        rows = snapshot.get(rule.collection, {})
        found = select(snapshot, rule.collection, where, rule.pk)
        if len(found) == rule.count:
            if rule.bind and len(found) == 1:
                bound[rule.bind] = found[0]
            continue
        if found:
            records = [rows[pk] for pk in found]
            names = [k for k in records[0] if any(r.get(k) != records[0].get(k) for r in records)
                     and k not in contract.ignore]
            show = list(dict.fromkeys([*[k for k in where if not callable(where[k])], *names]))[:6]
            for pk in found[: h.max_candidates]:
                out.append(Candidate(rule.bind, rule.collection, pk, {k: rows[pk].get(k) for k in show},
                                     link=_link(h, rule.collection, pk)))
        else:
            for pk, why in closest(rows, where, limit=3):
                show = [k for k in where if not callable(where[k])][:6]
                out.append(Candidate(rule.bind, rule.collection, pk, {k: rows[pk].get(k) for k in show}, why,
                                     _link(h, rule.collection, pk)))
    return out


def restore_steps(changes: Sequence[Change], last: Any, h: Handoff) -> List[str]:
    """What a person has to do, per undeclared change that is still in the system.

    "Restore it by hand" is no instruction when the field is not on any screen
    (found with a real browser: a value the server reset was shown nowhere on the
    record's page).  So say the old value, and say it plainly when automatic
    restoring was tried and failed - the UI the executor drives may simply not
    have it.
    """

    if last is None:
        return []
    residual = (getattr(last, "residual", None) or {})
    still = residual.get("updated") or {}
    configured = getattr(last, "compensated", None) is not None
    steps: List[str] = []
    for c in changes:
        if c.kind != "collateral":
            continue
        who = f"{_name(h, c.collection)} {c.pk}"
        if c.field:
            if configured and c.field not in (still.get(c.collection, {}).get(c.pk) or {}):
                continue  # the compensator put this one back
            steps.append(f"把{who} 的「{c.field}」改回 {_value(h, c.collection, c.field, c.before)}"
                         + ("（补偿器没能做到；执行器驱动的界面上可能没有这个字段，需要用后台或数据库修改）"
                            if configured else ""))
        elif configured and c.pk not in (residual.get("created", {}).get(c.collection, {})
                                         if "多出" in c.text else residual.get("deleted", {}).get(c.collection, {})):
            continue
        else:
            steps.append(f"{'删除多出来的' if '多出' in c.text else '恢复被删除的'}{who}")
    return steps


def build_bundle(
    *,
    outcome: str,
    contract: Contract,
    bindings: Mapping[str, str],
    resolved: Snapshot,
    verdict: Optional[Verdict],
    refusal: Sequence[Mapping[str, str]],
    attempts: Sequence[Any],
    h: Handoff,
    evidence: Optional[Evidence] = None,
) -> HandoffBundle:
    last = attempts[-1] if attempts else None
    concurrent = getattr(last, "concurrent", None) or {}
    changes = describe_changes(verdict, h, concurrent) if verdict is not None else []
    candidates = candidates_for(contract, resolved, h) if refusal else []
    blocked = [e for a in attempts for e in getattr(a, "fence", []) if not e.get("allowed")]
    irreversible = list((getattr(last, "residual", None) or {}).get("irreversible", []))
    reasons: List[str] = []
    actions: List[str] = []

    if refusal:
        ambiguous = [c for c in candidates if not c.why]
        rule_text = "；".join(r.get("detail", "") for r in refusal)
        if ambiguous:
            headline = (f"未执行：目标不唯一，找到 {len(ambiguous)} 条可能的"
                        f"{_name(h, ambiguous[0].collection)}，需要你指定是哪一条")
            actions = ["从候选里选出正确的一条后继续（选择会写进审计记录）", "如果都不是，取消任务并核对任务描述"]
        else:
            headline = "未执行：在系统里找不到任务指向的记录"
            actions = ["核对任务描述里的标题 / 编号是否与系统一致", "如果最接近的候选就是目标，修正契约的定位条件后重试"]
        reasons.append(f"前置条件没有通过（{rule_text}），执行器一次都没有运行，系统没有任何改动")
    else:
        bad = [c for c in changes if c.kind in ("collateral", "duplicate", "missing")]
        headline = f"需要人工处理：有 {len(bad)} 处改动无法自动确认或恢复" if bad else "需要人工处理"
        if any(c.kind == "missing" for c in changes):
            reasons.append("声明的效果没有完全出现在系统里")
        if any(c.kind in ("collateral", "duplicate") for c in changes):
            reasons.append("系统里出现了契约没有声明的改动（附带损坏或重复写入）")
        residual = {k: v for k, v in (getattr(last, "residual", None) or {}).items() if k != "irreversible"}
        if residual:
            reasons.append("已经尝试补偿，但补偿后系统仍与执行前不一致")
        elif last is not None and getattr(last, "compensated", None) is None and outcome == "escalated":
            reasons.append("没有配置补偿器（一级接入），所以不自动回滚，交给人处理")
        if irreversible:
            reasons.append("部分影响无法撤回（见下）")
        actions = ["打开现场截图或接管浏览器，核对下面列出的改动",
                   *restore_steps(changes, last, h),
                   "在业务系统里手工恢复或确认这些改动（链接已附上）"]
        if irreversible:
            actions.append("联系受影响的人：这些影响不能靠回滚消除")
        actions.append("处理完在审计记录里写下结论")
    if blocked:
        reasons.append(f"围栏拦下了 {len(blocked)} 次未声明或超出次数的写入（它们没有到达服务器）")
    links = []
    for name, pk in bindings.items():
        rule = next((r for r in contract.require if r.bind == name), None)
        if rule is not None:
            url = _link(h, rule.collection, pk)
            if url:
                links.append({"label": f"{_name(h, rule.collection)} {pk}", "url": url})
    return HandoffBundle(
        outcome=outcome, intent=contract.intent, headline=headline, reasons=reasons, changes=changes,
        candidates=candidates, irreversible=irreversible, fence_blocked=blocked, actions=actions,
        links=links, evidence=dict(evidence or {}), bindings=dict(bindings),
    )
