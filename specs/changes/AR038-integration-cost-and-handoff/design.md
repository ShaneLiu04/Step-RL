# AR038 设计：路径模型、读取下推、零补偿器起步、录制草稿与交接包

## 1. 模块

| 模块 | 职责 |
|---|---|
| `paths.py` | `source_root()`、`is_repository()`、`data_dir()`、`results_dir()`：检出与安装包两种运行形态的读写位置 |
| `ops/doctor.py` | `txn core` / `studio deps` / `playwright` / `data dir` 检查；`install_hint(extra)`；`run_checks(train=False)` |
| `cli.py` | 缺可选依赖 → 一行提示、退出码 3；`txn record / takeover / audit` 子命令 |
| `txn/contract.py` | `Key`（文本相等的主键）、`mismatches` / `closest` 近似记录诊断、`Exists.pk` 与 `Contract.pinned(choices)`、`verify(bindings=)` |
| `txn/fence.py` | 显式拦截：响应头、JSON 409 / 说明页、`drain()`、`listeners`、`allowance`、`is_fence_block()` |
| `txn/plan.py` | `ReadPlan`、`plan_for(contract, phase, bindings)`、`accepts_plan` / `planned`（兼容无参读取器） |
| `txn/handoff.py` | `Change`、`Candidate`、`HandoffBundle`（`to_dict` / `to_markdown`）、`Handoff` 配置、`describe_changes`、`candidates_for`、`build_bundle` |
| `txn/record.py` | `RequestRecorder`、`draft_contract`、`self_check`、`to_python` |
| `txn/transaction.py` | `_resolve`（消歧）、按阶段带 `ReadPlan` 的读取、作用域内重读基线、`on_event` 事件流、交接包与现场证据 |
| `ops/txn_tools.py` | `record`（真实浏览器录制）、`save_recording`、`playwright_capture`、`save_bundle`、`takeover` |
| `console/txn_inspector.py` + `static/txn.js` | Studio 事务观察台：场景、会话、事件落盘、实时画面、消歧、接管、审计索引 |
| `refsys/servicedesk*.py`、`integrations/django_helpdesk/adapter.py` | 下推读取器（`?ticket=` 范围读取 / 单工单 `GET /api/tickets/<id>/`） |
| `integrations/django_helpdesk/experiment.py` | 条件 F：零补偿器、下推读取、交接包；`Row.api_reads / handoff / handoff_evidence` |

## 2. 事务外壳流程（相对 AR037 的变化）

```
read = planned(read_state)                               # 无参读取器照常工作
resolved = read(plan_for(contract, RESOLVE))             # 未绑定：不限范围
refusal = preconditions(resolved)
if refusal and handoff.disambiguate and 存在无差异候选:
    emit(choice_needed, bundle); choice = await disambiguate(bundle)
    contract = contract.pinned(choice); refusal = preconditions(resolved)
if refusal: REFUSED + bundle
before = read(plan_for(contract, VERIFY, bindings)) if 下推 and contract.scope else resolved
… AR037 的围栏 / 观察 / 基线 / 定向修复，所有读取都带 plan(phase, bindings) …
if compensator is None and 违约: ESCALATED                # 一级接入
if outcome in (ESCALATED, REFUSED): evidence = capture(outcome); bundle = build_bundle(...)
```

## 3. 决策

| 编号 | 决策 | 理由 |
|---|---|---|
| D1 | 下推由读取器决定，外壳只给出 `ReadPlan` 和 `trim()` 定义的正确结果 | 读取通道千差万别（REST 详情、SQL、过滤参数）；外壳不能假设通道能力 |
| D2 | `pinned()` 不确定时返回 `None` 而不是空集 | 宁可回退全量，也不能因为下推漏读而把变化误判为“不存在” |
| D3 | 下推时验证基线按作用域重读 | 全量 before 对作用域 after 会把作用域外的一切看成“被删除” |
| D4 | `Key` 只在主键比较时放宽类型，字面量不放宽 | 绑定主键的类型由读取通道决定，属于外壳的责任；字面量的类型是契约作者的声明，失配要提示而不是悄悄放过 |
| D5 | 交接包在核心里用纯数据结构生成，截图 / 会话由可选的 `capture` 回调提供 | 核心保持标准库；浏览器相关的证据属于执行环境 |
| D6 | 只有无差异的候选才触发消歧；近似记录只作说明 | 让人从“差一个字段”的记录里挑，等于让人替契约背锅 |
| D7 | 围栏的拒绝原因用响应头 + 正文双通道，JSON 请求一律 `retry: false` | SPA 读 JSON，表单页给人和 LLM 读；明确“不要重试”避免执行者重复提交 |
| D8 | 录制只记字段名不记值 | 录制文件可能被共享；值里可能有个人信息 |
| D9 | 业务键取最小唯一字段组合，按 title/name/subject… 偏好排序；外键必须“字段名指向集合 + 值是主键” | 只看值会把 `user: 2` 误认成指向记录 2 |
| D10 | Studio 的会话、事件、截图、审计落在 `data_dir()/studio`；接管通过子进程打开可见浏览器 | 服务端事件循环里不能阻塞等待人关闭浏览器；可见窗口只在本机打开（Studio 默认只监听回环地址） |
| D11 | 条件 F 只在 helpdesk 实验里同时启用下推与交接包，其余条件不变 | 已归档的 AR037 数据保持可比；下推的等价性另有测试保证（`scoped == trim(full)`） |

## 4. 事件格式

每个事件是一个字典：`{"type", "t"(相对秒), ...}`。`verdict` 带 `changes`（`describe_changes` 的逐条改动，`kind` ∈ effect / collateral / duplicate / missing / concurrent / foreign）；`handoff` 带完整交接包；Studio 额外记录 `oracle`、`takeover`、`error`。

## 5. 测量设计

- 下推：`scripts/ar038_pushdown_bench.py` 用上游 ORM 把种子库扩到 12 / 200 / 1000 张工单（每张新工单一条跟进），真实 `runserver`，每点 20 次读取取中位数；先断言 `scoped == trim(full)`。
- 一级接入：`step-rl helpdesk-eval --runs F --trials 30`，与 AR037 相同的场景、种子与环境事件；结果写入 `AR038_helpdesk_level1.json` / `AR038_report.md` / `AR038_audit.jsonl`，不覆盖 AR037 归档。
