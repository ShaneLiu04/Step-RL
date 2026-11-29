# AR038 需求规格：第一印象、接入成本与人机交接

| 字段 | 内容 |
|------|------|
| AR 编号 | AR038 |
| 来源 | 用户体验视角的系统批判（会话记录）：第一印象与静默坑、接入成本、人机交接最后一公里 |
| 范围 | `step_rl/paths.py`（新）、`step_rl/ops/doctor.py`、`step_rl/cli.py`、`pyproject.toml`、`step_rl/txn/`（`contract.py`、`fence.py`、`transaction.py`，新增 `plan.py`、`handoff.py`、`record.py`）、`step_rl/ops/txn_tools.py`（新）、`step_rl/console/`（事务观察台）、`step_rl/refsys/`、`step_rl/integrations/django_helpdesk/` |

## 1. 背景

AR036/AR037 证明了机制有效，但一个第一次接触的工程师会在三处碰壁：

1. **第一印象**：`pip install` 后 `doctor` / Studio 把 `site-packages` 当仓库扫描、往里写文件；基础包拉下 FastAPI、Playwright 等一堆依赖；`Ref` 绑定出的主键是字符串，而很多系统的外键是整数，契约静默地“找不到记录”；写入围栏拦下请求后只回一个裸 409，脚本、SPA 和 LLM 执行者都不知道发生了什么，常常盲目重试。
2. **接入成本**：每次读取都是全量导出，大系统不可用；必须同时写契约、补偿器、读取器才能起步；契约要求熟悉数据模型。
3. **人机交接**：`ESCALATED` / `REFUSED` 只是一段 JSON，接手的人不知道哪里坏了、去哪里看、能不能接着在浏览器里处理；Studio 没有事务视角。

## 2. 功能需求

### 阶段 1：第一印象与静默坑

#### F1 运行时路径模型（`paths.py`）
- AC1.1 源码检出（存在 `pyproject.toml` 且 `name = "step-rl"`）时数据写入 `outputs/`；安装包写入用户数据目录（Windows `%LOCALAPPDATA%\step-rl`，其余 `XDG_DATA_HOME/step-rl`）；`STEP_RL_HOME` 覆盖两者。
- AC1.2 `doctor` 的隐私扫描在没有仓库时跳过（不扫描 `site-packages`）；Studio 会话、审计、评测报告一律写入数据目录；已发布结果只在检出中读取。

#### F2 拆轻依赖
- AC2.1 基础安装零第三方依赖；`[browser]`、`[studio]`、`[train]`、`[dev]` 按需安装。
- AC2.2 缺少可选依赖时，CLI 打印一行“需要 [extra]，安装命令是 …”并以退出码 3 结束，不抛堆栈；`doctor` 把可选项报为警告而非失败；训练检查只在 `--train` 时运行。

#### F3 `Ref` 外键类型失配
- AC3.1 绑定出的主键（`Key`）与任何文本相同的值相等（`"3" == 3`），但不等于布尔值。
- AC3.2 前置条件不满足时，拒绝说明列出最接近的记录及逐字段差异；值文本相同、类型不同时明确提示“同文本、不同类型”。

#### F4 写入围栏的显式反馈
- AC4.1 被拦请求带 `X-Step-RL-Fence: blocked` 与原因头；fetch/XHR、JSON 请求体或只接受 JSON 的请求收到 JSON 409（`retry: false`），表单提交收到带 `<meta name='step-rl-fence'>` 的双语说明页（“没有发到服务器，请不要重试”）。
- AC4.2 `WriteFence.drain()` 返回尚未告知执行者的拦截说明，供 LLM 执行者放进下一步观察；监听器异常不得影响围栏。

### 阶段 2：接入成本

#### F5 ReadPlan 主键范围下推（`txn/plan.py`）
- AC5.1 外壳在每次读取时传入 `ReadPlan(phase, bindings, scope, require)`；`resolve` 阶段不限定范围，绑定之后的 `watch` / `settle` / `verify` 只需契约作用域内的记录。
- AC5.2 `pinned(collection, field)` 给出可下推的主键集合；无法确定时返回 `None`，读取器必须回退全量。`trim(full)` 定义下推读取的正确结果。
- AC5.3 不接受参数的旧读取器照常工作（向后兼容）；下推启用且契约有作用域时，验证基线也按作用域重读，保证“作用域对作用域”比较。
- AC5.4 ServiceDesk 与 django-helpdesk 各提供下推读取器，且在真实服务上 `scoped == plan.trim(full)`。

#### F6 一级接入范式（只配契约 + 写入围栏，零补偿器）
- AC6.1 不配补偿器时，违约直接 `ESCALATED` 并附交接包，不尝试回滚。
- AC6.2 django-helpdesk 实验新增条件 F（一级接入，读取下推，交接包），每场景 n = 30。
- AC6.3 接入指南写明一级 → 二级的升级路径、读取器写法和录制流程。

#### F7 `step-rl txn record`
- AC7.1 录制一次正确操作：操作前后各读一次状态，记录同源写请求（只记字段名，不记值）。
- AC7.2 草稿推断：效果（新增 / 修改 / 删除）、记账字段忽略（名称规则 + 时间值，`due_date` 之类业务日期不忽略）、业务键（最小唯一字段组合）、外键（字段名指向集合且值是该集合主键）、子集合作用域、写路径模板。
- AC7.3 草稿生成前自检四项：录制改动了业务数据、前置条件在录制上可解析、契约能验证录制的改动、围栏放行录制的写请求。生成的 Python 源码重建出同一份契约。
- AC7.4 在全新系统上用草稿契约跑同一任务（围栏开启）得到 `COMMITTED`。

### 阶段 3：人机交接最后一公里

#### F8 HandoffBundle（`txn/handoff.py`）
- AC8.1 `ESCALATED` / `REFUSED` 时生成交接包：中文标题、原因、逐字段改动说明（带业务界面深链接）、候选记录、不可逆说明、被围栏拦下的写入、下一步、现场证据（截图、页面、浏览器会话）。
- AC8.2 目标不唯一时，若配置了 `disambiguate`，外壳暂停并请人选择；选择被写入结果与审计；拒绝或选到非候选记录 → `REFUSED`，执行器不运行。仅差个别字段的“近似记录”只作说明，不作为候选。
- AC8.3 现场截图失败只记录为 `capture_error`，不得中断事务。
- AC8.4 `step-rl txn takeover <bundle>` 用执行器的浏览器会话在可见浏览器中打开现场页面。

#### F9 事件流
- AC9.1 `run_transaction(on_event=...)` 按顺序发出 start / read / choice_needed / chosen / preconditions / execute / fence_armed / fence / state / claim / verdict（含逐条改动）/ compensate / compensated / handoff / outcome。
- AC9.2 事件接收方出错不影响事务。

#### F10 Studio 事务观察台
- AC10.1 场景卡片（正常、同名、误点全部关闭、隐藏字段、改版、重复写入、丢写、并发），一级 / 二级与围栏开关可选。
- AC10.2 实时：执行器浏览器画面、契约、事件时间线、字段级差分、外壳结局与独立裁判并列（外壳说成功而裁判说损坏时明确警示）。
- AC10.3 目标不唯一时在界面上选择候选或拒绝；交接包可查看现场截图、打开深链接、一键在可见浏览器中接管。
- AC10.4 审计回放展示 Studio 与已发布实验的哈希链审计及完整性。

## 3. 非功能需求
- `step_rl/txn` 仍只依赖标准库，且所有模块不含领域词汇。
- AR036/AR037 既有测试零修改通过。
- Studio 关闭时释放所有浏览器与服务（不遗留子进程）。

## 4. 约束与诚实边界
- 下推节省以真实 django-helpdesk 的 REST API 实测，数据规模通过上游 ORM 扩充，报告写明测量条件。
- 一级接入不会自动修复：SLA / 同事并发场景下数据保持被覆盖的状态交给人处理，这一点在报告中如实写出。
- 录制草稿必须人工复核（任务参数、启发式选出的业务键），草稿注释中列出复核点。
