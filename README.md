<div align="center">

<img src="docs/assets/banner.jpg" alt="Step-RL Studio — verifier-driven browser agent" width="100%">

<br/>

[![CI](https://github.com/ShaneLiu04/Step-RL/actions/workflows/ci.yml/badge.svg)](https://github.com/ShaneLiu04/Step-RL/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%E2%80%933.12-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Playwright](https://img.shields.io/badge/Playwright-Edge%20%7C%20Chromium-2EAD33.svg?logo=playwright&logoColor=white)](https://playwright.dev/)
[![FastAPI](https://img.shields.io/badge/Studio-FastAPI%20%2B%20WebSocket-009688.svg?logo=fastapi&logoColor=white)](step_rl/console/)
[![Unified suite](https://img.shields.io/badge/Unified%20suite-30%2F30%20%C2%B7%200%20LLM-22C55E.svg)](#实测结果)
[![Tests](https://img.shields.io/badge/pytest-527%20passed-22C55E.svg)](tests/)
[![License: PolyForm Strict 1.0.0](https://img.shields.io/badge/License-PolyForm%20Strict%201.0.0%20%C2%B7%20%E7%A6%81%E6%AD%A2%E5%95%86%E7%94%A8-d73a49.svg)](#许可证源码公开禁止商用禁止剽窃)

**会编译自己的浏览器 Agent：先验证，再执行，最后 0 LLM 复用。**

[演示一览](#演示一览) · [核心价值](#核心价值一次-llm-成功永久-0-llm-复用) · [六个硬问题](#浏览器-agent-的六个硬问题) · [与 MCP 浏览器的区别](#与-playwright-mcp--browser-use-的区别) · [与 NeoAgent 的分工](#与-neoagent-的分工) · [接入你的系统](#接入你自己的系统sitebackend-契约) · [真实站点护栏](#真实站点浏览器模式与安全护栏) · [快速开始](#快速开始) · [实测结果](#实测结果) · [许可证](#许可证源码公开禁止商用禁止剽窃)

</div>

<div align="center">

<img src="docs/assets/showcase-reel.gif" alt="Step-RL 总览：购物车事务 → 约束规划 → 布局自适应 → 失败驱动自愈 → 真实站点护栏 → CLI" width="100%">

<sub>▶ 约 30 秒看完整个项目：6 段真实录制按章节抽帧（<code>scripts/showcase/make_reel.py</code>）。<a href="#演示一览">全部 GIF 一览</a></sub>

</div>

---

Step-RL 是一个 **验证器驱动的浏览器 Agent 运行时**。它在真实浏览器（系统 Edge / Chromium）里完成长链路业务任务，并且只认 **后端状态** 作为成功依据：订单是否真的落库、优惠是否真的生效、购物车里是否真的是期望的商品与数量。

覆盖到的任务由 **编译技能** 执行：0 次 LLM 调用、0 tokens、确定性可复现。未覆盖的任务交给端侧 LLM 兜底一次，验证器确认成功后自动归纳为新技能，下一次就回到 0 LLM；技能失败则被统计、降级、淘汰。

> 一句话区分：大多数浏览器 Agent 是 **“LLM 每一步都在开车”**；Step-RL 是 **“LLM 只在没走过的路上开一次，之后由编译出来的技能开，验证器在终点验收”**。

## 演示一览

全部素材来自本地真实运行：Studio 画面由 CDP 录制真实 Edge 会话，终端素材是真实命令输出，京东护栏 GIF 的每条字幕都由适配器的真实返回值生成。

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
<sub>v3 布局：DOM 无 id、数量改为步进器；编译技能按实时控件能力生成动作（AR026：1/3 → 3/3）</sub><br/>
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

## 核心价值：一次 LLM 成功，永久 0 LLM 复用

大多数浏览器 Agent 把每一次任务都当成第一次：每一步都问 LLM，成功与否也由 LLM 自己判断。Step-RL 把这件事倒过来——**LLM 只负责“第一次”，验证器负责“算不算成功”，编译技能负责“以后每一次”**。

```mermaid
flowchart LR
    I["自然语言指令"] --> P["约束规划<br/>TaskSpec"]
    P --> C{"编译技能<br/>能覆盖？"}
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
| **做**：模型可能输出任意动作 | 把全部浏览器工具暴露给 LLM | 白名单 6 个动作（`click · type · goto · scroll · wait · finish`），导航只限目标主机；编译技能按实时控件能力（输入框 / 步进器 / 按钮）生成动作 | v3 无 id 布局：固定技能 1/3 → 自适应编译 3/3（AR026） | `browser.py::ACTION_WHITELIST` · `edge/capability.py` · `edge/skill_library.py` |
| **判**：什么才算完成 | LLM 看最后一屏自述“已完成” | 验证器 Φ 读后端状态；同一个 Φ 同时用作运行时检查点、训练奖励、评测判分与审计 | 去掉 Φ 观测后成功率 100% → 33.3%（EX002 E3） | `edge/verifier.py::compute_progress` |
| **复原**：半路失败留下脏状态 | 重试，或停在中间态 | 事务预检（不满足先失败、零动作）+ Saga 补偿回滚；技能失败按成功率降级 | 购物车 / 订单事务 baseline 0/3 → 3/3，故障回滚 compensated=2（AR027 · AR028） | `edge/runtime.py` · `edge/skill_stats.py` |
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

## 与 Playwright MCP / browser-use 的区别

Playwright MCP、browser-use、Stagehand 等项目把浏览器能力 **交给 LLM**：LLM 看页面快照、决定每一步、判断是否完成。它们擅长开放式浏览。Step-RL 解决的是另一个问题：**同一类业务任务要执行成千上万次，每次都要可验证、可审计、成本可控**。

| | LLM + 浏览器工具（MCP 等） | Step-RL |
|---|---|---|
| 谁决定下一步 | 每一步都由 LLM 决定 | 编译技能决定；LLM 只在未覆盖时兜底一次 |
| 谁判定成功 | LLM 看页面后自述 | 验证器读后端状态，独立于执行路径 |
| 第 1000 次的成本 | ≈ 第 1 次 | 0 LLM、毫秒到秒级（AR034：24.5 s → 0.84 s） |
| 页面改版 | 靠 LLM 重新理解 | 语义句柄 + 按控件能力重新编译；失败的技能被统计降级 |
| 失败后果 | 停在中间态 | 事务预检 + Saga 补偿回滚；技能降级 |
| 不可逆动作 | 依赖提示词约束 | 代码级门禁：人工确认、动作白名单、导航主机限制、dry-run 网络层拦截 |
| 部署 | 通常需要云端大模型 | 普通笔记本 + 系统 Edge + CPU；0.6B 端侧模型兜底 |

二者并不互斥：MCP 类工具完全可以作为 Step-RL 的“兜底执行器”，它的成功轨迹经 Φ 确认后同样能被归纳成技能。**Step-RL 的护城河不在“会操作浏览器”，而在“验证 → 编译 → 淘汰”这条让成本随使用递减的闭环。**

它 **不是** 什么：不是通用的开放网页浏览 Agent；对没有可读后端状态的站点（例如公网电商），它目前只做只读与 dry-run，详见 [真实站点](#真实站点浏览器模式与安全护栏)。最适合的场景是 **企业内部系统**——工单、审批、采购、ERP 表单——这些系统有 API 可以充当 Φ，任务高度重复，且每一步都需要审计。

## 与 NeoAgent 的分工

[NeoAgent Studio](https://github.com/ShaneLiu04/NeoAgent) 是同一作者的另一个项目。两者共享一个信条——**不相信 AI 的自述，只相信可以机械验证的证据**——但管的是完全不同的对象：

| | NeoAgent Studio | Step-RL |
|---|---|---|
| 管的对象 | AI 写出来的 **代码变更** | 浏览器里的 **业务任务** |
| 闭环 | 需求 → 编码 → 评审 → CI → 金丝雀发布 → 线上反馈 → 新变更 | 指令 → 约束规划 → 技能执行 → Φ 验证 → 归纳 / 降级淘汰 |
| 成功判据 | 阶段门禁、测试、SLO 与回滚信号 | 站点后端的业务状态（订单、购物车、优惠） |
| LLM 的位置 | 写代码与评审的主力，被门禁和账本治理 | 只在技能未覆盖时兜底一次，成功后被编译掉 |
| 运行面 | 代码仓库、CI 流水线、发布系统 | 真实浏览器（Edge / Chromium）与站点后端 |
| 典型用户 | 研发团队、平台工程 | 企业内部系统的重复操作、前置部署工程（FDE） |

一句话：**NeoAgent 治理“AI 怎样改代码”，Step-RL 解决“AI 怎样可靠地操作网页”。** 两者目前独立发布、没有专门集成；`step-rl eval --suite ...` 输出机器可读的 `summary.json`，可以作为任意 CI（包括 NeoAgent 的流水线步骤）里的端到端业务验收命令。

## Step-RL Studio

iOS × Codex 设计语言的控制台：左侧导航与最近运行，中间是真实浏览器的实时画面，右侧是执行轨迹、服务端购物车与订单验证。深浅双色，零前端依赖（原生 JS + CSS）。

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
| `step-rl scenarios` | 列出 Studio 场景及其证据来源 |
| `step-rl privacy-scan` | 扫描受版本控制的文件：工作站路径、私钥、API Key、URL 内凭据、本地私有词表 |

## 接入你自己的系统：SiteBackend 契约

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
- 证明方式：契约测试（内存后端与本地商城后端跑同一组用例）+ 本地商城 30/30 零回归。企业参考系统（用真实后端 API 充当 Φ）是下一个 AR。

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
pip install -e ".[dev]"          # 核心：fastapi · uvicorn · pydantic · playwright（无需 torch / GPU）

step-rl doctor --live            # 1. 体检：浏览器能否被真实驱动
step-rl eval --suite smoke       # 2. 6 个场景，真实浏览器 + 服务端验证
step-rl studio                   # 3. 打开 http://127.0.0.1:8765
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
| `step-rl eval --suite unified` | **30/30** · 0 LLM · 276 技能步 · 40–52 s（4 并发，随机器负载）；与 AR011 归档结果一致 |
| `pytest tests -q` | **527 passed**，3 skipped（可选依赖 transformers / imagehash） |
| `ruff check --no-cache step_rl tests scripts` | All checks passed |
| `step-rl privacy-scan` | CLEAN |
| AR035 语句覆盖（标准库 `sys.settrace` 测量） | `catalog_registry.py` 100% · `backend.py` 100% · `session.py` 90.6% · `jd.py` 86.5%（未覆盖行均为 AR035 之前的既有代码） |
| AR035 ST 验收 | 43 条用例：42 通过 · 0 失败 · 1 条真实京东用例待人工登录后执行（[st-cases.md](specs/changes/AR035-adapter-decoupled-runtime/st-cases.md)） |

<div align="center"><img src="docs/assets/quality-gates.jpg" alt="quality gates" width="80%"></div>

统一套件覆盖：9 个留出任务（v1）、8 条约束指令（预算 / 价格上限 / 最值 / 缺货回退 / 多商品）、2 个动态扰动（结算时缺货 / 涨价）、2 个表单错误修复，以及 v2 布局 + 每次观测随机化元素 ID 的 9 个任务。每个用例都用 **独立于运行时的期望规格** 判分。

> 评测边界：以上数字来自本仓库自带的本地商城与离线夹具，用来证明闭环与护栏；它们不是 WebArena / Mind2Web 等公开基准上的成绩，也不代表在任意公网站点上的成功率。

### 研究里程碑

| 能力 | 真实证据 | 来源 |
|---|---|---|
| 层级分解 + 语义动作 | 单策略 77.8% → **100%**；DOM churn 1.0 下 selector 0%、语义接口 100% | AR001–AR005 · EX002 |
| 验证器观测是结构必需 | 移除后 100% → **33.3%** | EX002 E3 |
| 约束规划 | naive 0/8 → **8/8** | AR006 · AR023 |
| 统一运行时 · CPU-first | 30/30 · 0 LLM · 0 GPU · 4 路并发 **2.73×** | AR011 · AR012 |
| 观测缓存 | 往返 **−62.7%** · 耗时 −63.0% | AR025 |
| 布局自适应编译 | v3 固定技能 1/3 → **3/3** | AR026 |
| 购物车 → 订单事务 | baseline 0/3 → **3/3** · 失败回滚 compensated=2 | AR027 · AR028 |
| 失败驱动的技能自愈 | 一次 LLM 兜底 → 自动技能 → 下次 0 LLM（24.5 s → **0.84 s**） | AR019 · AR034 |
| 站点解耦 + 真实站点护栏 | 核心模块 0 处站点目录导入；JD 离线夹具 96 个用例全部通过，危险控件 **0 次误点击** | AR035 |

完整推导、每次实验的数据与负结果见 **[研究账本](docs/RESEARCH_LEDGER.md)**；复现步骤见 [REPRODUCTION.md](docs/REPRODUCTION.md)。

## 架构

<div align="center"><img src="docs/assets/architecture.jpg" alt="Step-RL architecture" width="100%"></div>

```mermaid
flowchart TB
    subgraph Runtime["统一运行时 step_rl/edge"]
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
- **层级分解**拆成 search → product → cart → checkout 子目标；**编译技能**按实时控件能力生成动作，购物车 / 订单变换走事务并带补偿。
- **BrowserEnv** 通过 Playwright 驱动真实浏览器，只暴露白名单动作 `click · type · goto · scroll · wait · finish`，导航限制在目标主机。
- **验证器 Φ**（`compute_progress`）读取 `SiteBackend.state()`，既是运行时检查点，也是 VGDP 稠密奖励、Step-GRPO 的步级优势来源和评测判分。
- **自愈闭环**：未覆盖 → 端侧 LLM 兜底 → Φ 确认 → 参数化归纳 → 成功率统计与淘汰。

## FDE 工程化

从前置部署工程师的视角，本项目围绕七个问题做了系统化升级：**装得上**（可安装包 + extras、torch 延迟导入）、**跑得稳**（`doctor` 体检、系统浏览器、测试环境守护）、**证得明**（独立期望规格判分、验证套件、CI 真实浏览器 smoke）、**管得住**（人工确认、令牌、非回环保护、审计、隐私门禁、dry-run 网络层拦截）、**算得清**（0 LLM 主路径与成本曲线）、**接得快**（`SiteBackend` 契约 + 站点适配器 + 布局自适应编译）、**讲得清**（Studio + 证据实验室）。

详见 **[FDE_PLAYBOOK.md](docs/FDE_PLAYBOOK.md)**：岗位要求对照表、七个优化角度、借鉴的开源项目（browser-use、Stagehand、Playwright MCP、WebArena、Voyager、OpenHands、LangGraph、Temporal、TRL 等）及差异、本项目的独特价值和下一步路线。

## 已知局限与路线图

| 现状 | 下一步 |
|---|---|
| 编译技能库（`skill_library`）仍以本地商城的页面结构为字面量；内存后端上的“规划 + 验证”已解耦，“执行”尚未 | 企业参考系统：用真实后端 API 充当 Φ，验证技能在第二个系统上的编译与归纳 |
| 京东只做只读 + 购物车 dry-run；护栏由离线夹具验证 | 人工登录后的真实页面 ST：校准 SKU 属性、推荐区规则、总额标签，并用脱敏真实 HTML 更新夹具 |
| 观测以 DOM / 可交互元素为主，没有视觉通道 | Canvas / 图片按钮等无 DOM 语义的控件：评估截图 + 元素对齐作为补充观测 |
| 自愈只覆盖非内置操作（AR034） | 归纳技能的跨任务泛化与淘汰阈值的在线调参 |
| 未在公开基准上评测 | 选取 WebArena 中有可读后端状态的子集，按同一个 Φ 口径报告 |
| `pytest-cov` 在内网源不可用 | 覆盖率以标准库 `sys.settrace` 测量并在 AR 记录中留证 |

## 项目结构

```
step_rl/
  edge/        运行时核心：本地商城、BrowserEnv、验证器、约束规划、编译技能、事务、
               SiteBackend 契约（backend.py）、目录注册表（catalog_registry.py）、站点适配器（adapters/）
  console/     Step-RL Studio（FastAPI + WebSocket）与前端静态资源
  ops/         部署工具：doctor 体检、验证套件、隐私门禁
  cli.py       step-rl 命令入口
  training/ reward/ inference/ ...   可选训练栈（SFT · Step-GRPO · 奖励模型）
tests/         50 个测试文件：单元、真实浏览器集成、Studio、CLI；fixtures/jd 为京东离线夹具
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
python scripts/showcase/make_reel.py               # 首屏总览：从以上真实 GIF 抽帧并加章节条 → showcase-reel.gif
```

banner 与架构图由 `scripts/showcase/banner.html`、`architecture.html` 经无头浏览器渲染；终端素材来自真实命令输出，仓库路径会被替换为 `~/Step-RL`。

## 贡献

1. 新能力优先放入 `step_rl/edge/`，保持旧接口兼容；新站点实现 `SiteBackend`，不要在核心模块里引用站点数据。
2. 必须附带真实测试；不得提交未经验证的指标，展示素材的字幕必须来自真实运行结果。
3. 提交前：`ruff check --no-cache step_rl tests scripts && pytest tests -q && step-rl privacy-scan`。
4. PR 说明动机、真实执行证据，以及对 `step-rl eval --suite unified` 的影响。
5. **贡献的授权**：版权人额外允许你为向本仓库提交 Issue / PR 而 fork 并修改代码（仅限此目的）。提交 PR 即表示你确认贡献为本人原创，并授予版权人以任何许可证（包括商业许可）使用、修改和再许可该贡献的权利。

## 许可证：源码公开、禁止商用、禁止剽窃

Step-RL 采用 **[PolyForm Strict License 1.0.0](LICENSE)**——PolyForm 系列里最严格的一种：源码公开可读，**只允许非商业使用，且不允许分发、不允许修改或基于本项目制作新作品**。它比 PolyForm Noncommercial（允许非商业分发与修改）更严格。

> 说明：这是一种“源码公开（source-available）”许可证，**不是 OSI 认证的开源许可证**——OSI 定义的开源必须允许商用与再分发。本项目公开源码是为了让人阅读、学习、复现与审查，而不是授权他人拿去用、改或卖。

| 允许（非商业目的） | 禁止 |
|---|---|
| 阅读、学习、研究源码与文档 | **任何商业用途**：营利产品或服务、付费交付、商业咨询或外包项目、对外收费的托管服务、在公司内部为营利业务使用 |
| 在本机运行、实验、测试与复现实验结果 | **分发**：转载、镜像、重新打包、上传到其他平台、作为数据集或课程资料再发布（GitHub / Gitee 平台条款允许的站内 fork 除外） |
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
  title   = {Step-RL: Verifier-Driven Browser Agents with Compiled, Self-Healing Skills},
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
