<div align="center">

<img src="docs/assets/banner.jpg" alt="Step-RL Studio — verifier-driven browser agent" width="100%">

<br/>

[![CI](https://github.com/ShaneLiu04/Step-RL/actions/workflows/ci.yml/badge.svg)](https://github.com/ShaneLiu04/Step-RL/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%E2%80%933.12-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Playwright](https://img.shields.io/badge/Playwright-Edge%20%7C%20Chromium-2EAD33.svg?logo=playwright&logoColor=white)](https://playwright.dev/)
[![FastAPI](https://img.shields.io/badge/Studio-FastAPI%20%2B%20WebSocket-009688.svg?logo=fastapi&logoColor=white)](step_rl/console/)
[![AR036](https://img.shields.io/badge/AR036-false%20success%2073%25%20%E2%86%92%200%25%20%C2%B7%20n%3D2700-22C55E.svg)](docs/results/AR036_report.md)
[![Unified suite](https://img.shields.io/badge/Unified%20suite-30%2F30%20%C2%B7%200%20LLM-22C55E.svg)](#实测结果)
[![AR037](https://img.shields.io/badge/AR037-django--helpdesk%20%C2%B7%20unmodified%20%C2%B7%20false%20success%2080%25%20%E2%86%92%200%25-22C55E.svg)](docs/results/AR037_report.md)
[![AR038](https://img.shields.io/badge/AR038-zero--compensator%20start%20%C2%B7%20scoped%20reads%2049%C3%97%20%C2%B7%20hand--off-22C55E.svg)](docs/results/AR038_report.md)
[![Tests](https://img.shields.io/badge/pytest-769%20passed-22C55E.svg)](tests/)
[![License: PolyForm Strict 1.0.0](https://img.shields.io/badge/License-PolyForm%20Strict%201.0.0%20%C2%B7%20%E7%A6%81%E6%AD%A2%E5%95%86%E7%94%A8-d73a49.svg)](#许可证源码公开禁止商用禁止剽窃)

**让任何浏览器 Agent 的写操作，变成可验证、可回滚、可审计的事务。**

[30 秒看懂](#30-秒看懂) · [问题](#问题浏览器-agent-看不见自己写坏了什么) · [证据](#证据2700-次真实浏览器试验) · [三个机制](#三个机制) · [五分钟接入](#五分钟接入) · [适用边界](#适用与不适用) · [与 browser-use / RPA 的关系](#与-browser-use--playwright-mcp--rpa-的关系) · [与 NeoAgent 的分工](#与-neoagent-的分工) · [全部演示](#演示一览) · [快速开始](#快速开始) · [许可证](#许可证源码公开禁止商用禁止剽窃)

</div>

## 30 秒看懂

<div align="center">

<img src="docs/assets/txn-shell.gif" alt="可验证事务：改版多出的按钮 → 已补偿；提示成功但没写进去 → 重试后提交；同名工单 → 拒绝执行；隐藏字段被改 → 升级给人" width="100%">

<sub>▶ 4 个真实场景，同一个朴素执行者：改版后多了一个按钮 → <b>已补偿</b>；提示成功其实没写进去 → <b>重试后提交</b>；两张同名工单 → <b>拒绝执行，零动作</b>；表单悄悄改了隐藏字段 → <b>升级给人</b>。<br/>截图是无头 Edge 的真实画面，每条字幕由事务外壳返回的 <code>TxnResult</code> 打印（<code>scripts/showcase/make_txn_demo.py</code>）。</sub>

</div>

## 问题：浏览器 Agent 看不见自己写坏了什么

浏览器 Agent——LLM 逐步决策、browser-use、RPA 录制回放、手写脚本——判断“成功”的依据都是界面：按钮点到了、绿色提示条出现了、页面跳转了。可写操作的真实结果在业务数据里，界面看不见：

| 界面告诉执行者 | 业务数据里其实 |
|---|---|
| “保存成功” | 没写进去（丢写），或者 0.8 秒后才落库（慢提交） |
| “保存成功” | 写进去了，还顺手把一个界面上看不到的字段重置了 |
| “保存成功” | 一个表单两处修改，只生效了一处 |
| “添加成功” | 写了两条（重复提交） |
| 点到了“保存” | 改版后第一个带“保存”的按钮是“保存并关闭”，工单被关了 |
| 找到了目标 | 同名记录有两条，改的是另一条 |

**Step-RL 站在执行者外面，用业务系统的真实状态给每一次写操作签收**：做对了就提交；做错了就按差分逐项撤回，并验证确实回到了原状；撤不回就交给人；意图有歧义就一步都不做。

## 证据：2,700 次真实浏览器试验

同一个朴素执行者（按可见文字找目标、点第一个匹配、相信提示条），同一组配对任务，在自建的 IT 服务台上分别注入 8 类故障或不注入故障；独立裁判直接读取服务器进程内存储判定终态，不经过读接口。5 种做法 × 9 种场景，每格 n=60。

| 做法 | 达成正确终态 | 假成功 | 静默损坏 | 残留损坏 | 升级给人 | 无故障耗时 |
|---|---|---|---|---|---|---|
| **A** 相信执行者自述 | 27% <sub>[23%, 31%]</sub> | 73% <sub>[69%, 77%]</sub> | 60% <sub>[56%, 65%]</sub> | 60% <sub>[56%, 65%]</sub> | 0 | 0.68 s |
| **B** 执行后重读状态，检查目标字段 | 27% <sub>[23%, 31%]</sub> | 48% <sub>[43%, 52%]</sub> | 48% <sub>[43%, 52%]</sub> | 60% <sub>[56%, 65%]</sub> | 0 | 0.78 s |
| **C** 可验证事务 | 40% <sub>[35%, 44%]</sub> | **0% <sub>[0%, 1%]</sub>** | **0% <sub>[0%, 1%]</sub>** | **0% <sub>[0%, 1%]</sub>** | 60 | 0.84 s |
| **D** 可验证事务 + 重试 1 次 | **77% <sub>[73%, 81%]</sub>** | **0% <sub>[0%, 1%]</sub>** | **0% <sub>[0%, 1%]</sub>** | **0% <sub>[0%, 1%]</sub>** | 60 | 0.83 s |
| **G** 消融：帧条件不限定范围 | 27% <sub>[23%, 31%]</sub> | 0% <sub>[0%, 1%]</sub> | 0% <sub>[0%, 1%]</sub> | 12% <sub>[10%, 16%]</sub> | 60 | 0.90 s |

<sub>8 类含故障场景合计，每行 480 次；方括号为 Wilson 95% 区间。假成功 = 报告成功但终态不正确；静默损坏 = 报告成功且数据被改坏；残留损坏 = 数据被改坏且没有交给人。完整报告 [AR036_report.md](docs/results/AR036_report.md) · 原始数据 [JSON](docs/results/AR036_txn_eval.json) · 审计链 1620 条记录，哈希链校验通过 · 复现 `step-rl txn-eval --trials 60 --workers 6`。</sub>

怎样读这张表：

- **B 的问题不是没验证，而是只验了目标。** 重复提交、隐藏字段被重置、改错同名记录时，目标字段确实“对了”，B 照样报告成功。从 B 到 C 的差距全部来自帧条件和后端唯一定位。
- **C 追求的不是“更多成功”，而是“不再假装成功”。** 丢写、部分写入、重复提交之后，C 停在干净的原状并如实报告，所以它的正确终态只有 40%；加一次重试（D）就到 77%，且假成功仍为 0。
- **G 是我们对自己的批判。** 帧条件如果盯着整个系统，同事恰好同时改了另一张工单，也会被当成副作用“补偿”掉——抹掉别人的合法工作（并发场景 60/60 次全部如此）。限定范围后（C/D），范围外的变化只记录、不回退。
- **局限要说在前面。** 故障是合成的，系统是自建的，执行者是确定性脚本，所以每格结果几乎全有或全无：这是**机制检验**（某类错误能不能被拦住），不是效果量估计；合计比例取决于故障配比，不能外推到真实系统。隐藏字段被覆盖时界面没有改回它的控件，C/D 只能升级给人——这是刻意保留的真实限制，不是待修的缺陷。

## 外部有效性：AR037 · 在未修改的开源工单系统上重做

上面的 2,700 次试验，系统和故障都是作者自建的。AR037 换了一个作者不控制的系统：**django-helpdesk 2.6.2**（PyPI 原样安装，**未修改任何一行上游代码**），每个工作者起一个真实的 `runserver` 和一个真实 Edge。

| 条件 | 达成正确终态 | 假成功 | 静默损坏 | 残留损坏 | 不可逆伤害（重复邮件 / 非请求人收件） |
|---|---|---|---|---|---|
| **A** 信任自述 | 20% <sub>[14%, 27%]</sub> | 80% <sub>[73%, 86%]</sub> | 80% <sub>[73%, 86%]</sub> | 80% <sub>[73%, 86%]</sub> | 40% <sub>[33%, 48%]</sub> |
| **B** 只验效果 | 20% <sub>[14%, 27%]</sub> | 80% <sub>[73%, 86%]</sub> | 80% <sub>[73%, 86%]</sub> | 80% <sub>[73%, 86%]</sub> | 40% <sub>[33%, 48%]</sub> |
| **S** AR036 外壳 | 20% <sub>[14%, 27%]</sub> | 40% <sub>[33%, 48%]</sub> | 40% <sub>[33%, 48%]</sub> | 59% <sub>[51%, 67%]</sub> | 39% <sub>[32%, 47%]</sub> |
| **C** AR037 外壳 | 80% <sub>[73%, 86%]</sub> | **0%** <sub>[0%, 2%]</sub> | **0%** <sub>[0%, 2%]</sub> | **0%** <sub>[0%, 2%]</sub> | **0%** <sub>[0%, 2%]</sub> |
| **D** AR037 外壳 + 重试 | 80% <sub>[73%, 86%]</sub> | **0%** <sub>[0%, 2%]</sub> | **0%** <sub>[0%, 2%]</sub> | **0%** <sub>[0%, 2%]</sub> | **0%** <sub>[0%, 2%]</sub> |

<sub>脚本执行者；5 类有干扰场景合计，每格 n=30，共 600 次有干扰的真实浏览器试验（A/B 共用一次运行，S/C/D 各一次）；无干扰对照 30 次 × 5 条件，全部 100% 正确完成。“达成”不计入同名工单场景的正确拒绝（该场景正确结局是不改任何数据，C/D 在其中 30/30 不改数据）。完整报告 [AR037_report.md](docs/results/AR037_report.md) · 数据 [JSON](docs/results/AR037_helpdesk_eval.json) · 审计链 545 条，哈希链校验通过。</sub>

几点读法：

- **场景全部来自上游真实行为或系统外的环境事件**：两位客户都提交了 “VPN not connecting”（同名工单）；坐席打开工单后，另一个系统通过 REST API 改了优先级或负责人，而上游回复表单会用隐藏字段把旧值提交回去（丢更新）；网关在服务器已保存后返回 504，执行器重试。没有往服务器注入任何故障。
- **AR036 的外壳（S）在这里看不见丢更新。** 隐藏字段把旧值写回去，前后快照的差分为零，所以 S 把它报告为成功；C 在执行期间后台观察，看到了他人的修改，基线归因后只修复执行者造成的多余改动。
- **同名工单靠写入围栏挡住。** 围栏在浏览器路由层只放行声明过的写请求（路径绑定到已解析的工单主键），其余返回 409，所以错误工单从未被改动（S 仍有 29/30 残留损坏）。
- **不可逆伤害是 AR037 的核心。** 重复回复和发给非请求人的邮件撤不回。在网关场景里，围栏对回复写入的次数预算为 1：第一次提交放行，执行者重试的第二次提交被 409 拦下，所以 C/D 30/30 没有重复回复、没有重复邮件。（504 是在浏览器路由层模拟的，报告里写明。）

**LLM 执行者（Qwen3-1.7B，本地 CPU）：** 正面对比的 LLM 臂见 [AR037 报告 §2](docs/results/AR037_report.md)。结论先说：这个小模型**完不成这套界面任务**——4 类有干扰场景 × 3 次，正确完成 0 次；不套壳时它留下了 3 次残留损坏（A）、2 次假成功（B），套壳（C）0 次残留损坏（每格 n=3，只能当信号看）。它在无干扰场景里也常常用完 10 步仍未完成，并留下部分写入，因此它不能证明“事务层对 LLM 有效”，只能说明事务层在执行者失败时把损坏拦住了。更大的模型（8B 及以上）在本机 CPU 上不可行；端点可通过 `STEP_RL_LLM_URL` 替换。browser-use 未运行，原因相同（没有可用的强模型或 API）。

**访谈未做。** “状态可读、写只能走界面”的流程是否真实存在，需要 3–5 位业务流程负责人确认。[访谈工具包](docs/validation/INTERVIEW_KIT.md) 已写好（假设、证伪条件、脚本、记录表），状态标注为**未执行**；[二手资料](docs/validation/DESK_RESEARCH.md) 分级标注，且明确不是访谈。

复现：`step-rl helpdesk-eval --executor scripted --trials 30 --workers 4`（需要 `STEP_RL_HELPDESK_PYTHON` 或 `../venvs/helpdesk`，见 [integrations/django_helpdesk](integrations/django_helpdesk/)）。

## 接入成本与人机交接：AR038

AR037 证明了外壳有效，但接入要写读取器、契约、补偿器三样东西，停下来时只给人一段 JSON。AR038 处理的是“第一次用”和“停下来之后”：

| 改动 | 做了什么 | 实测 |
|---|---|---|
| **一级接入：只配契约 + 写入围栏** | 不写补偿器；验证不过就停在原地，带交接包升级给人 | django-helpdesk 上 5 类干扰 × 30 次：假成功 **0/150**、静默损坏 **0/150**、不可逆伤害 **0/150**；60 次丢更新全部升级，60/60 带现场截图与浏览器会话（[报告](docs/results/AR038_report.md)）。代价：这 60 次要人处理，二级接入（加补偿器）的 C 条件会自动修好 |
| **ReadPlan 主键范围下推** | 定位目标后，外壳只要求读取作用域内的记录；读取器不接参数时照常全量 | 真实 REST API，1000 张工单：全量 **14,487 ms / 80 次请求** → 下推 **297 ms / 1 次请求**；12 张时 35 → 14 ms（[数据](docs/results/AR038_pushdown.json)）。下推结果与“全量再裁剪”逐条相等（测试守护） |
| **`step-rl txn record`** | 人正确地做一遍，生成契约草稿（效果、前置条件、作用域、围栏写入、忽略字段），并在录制本身上自检 | 在内置工单系统上用真实 Edge 录制，草稿在一个全新实例上重放为 `committed`（围栏开启，只放行录到的写请求）；尚未在第三方系统上录制 |
| **写入围栏会说话** | 被拦的写返回 JSON 409 / 说明页 + `X-Step-RL-Fence` 头；`fence.drain()` 把每条拦截原因只交给执行器一次 | 由单元测试与真实浏览器测试覆盖；LLM 执行器读到说明后是否少重试，尚未实验 |
| **交接包 HandoffBundle** | 一句话标题、逐字段改动（枚举翻成人话）、业务界面深链接、候选记录、现场截图、`step-rl txn takeover` 接管保留的浏览器会话 | 同名目标可以当场选择，而不是直接拒绝 |
| **Studio 事务观察台** | 实时画面、契约、事件流、字段差分、外壳结局与独立裁判并排；消歧、截图、接管、审计回放 | 8 个内置场景，真实 Edge |
| **第一印象** | `pip install step-rl` 零第三方依赖（浏览器 / Studio / 训练是 extras）；安装包不再往 site-packages 写数据；`Ref` 外键 `"3"` 与 `3` 对齐，字面量类型不符时给出提示 | 精简环境里 `doctor` 正常退出，`studio` 给出一行安装命令 |

接入步骤、读取器写法与自查表见 **[接入指南](docs/INTEGRATION_GUIDE.md)**；规格见 [AR038](specs/changes/AR038-integration-cost-and-handoff/)。

## 三个机制

| 机制 | 做法 | 拦住了什么 | 为什么常见做法拦不住 |
|---|---|---|---|
| **带帧条件的状态契约** | 契约声明“应该发生的效果”，并隐含“范围内其余一切不变”；验证时对前后快照做字段级差分，任何没有被效果解释的变化都是违约 | 重复提交、隐藏字段被重置、改版误点导致的额外状态变化 | 常见验证只检查目标是否达成。帧条件来自形式化方法里的 frame problem，这里把它变成一次可执行的差分 |
| **后端锚定的目标解析** | 前置条件在后端快照上解析目标，必须恰好 1 条才放行，并把主键绑定给效果与补偿；多义就拒绝，执行者一次都不调用 | 同名记录、推荐位、分页造成的改错对象 | 界面上按文字找目标，“第一个匹配”是谁取决于排序；执行者自己不会知道改错了 |
| **按差分补偿，并验证复原** | 违约时把实际差分交给补偿器逐项撤回（按记录主键锚定，候选 ≠ 1 就拒绝）；补偿后再读一次快照，必须与开始前一致才算复原，否则升级给人 | 半成品状态、补偿本身失败、界面无法撤回的修改 | 重试会在半成品上叠加写入；Saga 通常只撤回“自己记得做过的步骤”，看不见执行者之外的副作用 |

另有两项工程保证：**落库等待**（目标未达成时在超时内轮询，处理慢提交；已经发生的损坏不会因等待而消失，所以副作用一旦稳定就提前结束）和**哈希链审计**（每次事务的意图、差分、判决、补偿写成一条带前序哈希的记录，任意篡改都能被 `verify_chain` 检出）。

## 五分钟接入

```python
from step_rl.txn import AuditLog, Contract, Exists, Ref, Scope, Updated, run_transaction

contract = Contract(
    intent="把「VPN 无法连接」指派给李娜",
    require=[Exists("tickets", {"title": "VPN 无法连接"}, bind="t")],        # 后端恰好 1 条，否则零动作
    effects=[Updated("tickets", {"id": Ref("t")}, set={"assignee": "李娜"})],
    scope=[Scope("tickets", {"id": Ref("t")}), Scope("comments", {"ticket_id": Ref("t")})],
    ignore=("updated_at",),
)
result = await run_transaction(
    contract,
    executor=my_agent,          # 任意执行者：async (bindings) -> Claim(success, detail)
    read_state=read_snapshot,   # 只读：API / 只读库 / 报表 -> {集合: {主键: 记录}}
    compensator=undo_via_ui,    # 可选：拿到差分与开始前快照，逐项撤回
    max_attempts=2,
    audit=AuditLog("audit.jsonl"),
)
result.outcome          # committed · refused · no_effect · compensated · escalated
result.claim_mismatch   # 执行者的自述与事实不符
```

| 结局 | 含义 | 下一步 |
|---|---|---|
| `committed` | 契约满足，范围内没有任何其他变化 | 完成 |
| `refused` | 前置条件不成立（目标不存在或多义），执行者没有被调用 | 澄清意图 |
| `no_effect` | 契约未满足，数据没有变化 | 可以安全重试 |
| `compensated` | 违约，已逐项撤回并验证回到原状 | 可以安全重试或换执行者 |
| `escalated` | 违约且无法复原 | 交给人，审计记录里有残留差分 |

- `step_rl/txn/` 只依赖标准库，不含任何领域概念（由测试守护）。服务台和本地商城用同一组类表达：[`edge/transactions.py`](step_rl/edge/transactions.py) 把已有的技能模板接成执行者与补偿器，在真实商城上验证购物车改量。
- 参考实现：[`refsys/servicedesk.py`](step_rl/refsys/servicedesk.py)（读接口 + 只能走界面的写 + 故障注入）、[`refsys/servicedesk_agent.py`](step_rl/refsys/servicedesk_agent.py)（朴素执行者、主键锚定补偿器、独立裁判）。

## 适用与不适用

**适用**——状态可以读，但写只能或必须走界面：

- 不开放写 API 的 SaaS 和遗留系统（读可以走报表导出、只读库或查询接口）；
- 要求留下界面操作轨迹的合规流程；
- 一次业务动作横跨多个系统，任何一处半途失败都需要撤回。

**不适用**：

- 状态读不到的系统（例如公网电商）：没有真相来源，事务层无从签收——本仓库的京东适配器因此只做只读与 dry-run；
- 能直接用 API 写的系统：直接调 API，比任何浏览器方案都可靠；
- 开放式浏览、信息检索：没有写操作，就没有事务。

## 与 browser-use / Playwright MCP / RPA 的关系

不竞争，套在它们外面。执行者负责“去做”，事务层负责“做对了没有、做错了怎么撤”。

| | 执行者（browser-use · MCP · RPA · 脚本 · LLM） | Step-RL 事务层 |
|---|---|---|
| 成功依据 | 界面反馈、模型自述 | 业务系统读接口的前后快照差分 |
| 改错对象 | 看不见 | 后端唯一定位：多义即零动作 |
| 顺手改坏别的 | 看不见 | 帧条件：范围内任何未声明的变化都是违约 |
| 半途失败 | 停在中间态，或在中间态上重试 | 按差分补偿 → 验证复原 → 失败升级 |
| 同事同时在改 | 不涉及 | 范围外的变化只记录、不回退 |
| 审计 | 运行日志 | 哈希链：意图、差分、判决、补偿，篡改可检出 |

## 与 NeoAgent 的分工

[NeoAgent Studio](https://github.com/ShaneLiu04/NeoAgent) 是同一作者的另一个项目。两者共享一个信条——**不相信 AI 的自述，只相信可以机械验证的证据**——但管的是完全不同的对象：

| | NeoAgent Studio | Step-RL |
|---|---|---|
| 管的对象 | AI 写出来的 **代码变更** | AI（或任何执行者）在浏览器里做的 **业务写操作** |
| 闭环 | 需求 → 编码 → 评审 → CI → 金丝雀发布 → 线上反馈 → 新变更 | 前置解析 → 执行 → 快照差分 → 契约裁决 → 补偿 / 升级 → 审计 |
| 成功判据 | 阶段门禁、测试、SLO 与回滚信号 | 业务系统读接口里的真实状态 |
| 回滚的对象 | 一次发布 | 一次写操作在业务数据里留下的每一处变化 |
| 运行面 | 代码仓库、CI 流水线、发布系统 | 真实浏览器（Edge / Chromium）与业务系统 |
| 典型用户 | 研发团队、平台工程 | 业务流程自动化、合规审计、前置部署工程（FDE） |

一句话：**NeoAgent 治理“AI 怎样改代码”，Step-RL 治理“AI 怎样改业务数据”。** 两者目前独立发布、没有专门集成；`step-rl txn-eval` 与 `step-rl eval` 都输出机器可读的 JSON，可以作为任意 CI（包括 NeoAgent 的流水线步骤）里的验收命令。

## 关于名字

Step-RL 起步于一个强化学习浏览器 Agent 的研究（Step-GRPO、验证器奖励）。这段研究留下的最有价值的东西不是 RL，而是“成功只由后端状态判定”这条纪律，它演化成了今天的事务层。RL 训练栈保留在仓库里作为研究归档，不在任何运行路径上（由 [`tests/test_architecture_boundaries.py`](tests/test_architecture_boundaries.py) 守护）。整改的来龙去脉见 [价值批判](docs/VALUE_CRITIQUE.md) 与 [整改方案](docs/REMEDIATION_PLAN.md)。

## 演示一览

全部素材来自本地真实运行：事务演示与京东护栏 GIF 的每条字幕都由真实返回值生成，Studio 画面由 CDP 录制真实 Edge 会话，终端素材是真实命令输出。

<div align="center">

<img src="docs/assets/showcase-reel.gif" alt="Step-RL 总览：购物车事务 → 约束规划 → 布局自适应 → 失败驱动自愈 → 真实站点护栏 → CLI" width="100%">

<sub>▶ 执行者一侧的能力总览：6 段真实录制按章节抽帧（<code>scripts/showcase/make_reel.py</code>）</sub>

</div>

<table>
<tr>
<td width="50%" valign="top">
<b>① 购物车 → 订单事务</b> · Studio · ⏱ 15s<br/>
<sub>整体加倍 → 满 400 减 50 → 下单前人工确认 → 服务端订单 ¥1,196 / 实付 ¥1,146 · 11 个技能动作 · 0 LLM</sub><br/>
<img src="docs/assets/studio-order.gif" alt="购物车到订单事务" width="100%">
</td>
<td width="50%" valign="top">
<b>② 自由指令 + 约束规划</b> · Studio · ⏱ 12s<br/>
<sub>“预算 650 元，买无线充电器和蓝牙耳机各一件，并结算”→ TaskSpec → 技能执行 → 服务端验证</sub><br/>
<img src="docs/assets/studio-budget.gif" alt="自由指令与约束规划" width="100%">
</td>
</tr>
<tr>
<td width="50%" valign="top">
<b>③ 布局自适应</b> · Studio 深色 · ⏱ 9s<br/>
<sub>v3 布局：DOM 无 id、数量改为步进器；技能模板按实时控件能力生成动作（AR026：1/3 → 3/3）</sub><br/>
<img src="docs/assets/studio-layout-v3.gif" alt="布局自适应" width="100%">
</td>
<td width="50%" valign="top">
<b>④ 真实站点护栏</b> · 真实 Edge + 离线夹具 · ⏱ 20s<br/>
<sub>按 SKU 唯一定位 · 候选 ≠ 1 时零动作失败 · 金额只读应付区 · dry-run 点击与网络层拦截</sub><br/>
<img src="docs/assets/jd-guard.gif" alt="京东适配器安全护栏" width="100%">
</td>
</tr>
<tr>
<td width="50%" valign="top">
<b>⑤ step-rl CLI</b> · ⏱ 13s<br/>
<sub>doctor → run → eval：客户现场的体检、单任务与验证套件</sub><br/>
<img src="docs/assets/cli-step-rl.gif" alt="step-rl CLI" width="100%">
</td>
<td width="50%" valign="top">
<b>⑥ 证据实验室</b> · Studio · ⏱ 12s<br/>
<sub>归档评测的真实数字：30/30 · 0 LLM、消融对比、AR 价值账本、AR011 30 场景运行格</sub><br/>
<img src="docs/assets/studio-tour.gif" alt="Studio 证据实验室" width="100%">
</td>
</tr>
<tr>
<td width="50%" valign="top">
<b>⑦ 失败驱动自愈（AR034 原始帧）</b> · 真实 Edge + Qwen3-0.6B<br/>
<sub>无自愈两次都调用 LLM；自愈组第 1 次 LLM 兜底并归纳，第 2 次 0 LLM、0.84 s</sub><br/>
<img src="docs/images/ar034_demo.gif" alt="AR034 自愈" width="100%">
</td>
<td width="50%" valign="top">
<b>⑧ 事务原始帧（AR028）</b> · 真实 Edge<br/>
<sub>购物车 p3×1、p4×1 → 数量加倍 + 满 400 减 50 → 订单 total ¥1196 / paid ¥1146</sub><br/>
<img src="docs/images/ar028_demo.gif" alt="AR028 购物车到订单" width="100%">
</td>
</tr>
</table>

## 执行者之一：技能模板与失败驱动自愈

事务层不关心执行者是谁。本仓库自带的执行者是一套 **技能模板 + 控件适配**（早期文档称“编译技能”）：覆盖到的任务 0 次 LLM 调用；未覆盖的交给端侧 LLM 兜底一次，验证器确认成功后归纳为新模板，失败的模板按成功率降级。它是执行者之一，不是本项目的核心主张——“LLM 一次、之后确定性回放”已是行业方向（理由见 [价值批判 P2 与 P9](docs/VALUE_CRITIQUE.md)）。

```mermaid
flowchart LR
    I["自然语言指令"] --> P["约束规划<br/>TaskSpec"]
    P --> C{"技能模板<br/>能覆盖？"}
    C -- 能 --> S["技能执行<br/>0 LLM · 确定性"]
    C -- 不能 --> L["端侧 LLM 兜底<br/>录制轨迹"]
    S --> V{"验证器 Φ<br/>读后端状态"}
    L --> V
    V -- 成功 --> R["返回结果 + 审计"]
    V -- "成功且来自 LLM" --> N["参数化归纳<br/>注册新技能"]
    N -.下一次.-> C
    V -- 失败 --> D["Saga 补偿回滚<br/>技能降级 / 淘汰"]
```

这个闭环有三个缺一不可的部件，也是本项目与“再包一层 LLM”的根本区别：

| 部件 | 作用 | 没有它会怎样 |
|---|---|---|
| **验证器 Φ**（`compute_progress`） | 只读后端状态判分；训练奖励、运行时检查点、评测、审计共用同一个 Φ | 只能相信模型自述“完成了”，归纳出来的技能可能是错的 |
| **编译 / 归纳技能** | 按实时控件能力生成动作；LLM 成功轨迹被参数化为新技能 | 每次都要重新调用 LLM，成本与延迟不随使用下降 |
| **统计与淘汰 + 事务补偿** | 技能按成功率排序、失败降级；购物车 / 订单变换带预检与 Saga 回滚 | 坏技能会持续造成半成品状态 |

真实证据（AR034，Qwen3-0.6B + 真实 Edge，同一个“移除商品”任务，无 mock）：

| 运行 | LLM 步数 | tokens | 耗时 |
|---|---|---|---|
| 无自愈 · 第 1 次 / 第 2 次 | 4 / 4 | 1142 / 1142 | 24.8 s / 24.6 s |
| 自愈 · 第 1 次（LLM 兜底 → 验证成功 → 归纳 `induced_remove`） | 4 | 1142 | 24.5 s |
| 自愈 · 第 2 次（直接复用技能） | **0** | **0** | **0.84 s** |

报告见 [AR034_report.md](docs/results/AR034_report.md)。

## 浏览器 Agent 的六个硬问题

把 LLM 接上浏览器并不难，难的是让它在同一类业务上 **跑一千次都对、每次都便宜、出错能复原、危险动作不会发生**。下表是 Step-RL 对每个问题的回答，每一行都指向代码与可复现的证据：

| 硬问题 | 常见做法 | Step-RL 的做法 | 证据 | 代码 |
|---|---|---|---|---|
| **看**：页面巨大、DOM 每次都变 | 整页 HTML / 无障碍树 / 截图喂给 LLM | 只观测可交互元素并按任务关键词打分剪枝（默认 ≤24 个）；语义句柄 `data-eid` 替代易失效的 selector；MutationObserver 驱动的观测缓存 | DOM churn 1.0：selector 0% vs 语义接口 100%（EX002）；观测往返 −62.7%（AR025） | `edge/browser.py` · `edge/observation.py` |
| **做**：模型可能输出任意动作 | 把全部浏览器工具暴露给 LLM | 白名单 6 个动作（`click · type · goto · scroll · wait · finish`），导航只限目标主机；技能模板按实时控件能力（输入框 / 步进器 / 按钮）生成动作 | v3 无 id 布局：固定模板 1/3 → 控件适配 3/3（AR026） | `browser.py::ACTION_WHITELIST` · `edge/capability.py` · `edge/skill_library.py` |
| **判**：什么才算完成 | LLM 看最后一屏自述“已完成” | 验证器 Φ 读后端状态；写操作再由事务层做前后快照差分与帧条件裁决 | 去掉 Φ 观测后成功率 100% → 33.3%（EX002 E3，n=9）；9 类故障下假成功 73% → 0%（AR036，n=60/格） | `edge/verifier.py` · `txn/contract.py` |
| **复原**：半路失败留下脏状态 | 重试，或停在中间态 | 后端唯一定位（多义即零动作）+ 按差分补偿并验证复原，复原失败升级给人；技能失败按成功率降级 | 购物车 / 订单事务 baseline 0/3 → 3/3，故障回滚 compensated=2（AR027 · AR028） | `txn/transaction.py` · `edge/skill_stats.py` |
| **守**：不可逆动作 | 写在提示词里“不要下单” | 代码级门禁：下单前人工确认；真实站点 dry-run 下点击 / 导航 / 网络三层拦截；写操作唯一定位，否则零动作失败 | 京东离线夹具 96 个用例，危险控件 0 次误点击（AR035） | `console/` · `edge/adapters/jd.py` |
| **省**：第 1000 次和第 1 次一样贵 | 每次都完整调用大模型 | 覆盖到的任务 0 LLM；未覆盖的兜底一次后归纳；CPU-only 并发 | 30/30 · 0 LLM · 0 GPU，4 路并发 2.73×（AR011 · AR012）；24.5 s → 0.84 s（AR034） | `edge/skill_induction.py` · `edge/concurrency.py` |

### 一次任务在浏览器里发生了什么

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户 / Studio
    participant P as 约束规划
    participant K as 技能（编译 / 归纳）
    participant B as BrowserEnv（真实 Edge）
    participant S as 站点后端
    participant V as 验证器 Φ
    U->>P: “预算 650 元，买无线充电器和蓝牙耳机各一件并结算”
    P->>S: catalog() / promos()
    P-->>K: TaskSpec：目标与数量、预算、价格上限、缺货回退
    loop 子目标 search → product → cart → checkout
        K->>B: observe()：剪枝后的可交互元素 + 语义句柄
        K->>B: click / type / goto（白名单，限目标主机）
        B->>S: 真实 HTTP 请求
        V->>S: state()
        V-->>K: 子目标进度；未达成则换候选技能，仍未覆盖才 LLM 兜底
    end
    B-->>U: 不可逆动作前挂起，等待人工确认
    V->>S: state()：订单、优惠、实付
    V-->>U: 成功 / 失败 + 事件流与最终画面（审计回放）
```

## Step-RL Studio

iOS × Codex 设计语言的控制台：左侧导航与最近运行，中间是真实浏览器的实时画面，右侧是执行轨迹、服务端购物车与订单验证。深浅双色，零前端依赖（原生 JS + CSS）。

**事务观察台（AR038）**：选一个场景（正常、同名工单、误点“全部关闭”、隐藏字段被改、改版按钮、重复写入、丢写、同事并发），选一级 / 二级接入与围栏开关，就能看着外壳在真实 Edge 上工作：左边是执行器的实时画面，右边依次是契约（效果 + 帧条件）、事件流（解析 → 观察 → 每一次被放行或拦下的写 → 判决）、字段级差分（多余改动 / 缺失效果）、外壳结局与独立裁判是否一致。同名工单会停在“需要你来选”，候选写明差在哪个字段；停下的事务给出交接包，可以查看交接时的现场截图，一键在可见浏览器里接管。刷新页面会重新连上正在运行的会话；Studio 自己的事务也写进哈希链审计，可在审计回放页校验。

<table>
  <tr>
    <td width="50%"><img src="docs/assets/studio-approval.jpg" alt="approval gate"><br/><sub><b>人工确认门禁</b>：到达“提交订单”前挂起，展示服务端购物车与优惠</sub></td>
    <td width="50%"><img src="docs/assets/studio-order-done.jpg" alt="verified order"><br/><sub><b>服务端验证</b>：订单号、总额、优惠、实付全部来自服务端</sub></td>
  </tr>
  <tr>
    <td><img src="docs/assets/studio-skills.jpg" alt="skill library"><br/><sub><b>技能库</b>：编译 / 事务 / 自愈归纳技能，附 AR 证据与技能记忆</sub></td>
    <td><img src="docs/assets/studio-evidence.jpg" alt="evidence lab"><br/><sub><b>证据实验室</b>：每个数字都来自归档的真实评测报告</sub></td>
  </tr>
  <tr>
    <td><img src="docs/assets/studio-audit.jpg" alt="audit replay"><br/><sub><b>审计回放</b>：每次运行的事件流与最终画面</sub></td>
    <td><img src="docs/assets/studio-dark-evidence.jpg" alt="dark evidence"><br/><sub><b>深色模式</b>：消融对比、AR 价值账本、30 场景热力格</sub></td>
  </tr>
</table>

<details>
<summary>更多截图：首页、指令输入、系统页、证据账本</summary>

<img src="docs/assets/studio-home.jpg" alt="home" width="49%"> <img src="docs/assets/studio-composer.jpg" alt="composer" width="49%">
<img src="docs/assets/studio-system.jpg" alt="system" width="49%"> <img src="docs/assets/studio-evidence-ledger.jpg" alt="ledger" width="49%">

</details>

## step-rl CLI

一个入口覆盖客户现场的完整动作：体检 → 运行 → 评测 → 隐私门禁（录屏见 [演示一览 ⑤](#演示一览)，完整输出见 [cli-step-rl.jpg](docs/assets/cli-step-rl.jpg)）。

| 命令 | 作用 |
|---|---|
| `step-rl doctor [--live] [--strict] [--json]` | 部署体检：依赖、浏览器、本地商城、输出目录、技能记忆、Studio 鉴权、训练栈、GPU、隐私门禁；`--live` 真实拉起浏览器 |
| `step-rl studio [--host] [--port]` | 启动 Studio（默认 `127.0.0.1:8765`）；没有 `CONSOLE_TOKEN` 时拒绝绑定非回环地址 |
| `step-rl run "<指令>"` / `--scenario <id>` | 单任务运行；场景模式打印每个动作、验证器谓词与服务端订单 |
| `step-rl eval --suite smoke\|unified` | 验证套件（6 / 30 场景），并发执行，输出 `results.json · summary.json · report.md` |
| `step-rl txn-eval [--trials N] [--workers W]` | 可验证事务实验：5 个条件 × 9 类故障 × n，真实浏览器 + 独立裁判，输出 Wilson 区间报告、JSON 与哈希链审计 |
| `step-rl helpdesk-eval [--runs F]` | 同一事务层在未修改的 django-helpdesk 上的对照实验（AR037 / AR038） |
| `step-rl txn record --url U --snapshot-url S` | 人做一遍任务，生成契约草稿并在录制上自检（AR038） |
| `step-rl txn takeover handoff.json` | 用执行器保留的浏览器会话在可见浏览器里接管停下的事务 |
| `step-rl txn audit FILE` | 校验审计哈希链，列出每条事务的结局与交接标题 |
| `step-rl scenarios` | 列出 Studio 场景及其证据来源 |
| `step-rl privacy-scan` | 扫描受版本控制的文件：工作站路径、私钥、API Key、URL 内凭据、本地私有词表 |

## 执行者侧的站点契约：SiteBackend

运行时对“站点”的全部依赖被收敛成 4 个方法（AR035）。本地商城、测试替身、未来的企业工单 / 审批系统都实现同一个契约：

```python
class SiteBackend(Protocol):
    def catalog(self) -> list[CatalogItem]: ...           # 可操作对象（商品 / 工单类型 / 物料）
    def promos(self) -> list[PromoInfo]: ...               # 规则约束（优惠 / 审批阈值）
    async def state(self) -> dict: ...                     # 验证器 Φ 的唯一输入
    async def cancel_order(self, order_id: str) -> dict: ...  # Saga 补偿
```

```python
from step_rl.edge.backend import InMemoryBackend
from step_rl.edge.planner import CatalogItem, plan_instruction
from step_rl.edge.runtime import run_task

backend = InMemoryBackend([CatalogItem(pid="t1", name="工单打印机", price=300, stock=5,
                                       keywords=("打印机",))])
spec = plan_instruction("买两件 工单打印机", backend.catalog(), backend.promos())
assert spec.targets == {"t1": 2}          # 规划直接使用后端目录，无需服务器与网络

result = await run_task(env, "买两件 工单打印机", model, tokenizer, backend=backend)
```

- `run_task` / `run_cart_transform` / `run_order_sequence` 都接受 `backend=`；不传时沿用本地商城，既有调用零修改。
- 后端目录在执行期间经 `contextvars` 作用域对验证器、层级分解、观测、技能归纳可见，`asyncio.gather` 与线程并发互不串扰；退出即复位。
- 核心 6 个模块不再 `import` 任何站点的商品表（由 AST 测试守护）。
- 证明方式：契约测试（内存后端与本地商城后端跑同一组用例）+ 本地商城 30/30 零回归。
- 写操作的验证不走这里，而是走领域无关的 [可验证事务层](#五分钟接入)：`SiteBackend.state()` 经 `edge/transactions.py::shop_snapshot` 变成快照，与服务台用同一组契约类。

## 真实站点：浏览器模式与安全护栏

真实站点通过站点适配器接入，统一提供三种浏览器模式：

| 模式 | 用途 | 说明 |
|---|---|---|
| `ephemeral` | 测试 / CI | 无痕上下文，默认无界面 |
| `persistent`（真实站点默认） | 手动登录一次，之后复用登录态 | profile 存在 `%LOCALAPPDATA%/StepRL/profiles/<site>`，不进仓库 |
| `cdp` | 接管你已打开的 Edge | 需显式开启；只允许本机端点；只关闭自己开的页面，从不关闭你的浏览器 |

京东适配器的写操作按“**唯一定位，否则零动作失败**”实现，dry-run 下另有三层拦截。[演示一览 ④](#演示一览) 是真实 Edge 在离线夹具页面上的录制，每条字幕都由适配器的真实返回值与点击计数生成（`python scripts/ar035_guard_demo.py`，`*.jd.com` 请求全部本地应答，不触达京东）：

| 护栏 | 拦住了什么 | 旧实现的问题 |
|---|---|---|
| 按 SKU 唯一定位 | 只改 / 只删目标商品行；推荐区、批量删除、清空购物车一律排除 | 改“第一个可见数量框”，可能改到搜索框；点“第一个删除”，可能清空购物车 |
| 零动作失败 | 候选数 ≠ 1 时先抛错再动作，点击 0 次 | 模糊匹配后照样点击 |
| 结算金额 | 只读“应付总额 / 实付款”区域 | 整页取最后一个 ¥，读到推荐位 ¥9999 |
| dry-run 点击拦截 | 完整可访问名（aria-labelledby、图标 alt、`input[type=image]`）+ 链接 href + 表单 action | 只看可见文字，“继续”→支付页的链接可以直接点 |
| 网络层兜底 | 危险导航以 204 取消（脚本弹窗不会被创建），非 GET 提交请求中止；cdp 下只作用于本会话页面 | 无 |
| 信号失败 | 读不到按钮信号时记为“未知”，不算“无提交按钮” | 吞异常后当作安全 |

```bash
# 只读 + 购物车 dry-run（永不提交订单 / 支付）：首次运行在弹出的 Edge 中手动登录
python scripts/ar029_jd_dryrun.py --browser-mode persistent --manual-login --query "数据线" \
    --cart-quantity 2 --remove-cart --sku <商品SKU>
```

脚本按 搜索 → 改量 → 移除 的顺序执行，改量与移除都只作用于 `--sku` 指定的商品行；另有 `--add-to-cart` · `--to-checkout` · `--orders` 等开关（`--help` 查看全部）。合规边界：单会话、动作间隔 ≥ 5 s、每次 ≤ 20 页、金额上限 200 元。

> 现状说实话：京东链路目前是 **只读 + 购物车 dry-run**，护栏由 96 个离线夹具用例验证；真实页面的 DOM 校准（需人工登录）尚未完成。登录与验证码永远由人完成，程序不做绕过。

## 快速开始

```bash
git clone https://github.com/ShaneLiu04/Step-RL.git && cd Step-RL
pip install -e ".[dev]"          # 开发全家桶：浏览器 · Studio · 测试工具（无需 torch / GPU）
# 只要事务核心：pip install step-rl（零第三方依赖）；按需加 [browser] / [studio] / [train]

step-rl doctor --live            # 1. 体检：浏览器能否被真实驱动
step-rl txn-eval --trials 10     # 2. 可验证事务：9 类故障下 5 种做法的对照（约 2 分钟）
step-rl eval --suite smoke       # 3. 6 个场景，真实浏览器 + 服务端验证
step-rl studio                   # 4. 打开 http://127.0.0.1:8765
```

- **Windows / 企业网络**：默认驱动系统 Edge（`STEP_RL_BROWSER_CHANNEL=msedge`），无需下载浏览器。
- **Linux / CI**：`playwright install --with-deps chromium` 后设置 `STEP_RL_BROWSER_CHANNEL=chromium`。
- **对外提供 Studio**：先设置 `CONSOLE_TOKEN`，前端用 `?token=...`，API 用 `X-Console-Token` 头。
- **训练栈（可选）**：`pip install -e ".[train]"`（torch · transformers · peft · trl）；推理服务 `.[serve]`，实验追踪 `.[track]`。
- **容器**：`docker compose up`，见 [Dockerfile](Dockerfile)。

## 实测结果

以下为本仓库在一台无 GPU 的 Windows 笔记本上、通过系统 Edge（headless）实测的结果，可用上面的命令复现：

| 检查 | 结果 |
|---|---|
| `step-rl doctor --live` | **READY** · 9 ok · 3 warn（未设令牌 / 训练栈可选 / 无 GPU）· 0 fail |
| `step-rl eval --suite smoke` | **6/6** · 0 LLM · 73 技能步 · 10 s（3 并发） |
| `step-rl txn-eval --trials 60 --workers 6` | **2,700 次**真实浏览器试验 · 635 s · 可验证事务假成功 **0/480**（Wilson 上界 1%）· 审计链 1,620 条完整（[报告](docs/results/AR036_report.md)） |
| `step-rl eval --suite unified` | **30/30** · 0 LLM · 276 技能步 · 40–52 s（4 并发，随机器负载）；与 AR011 归档结果一致 |
| `step-rl helpdesk-eval --executor scripted --trials 30` | **900 行**（750 次试验，含 5 类有干扰场景）· 未修改的 django-helpdesk 2.6.2 · 假成功 C/D **0/150**（A/B 120/150）· 审计链 545 条完整（[报告](docs/results/AR037_report.md)） |
| `step-rl helpdesk-eval --runs F --trials 30` | AR038 一级接入（零补偿器）· 180 次试验 · 326 s · 假成功 / 静默损坏 / 不可逆伤害 **0/150** · 60 次升级全部带交接包与现场截图 · 审计链 180 条完整（[报告](docs/results/AR038_report.md)） |
| `python scripts/ar038_pushdown_bench.py` | ReadPlan 下推，真实 django-helpdesk REST API：12 / 200 / 1000 张工单，全量 35 / 992 / 14,487 ms → 下推 14 / 67 / 297 ms，请求数 2 / 16 / 80 → 1（[数据](docs/results/AR038_pushdown.json)） |
| `pytest tests -q` | **769 passed**，3 skipped（可选依赖 transformers / imagehash；含 AR037 / AR038 真实 django-helpdesk + Edge 测试、Studio 事务观察台测试与 AR039 模型化 / 缺口测试）· `python scripts/pytest_shards.py -j 8` 分片并行 125 s（顺序运行上一次测得 383 s，加测试前） |
| `python scripts/mutation_probe.py -j 8` | AR039 变异探测，`txn` 8 个模块 314 个变异：首次诚实运行幸存 89 个（检出 72%），补测试后 0 个幸存（21 个靠超时检出）· 未变异对照组全部幸存。**测试是照着幸存者写的，这个数是调到饱和的，不是独立的质量度量**（[说明](docs/TESTING.md)） |
| `ruff check --no-cache step_rl tests scripts` | All checks passed |
| `step-rl privacy-scan` | CLEAN |
| AR035 语句覆盖（标准库 `sys.settrace` 测量） | `catalog_registry.py` 100% · `backend.py` 100% · `session.py` 90.6% · `jd.py` 86.5%（未覆盖行均为 AR035 之前的既有代码） |
| AR035 ST 验收 | 43 条用例：42 通过 · 0 失败 · 1 条真实京东用例待人工登录后执行（[st-cases.md](specs/changes/AR035-adapter-decoupled-runtime/st-cases.md)） |

<div align="center"><img src="docs/assets/quality-gates.jpg" alt="quality gates" width="80%"></div>

统一套件覆盖：9 个留出任务（v1）、8 条约束指令（预算 / 价格上限 / 最值 / 缺货回退 / 多商品）、2 个动态扰动（结算时缺货 / 涨价）、2 个表单错误修复，以及 v2 布局 + 每次观测随机化元素 ID 的 9 个任务。每个用例都用 **独立于运行时的期望规格** 判分。

> 评测边界：以上数字来自本仓库自带的本地商城与离线夹具，用来证明闭环与护栏；它们不是 WebArena / Mind2Web 等公开基准上的成绩，也不代表在任意公网站点上的成功率。

### 研究里程碑

样本量一栏是有意保留的：n<30 的结论只能说明“机制跑得通”，不能说明“比例可信”（见 [价值批判 P4](docs/VALUE_CRITIQUE.md#p4--统计量撑不起结论严重)）。

| 能力 | 真实证据 | 样本量 | 来源 |
|---|---|---|---|
| **可验证事务层** | 9 类故障下假成功 0%、静默损坏 0%（Wilson 上界 1%）；并发场景下全局帧条件会抹掉同事的修改，限定范围后不会 | **n=60 / 格，2,700 次** | [AR036](docs/results/AR036_report.md) |
| 层级分解 + 语义动作 | 单策略 77.8% → **100%**；DOM churn 1.0 下 selector 0%、语义接口 100% | n=9 | AR001–AR005 · EX002 |
| 验证器观测是结构必需 | 移除后 100% → **33.3%** | n=9 | EX002 E3 |
| 约束规划 | naive 0/8 → **8/8** | n=8 | AR006 · AR023 |
| 统一运行时 · CPU-first | 30/30 · 0 LLM · 0 GPU · 4 路并发 **2.73×** | n=30 | AR011 · AR012 |
| 观测缓存 | 往返 **−62.7%** · 耗时 −63.0% | 单套件 | AR025 |
| 布局自适应 | v3 固定模板 1/3 → **3/3** | n=3 | AR026 |
| 购物车 → 订单事务 | baseline 0/3 → **3/3** · 失败回滚 compensated=2 | n=3 | AR027 · AR028 |
| 失败驱动的技能自愈 | 一次 LLM 兜底 → 自动技能 → 下次 0 LLM（24.5 s → **0.84 s**） | n=1 任务 | AR019 · AR034 |
| 站点解耦 + 真实站点护栏 | 核心模块 0 处站点目录导入；JD 离线夹具 96 个用例全部通过，危险控件 **0 次误点击** | 96 个夹具 | AR035 |

完整推导、每次实验的数据与负结果见 **[研究账本](docs/RESEARCH_LEDGER.md)**；复现步骤见 [REPRODUCTION.md](docs/REPRODUCTION.md)。

## 架构

<div align="center"><img src="docs/assets/architecture.jpg" alt="Step-RL architecture" width="100%"></div>

```mermaid
flowchart TB
    subgraph TXN["可验证事务层 step_rl/txn（纯标准库）"]
        C1["契约：前置 · 效果 · 帧条件 · 范围"] --> T1["事务外壳<br/>落库等待 · 补偿 · 重试"]
        T1 --> A1["哈希链审计"]
    end
    EXE["任意执行者<br/>技能模板 · LLM · RPA · 脚本"] --> T1
    T1 -. 只读 .-> RD[("业务系统读接口")]
    subgraph Runtime["浏览器运行时 step_rl/edge"]
        PL["约束规划"] --> HD["层级分解"] --> SK["编译 / 归纳技能"]
        SK --> TX["事务 CTC · COT<br/>Saga 补偿"]
        PHI["验证器 Φ"]
        REG["目录注册表<br/>常驻层 + contextvars 作用域"]
    end
    BE["SiteBackend<br/>catalog · promos · state · cancel_order"] --> PL
    BE --> PHI
    BE --> REG
    SK --> ENV["BrowserEnv / 站点适配器<br/>ephemeral · persistent · cdp"]
    ENV --> WEB[("真实浏览器")]
    BE -.-> SYS[("本地商城 / 内存后端 / 企业系统 API")]
```

- **约束规划**把自然语言变成 `TaskSpec`（目标对象与数量、预算、价格上限、缺货回退、优惠券），目录来自 `SiteBackend`。
- **层级分解**拆成 search → product → cart → checkout 子目标；**技能模板**按实时控件能力生成动作，购物车 / 订单变换走事务并带补偿。
- **BrowserEnv** 通过 Playwright 驱动真实浏览器，只暴露白名单动作 `click · type · goto · scroll · wait · finish`，导航限制在目标主机。
- **验证器 Φ**（`compute_progress`）读取 `SiteBackend.state()`，既是运行时检查点，也是 VGDP 稠密奖励、Step-GRPO 的步级优势来源和评测判分。
- **自愈闭环**：未覆盖 → 端侧 LLM 兜底 → Φ 确认 → 参数化归纳 → 成功率统计与淘汰。

## FDE 工程化

从前置部署工程师的视角，本项目围绕七个问题做了系统化升级：**装得上**（可安装包 + extras、torch 延迟导入）、**跑得稳**（`doctor` 体检、系统浏览器、测试环境守护）、**证得明**（独立期望规格判分、验证套件、CI 真实浏览器 smoke）、**管得住**（人工确认、令牌、非回环保护、审计、隐私门禁、dry-run 网络层拦截）、**算得清**（0 LLM 主路径与成本曲线）、**接得快**（`SiteBackend` 契约 + 站点适配器 + 布局自适应编译）、**讲得清**（Studio + 证据实验室）。

详见 **[FDE_PLAYBOOK.md](docs/FDE_PLAYBOOK.md)**：岗位要求对照表、七个优化角度、借鉴的开源项目（browser-use、Stagehand、Playwright MCP、WebArena、Voyager、OpenHands、LangGraph、Temporal、TRL 等）及差异、本项目的独特价值和下一步路线。

## 已知局限与路线图

| 现状 | 下一步 |
|---|---|
| 服务台是自建参考系统，故障是合成的（AR036）；**AR037 已在未修改的 django-helpdesk 上重做**，但只有 1 类任务（回复并解决）、场景全部是确定性的 | 增加第二类任务与更多上游系统；把 AR037 场景的发生率与真实工单库对照（E1 后半） |
| 实验里的执行者是确定性脚本；LLM 臂只用了 1.7B 本地模型，完不成任务 | 换成能完成界面任务的模型（≥8B 或 API）后重跑 LLM 臂与 browser-use 对比（E3 后半）；端点可用 `STEP_RL_LLM_URL` 替换 |
| 访谈未做，“状态可读、写只能走界面”的流程真实性仍未确认 | 3–5 位业务流程负责人访谈，工具包见 [INTERVIEW_KIT.md](docs/validation/INTERVIEW_KIT.md)（E6，最高优先级） |
| 契约草稿可以录制生成（AR038），但只在内置工单系统上录过；草稿里的任务参数（例如回复正文）仍需人复核 | 在第三方系统上录制；从读接口 schema 推导默认范围；把审计列（`updated_by`）用作并发归因 |
| 一级接入（零补偿器）把丢更新交给人：AR038 中 60/150 次干扰试验需要人工处理 | 对高频升级类型补二级补偿器；统计真实工单库中这类升级的发生率 |
| 隐藏字段被覆盖时界面无法改回，只能升级给人 | 经审批的补偿通道（例如受控 API 回写），补偿仍需快照验证 |
| 技能模板（`skill_library`）仍以本地商城的页面结构为字面量 | 技能模板只作为执行者之一维护，不再扩展 |
| 京东只做只读 + 购物车 dry-run；护栏由离线夹具验证 | 人工登录后的真实页面 ST：校准 SKU 属性、推荐区规则、总额标签，并用脱敏真实 HTML 更新夹具 |
| 观测以 DOM / 可交互元素为主，没有视觉通道 | Canvas / 图片按钮等无 DOM 语义的控件：评估截图 + 元素对齐作为补充观测 |
| 自愈只覆盖非内置操作（AR034） | 归纳技能的跨任务泛化与淘汰阈值的在线调参 |
| 未在公开基准上评测 | 选取 WebArena 中有可读后端状态的子集，按同一个 Φ 口径报告 |
| `pytest-cov` 在内网源不可用 | 覆盖率以标准库 `sys.settrace` 测量并在 AR 记录中留证 |

## 项目结构

```
step_rl/
  txn/         可验证事务层（纯标准库）：快照差分、契约（前置 / 效果 / 帧条件 / 范围）、事务外壳、
               哈希链审计、唯一定位护栏、Wilson 区间
  refsys/      参考业务系统：IT 服务台（读接口 + 界面写 + 故障注入）、朴素执行者、主键锚定补偿器、独立裁判、实验编排
  edge/        浏览器运行时：本地商城、BrowserEnv、验证器、约束规划、技能模板、商城事务适配（transactions.py）、
               SiteBackend 契约（backend.py）、目录注册表（catalog_registry.py）、站点适配器（adapters/）
  console/     Step-RL Studio（FastAPI + WebSocket）与前端静态资源
  ops/         部署工具：doctor 体检、验证套件、隐私门禁
  cli.py       step-rl 命令入口
  training/ reward/ inference/ ...   研究归档：RL 训练栈（SFT · Step-GRPO · 奖励模型），不在任何运行路径上（由架构边界测试守护）
tests/         54 个测试文件：单元、真实浏览器集成、Studio、CLI、架构边界；fixtures/jd 为京东离线夹具
scripts/       实验脚本与展示素材生成（scripts/showcase/、ar0xx_demo_*.py）
specs/         AR / EX 规格（changes/ 进行中，archive/ 已归档：需求 · 设计 · 验收）
docs/          研究账本、FDE 手册、复现手册、安全评审、结果 JSON、展示素材
```

## 安全

- 不可逆动作（提交订单）可配置人工确认；审批结果写入审计。
- 动作白名单 + 导航主机限制；Studio 令牌鉴权，未设令牌时只允许回环地址。
- 真实站点 dry-run：危险点击 / 导航在代码层拦截，浏览器上下文另有网络层兜底；登录与验证码只由人完成；登录态 profile 与凭据存于用户目录，不进仓库。
- 每个会话的事件流与最终画面保存在 `outputs/studio/sessions/`（已 gitignore）。
- `step-rl privacy-scan` 在 CI 中阻断工作站路径、密钥、URL 凭据进入仓库；组织私有词表放在本地 `.privacy-terms`（已 gitignore），命中时只输出脱敏结果。
- 详见 [SECURITY_REVIEW.md](docs/SECURITY_REVIEW.md)。

## 生成展示素材

```bash
step-rl studio &                                   # Studio 必须在运行
node scripts/showcase/record.mjs                   # CDP 录制真实会话 → outputs/showcase/frames
python scripts/showcase/make_assets.py             # GIF / JPG / hero / 终端渲染 / 质量门禁 → docs/assets
python scripts/ar035_guard_demo.py                 # 京东护栏 GIF（真实 Edge + 离线夹具）→ docs/assets/jd-guard.gif
python scripts/showcase/make_reel.py               # 总览：从以上真实 GIF 抽帧并加章节条 → showcase-reel.gif
python scripts/showcase/make_txn_demo.py           # 可验证事务：真实服务台运行截图 + TxnResult 字幕 → txn-shell.gif
```

banner 与架构图由 `scripts/showcase/banner.html`、`architecture.html` 经无头浏览器渲染；终端素材来自真实命令输出，仓库路径会被替换为 `~/Step-RL`。

## 贡献

1. 新能力优先放入 `step_rl/edge/`，保持旧接口兼容；新站点实现 `SiteBackend`，不要在核心模块里引用站点数据。
2. 必须附带真实测试；不得提交未经验证的指标，展示素材的字幕必须来自真实运行结果。
3. 提交前：`ruff check --no-cache step_rl tests scripts && pytest tests -q && step-rl privacy-scan`。机器忙或想快一点：`python scripts/pytest_shards.py -j 8`；新增含计时的测试，请先用 `python scripts/flake_hunt.py <测试文件> --rounds 8` 在 CPU 饱和下跑一遍（方法与已知限制见 [docs/TESTING.md](docs/TESTING.md)）。
4. PR 说明动机、真实执行证据，以及对 `step-rl eval --suite unified` 的影响。
5. **贡献的授权**：版权人额外允许你为向本仓库提交 Issue / PR 而 fork 并修改代码（仅限此目的）。提交 PR 即表示你确认贡献为本人原创，并授予版权人以任何许可证（包括商业许可）使用、修改和再许可该贡献的权利。

## 许可证：源码公开、禁止商用、禁止剽窃

Step-RL 采用 **[PolyForm Strict License 1.0.0](LICENSE)**——PolyForm 系列里最严格的一种：源码公开可读，**只允许非商业使用，且不允许分发、不允许修改或基于本项目制作新作品**。它比 PolyForm Noncommercial（允许非商业分发与修改）更严格。

> 说明：这是一种“源码公开（source-available）”许可证，**不是 OSI 认证的开源许可证**——OSI 定义的开源必须允许商用与再分发。本项目公开源码是为了让人阅读、学习、复现与审查，而不是授权他人拿去用、改或卖。

| 允许（非商业目的） | 禁止 |
|---|---|
| 阅读、学习、研究源码与文档 | **任何商业用途**：营利产品或服务、付费交付、商业咨询或外包项目、对外收费的托管服务、在公司内部为营利业务使用 |
| 在本机运行、实验、测试与复现实验结果 | **分发**：转载、镜像、重新打包、上传到其他平台、作为数据集或课程资料再发布（GitHub 平台条款允许的站内 fork 除外） |
| 教育机构、公共科研机构、公益与政府机构的非商业使用 | **修改与衍生作品**：基于本项目改写、移植、二次开发、拆出模块另起项目（向本仓库提交 PR 除外，见 [贡献](#贡献)） |
| 在论文、报告、博客中讨论本项目，并按下方格式引用 | **剽窃**：把本项目或其任何部分（代码、设计、图表、演示素材、实验数据与结论）当作自己的成果用于论文、毕业设计、课程作业、竞赛、作品集、简历或产品 |
| 法律赋予的合理使用（fair use） | **再授权**：把许可转让或再授权给任何第三方；删除或篡改 `LICENSE` / `NOTICE` 中的版权声明 |

- **版权声明**：`Required Notice: Copyright (c) 2026 Shane Liu (https://github.com/ShaneLiu04/Step-RL)`，见 [`LICENSE`](LICENSE) 与 [`NOTICE`](NOTICE)。
- **违规后果**：首次收到书面通知后 32 天内未完全纠正，全部许可立即终止（LICENSE *Violations* 条款）；对专利主张的反诉同样会终止专利许可（*Patent Defense* 条款）。
- **商业授权或其他用途**：需要商用、分发、改编或集成到产品中，请先通过 [GitHub 仓库](https://github.com/ShaneLiu04/Step-RL) 联系版权人，取得单独的书面许可。
- **第三方依赖**：Playwright、FastAPI、Transformers、PEFT、TRL、Qwen 等依赖遵循各自的许可证，需单独安装，不受本许可证约束。
- **免责**：软件按“原样”提供，不附带任何担保（LICENSE *No Liability* 条款）。

> 本节是对 LICENSE 原文的中文摘要，不构成法律意见；如有冲突，以 [LICENSE](LICENSE) 英文原文为准。

### 引用

在论文、报告或文章中讨论本项目时，请引用：

```bibtex
@software{step_rl,
  author  = {Shane Liu},
  title   = {Step-RL: Verified Transactions for Browser Agent Writes},
  version = {4.20.0},
  year    = {2026},
  url     = {https://github.com/ShaneLiu04/Step-RL},
  note    = {PolyForm Strict License 1.0.0}
}
```

致谢 [Playwright](https://playwright.dev/)、[FastAPI](https://fastapi.tiangolo.com/)、[Transformers](https://github.com/huggingface/transformers)、[PEFT](https://github.com/huggingface/peft)、[TRL](https://github.com/huggingface/trl) 与 [Qwen](https://github.com/QwenLM/Qwen)。

<div align="center">

<img src="docs/assets/logo-256.png" alt="Step-RL" width="72">

**Verifiable success · Compiled skills · Human in the loop**

</div>
