# 接入指南：把一个浏览器自动化变成可验证的事务

适用对象：已经有一个会在网页上“点完就报成功”的脚本 / RPA / LLM 智能体，想让它做错时不再静默。
本指南按接入成本递增排列：**先一级（契约 + 写入围栏，零补偿器），需要时再升二级（加补偿器）**。

## 0. 安装

```bash
pip install step-rl              # 事务核心：零第三方依赖
pip install "step-rl[browser]"   # 录制、交接截图、接管（Playwright）
pip install "step-rl[studio]"    # Studio 事务观察台
step-rl doctor                   # 缺什么会给出一行安装命令
```

数据（审计、会话、截图）写在 `STEP_RL_HOME`；未设置时：源码检出写 `outputs/`，安装包写 `%LOCALAPPDATA%\step-rl` 或 `~/.local/share/step-rl`。

## 1. 你需要准备的三样东西

| 东西 | 说明 | 典型成本 |
|---|---|---|
| 读取通道 `read_state` | 返回 `{集合: {主键: 记录}}`；只读 API、数据库只读账号、报表导出都行 | 一个函数 |
| 契约 `Contract` | 前置条件（唯一定位目标）、效果、作用域、允许的写请求 | 可以录制生成草稿（第 4 节） |
| 执行器 | 你现有的自动化，包成 `async def executor(bindings) -> Claim` | 改一行入口 |

## 2. 一级接入：只配契约 + 写入围栏

```python
from step_rl.txn import (Claim, Contract, Created, Exists, Handoff, Ref, Scope, Settle,
                         Updated, Write, WriteFence, run_transaction)

item = Ref("item")
contract = Contract(
    "关闭条目「alpha」并留言",
    require=[Exists("items", {"name": "alpha", "owner": "p"}, bind="item")],   # 恰好 1 条，否则不执行
    effects=[Updated("items", {"id": item}, {"status": "closed"}),
             Created("notes", {"item": item, "text": "done"})],
    scope=[Scope("items", {"id": item}), Scope("notes", {"item": item})],      # 这里的每处改动都要由效果解释
    writes=[Write("/items/{item}/update/")],                                    # 只放行这一次写
)

fence = WriteFence("https://app.example.com")
await fence.attach(browser_context)          # Playwright BrowserContext

async def executor(bindings):                # bindings == {"item": "<外壳解析出的主键>"}
    ok = await my_existing_bot(page, bindings["item"])
    return Claim(ok, " | ".join(fence.drain()))   # 被拦下的写入原样告诉执行器

result = await run_transaction(contract, executor, read_state, fence=fence, watch=0.25,
                               handoff=Handoff(), settle=Settle(timeout=2.0))
```

结局只有这几种：`COMMITTED`（契约满足、别的什么都没变）、`NO_EFFECT`（什么都没发生）、`REFUSED`（目标不唯一 / 不存在，执行器没运行）、`ESCALATED`（出现了说不清的改动，交给人）。一级不尝试回滚——**停在原地、带着证据交给人**，这已经消除了“报成功但数据坏了”。

在 django-helpdesk（未改上游代码）上实测，每场景 30 次（[AR038 报告](results/AR038_report.md)）：五类干扰场景假成功 0/150、静默损坏 0/150、不可逆伤害 0/150；SLA 机器人 / 同事中途改动被旧表单覆盖的 60 次全部升级，每次都带交接包、现场截图和浏览器会话。代价是这 60 次需要人处理——二级接入会自动修好它们。

### 写入围栏给执行器的反馈

被拦下的请求不会到达服务器，浏览器收到 409：

- fetch / XHR / JSON 请求：`{"error": "write_blocked", "retry": false, "reason": "...", "message": "..."}`，响应头 `X-Step-RL-Fence: blocked`；
- 表单提交：一页带 `<meta name="step-rl-fence" content="blocked">` 的中英文说明，“没有发到服务器，请不要重试”；
- 在执行器里用 `is_fence_block(response)` 判断，用 `fence.drain()` 取出尚未告知的拦截说明放进 LLM 的下一步观察。

### 常见的静默坑

- **主键类型**：`Ref` 绑定出的主键与文本相同的任何值相等（`"3" == 3`），外键是数字还是字符串都能对上。字面量不放宽：契约写 `{"owner": 7}` 而系统返回 `"7"` 时，拒绝说明会写 “same text, different type”。
- **目标不唯一**：前置条件找到多条时默认 `REFUSED`，交接包列出候选；配置 `Handoff(disambiguate=...)` 可以让人当场选择（第 5 节）。

## 3. 读取下推：别让外壳每 0.25 秒导出整个系统

外壳每次读取都会传一个 `ReadPlan`。读取器接受这个参数就能按主键范围读取；不接受参数的旧读取器照常工作（全量）。

```python
from step_rl.txn import ReadPlan

async def read_state(plan: ReadPlan = None):
    ids = plan.pinned("items", "id") if plan is not None and plan.scoped else None
    if ids is None:                          # 定位目标阶段，或者范围说不清：全量
        return await export_everything()
    items = [await api.get(f"/api/items/{pk}/") for pk in ids]
    notes = await api.get("/api/notes/", params={"item__in": ",".join(ids)})
    return {"items": {str(i["id"]): i for i in items}, "notes": {str(n["id"]): n for n in notes}}
```

规则只有一条：下推读取的结果必须等于 `plan.trim(全量读取)`。`pinned()` 返回 `None` 表示“说不清”，此时必须回退全量——漏读会让外壳把变化当成不存在。建议把这条等式写成测试（参见 `tests/test_ar038_live.py`）。

真实 django-helpdesk REST API 上的实测（[AR038_pushdown.json](results/AR038_pushdown.json)，每点 20 次读取取中位数）：

| 规模 | 全量读取 | 下推读取 |
|---|---|---|
| 12 张工单 | 35 ms / 2 次请求 | 14 ms / 1 次请求 |
| 200 张工单 + 188 条跟进 | 992 ms / 16 次请求 | 67 ms / 1 次请求 |
| 1000 张工单 + 988 条跟进 | 14487 ms / 80 次请求 | 297 ms / 1 次请求 |

下推读取并不是常数：上游的单工单详情接口本身随库变大而变慢（67 → 297 ms）。下推解决的是“请求数随规模线性增长”，解决不了上游接口自身的开销。

## 4. 不想手写契约：录制一次

```bash
step-rl txn record --url https://app.example.com/items/ \
    --snapshot-url https://app.example.com/api/snapshot \
    --intent "关闭条目 alpha 并留言" --out contracts/close_alpha.py
```

浏览器打开后**正确地做一次任务**，回到终端按回车。外壳在操作前后各读一次状态、记录所有同源写请求（只记字段名，不记值），然后生成草稿：

- 改动 → 效果；每次保存都会变的字段（`modified`、`*_at`、版本号）→ `ignore`，`due_date` 这类业务日期保留；
- 最小唯一的业务字段组合 → 前置条件；指向被改记录的字段 → `Ref` 和作用域；
- 录到的写请求 → 围栏 `Write`，路径里的主键换成 `{item}`。

草稿生成前会在录制本身上自检四项（改动了业务数据、前置条件可解析、契约能验证这次改动、围栏放行这些写请求），任何一项不过就以退出码 1 结束。草稿注释里列出需要人复核的地方（例如“这段文字是这次的任务参数”）。

没有快照 URL 时用 `--read mymodule:factory`（`factory(origin)` 返回读取器）；需要脚本代替人操作时用 `--drive mymodule:fn`（`async fn(page, origin)`）；需要登录态时用 `--storage-state state.json`。

## 5. 交给人：交接包、消歧与接管

```python
from step_rl.ops.txn_tools import playwright_capture, save_bundle

handoff = Handoff(
    capture=playwright_capture(page, Path("handoffs") / run_id),    # 截图 + 页面 + 浏览器会话
    link=lambda collection, pk: f"https://app.example.com/{collection}/{pk}/",
    labels={"items.status": {1: "Open", 3: "Resolved"}},           # 把枚举值翻成人话
    names={"items": "条目"},
    disambiguate=ask_a_human,                                       # async (bundle) -> {"item": "<pk>"} | None
)
result = await run_transaction(contract, executor, read_state, fence=fence, handoff=handoff)
if result.handoff:
    save_bundle(result.handoff, Path("handoffs") / run_id)          # handoff-*.json + .md
```

交接包包含：一句话标题（“需要人工处理：有 1 处改动无法自动确认或恢复”）、原因、逐字段改动说明与业务界面链接、候选记录（近似记录会写明差在哪个字段）、无法撤回的副作用、被围栏拦下的写入、下一步、现场证据。

接手的人运行：

```bash
step-rl txn takeover handoffs/<run>/handoff-20261129-190355.json
```

会用执行器当时的浏览器会话（登录态、表单状态）在可见浏览器里打开出事的页面。

## 6. 二级接入：加补偿器

当某类升级频繁出现且修复方式固定时，再写补偿器：

```python
async def compensator(delta, before):        # delta: 需要撤回的改动；before: 期望恢复到的状态
    for pk, fields in delta.updated.get("items", {}).items():
        await restore_through_ui(pk, {f: old for f, (old, _new) in fields.items()})
    return ["已发出的邮件无法撤回"] if sent_mail else []      # 有说明 → 仍然升级给人

result = await run_transaction(contract, executor, read_state, fence=fence, watch=0.25,
                               compensator=compensator, repair=True, handoff=handoff)
```

`repair=True` 时，效果已达成就只撤回多余的改动（`REPAIRED`），而不是整体回滚。补偿后外壳会重新读取并复核；复核不过或有不可逆说明，依旧 `ESCALATED`。

## 7. 看着它跑：Studio 事务观察台

```bash
step-rl studio            # http://127.0.0.1:8765 → 事务观察台
```

八个内置场景（正常、同名工单、误点“全部关闭”、隐藏字段被改、改版按钮、重复写入、丢写、同事并发）跑在内置工单系统和真实 Edge 上。可以切换一级 / 二级与围栏开关，实时看到执行器的画面、契约、事件流、字段级差分、外壳结局与独立裁判；同名场景在页面上选择目标；交接包可以查看现场截图、一键在可见浏览器中接管。审计回放页校验 Studio 与已发布实验的哈希链。

## 8. 安全：交接产物里有什么

| 文件 | 内容 | 注意 |
|---|---|---|
| `*.session.json` | 执行器浏览器的 cookie 与 localStorage——**等同于登录凭据** | 仅属主可读（POSIX）；已在 `.gitignore`；隐私扫描会拦下被提交的会话文件；用完请删除，别发给别人 |
| `*.png` / `handoff-*.md` | 现场截图与改动说明，可能含客户数据 | 按你们的数据分级保管 |
| `*.recording.json` | `txn record` 录制时的前后全量快照（真实记录） | 已在 `.gitignore`；契约草稿 `.py` 本身只含字段名和任务参数 |

目前没有自动过期清理，请把交接目录纳入你们的保留策略。审计链能发现对中间记录的篡改，但**不能**发现整条链被重写；需要时请把链头哈希定期写到别处。

## 9. 接入自查

- [ ] 读取器：全量读取能看到效果涉及的每个字段（包括界面上看不到的字段）
- [ ] 读取器若支持下推：有 `scoped == plan.trim(full)` 的测试
- [ ] 契约：前置条件在生产数据上恰好命中 1 条；作用域覆盖被改记录及其子记录
- [ ] 围栏：`writes` 覆盖任务需要的每个写请求；执行器读取 `fence.drain()`
- [ ] 交接：`Handoff.link` 指向业务界面；截图目录有保留策略
- [ ] 审计：`AuditLog` 文件纳入备份，`step-rl txn audit <file>` 定期校验
