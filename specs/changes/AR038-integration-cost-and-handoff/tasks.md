# AR038 任务清单

| 编号 | 任务 | 对应验收 | 产物 | 状态 |
|---|---|---|---|---|
| T1 | 运行时路径模型；doctor / Studio / 评测报告 / 隐私扫描不越界 | AC1.1–1.2 | `step_rl/paths.py`、`ops/doctor.py`、`ops/suites.py`、`console/app.py`、`console/evidence.py`、`cli.py` | passing |
| T2 | 基础包零依赖；extras；缺包一行提示 | AC2.1–2.2 | `pyproject.toml`、`cli.py`、`ops/doctor.py` | passing |
| T3 | `Key` 文本相等；近似记录与类型失配诊断；`Exists.pk` / `Contract.pinned` | AC3.1–3.2、AC8.2 | `txn/contract.py` | passing |
| T4 | 围栏 JSON 409 / 说明页 / 响应头 / `drain` / 监听器 | AC4.1–4.2 | `txn/fence.py`、`integrations/django_helpdesk/executors.py` | passing |
| T5 | `ReadPlan` 与下推；作用域内基线重读；ServiceDesk / helpdesk 下推读取器 | AC5.1–5.4 | `txn/plan.py`、`txn/transaction.py`、`refsys/servicedesk*.py`、`integrations/django_helpdesk/adapter.py` | passing |
| T6 | 一级接入：零补偿器升级 + 交接包；helpdesk 条件 F；接入指南 | AC6.1–6.3 | `txn/transaction.py`、`integrations/django_helpdesk/experiment.py`、`report.py`、`docs/INTEGRATION_GUIDE.md` | passing |
| T7 | 录制生成契约草稿、自检、源码生成；`step-rl txn record` | AC7.1–7.4 | `txn/record.py`、`ops/txn_tools.py`、`cli.py` | passing |
| T8 | 交接包、消歧、现场证据、接管 | AC8.1–8.4 | `txn/handoff.py`、`txn/transaction.py`、`ops/txn_tools.py`、`cli.py` | passing |
| T9 | 事件流 | AC9.1–9.2 | `txn/transaction.py` | passing |
| T10 | Studio 事务观察台 | AC10.1–10.4 | `console/txn_inspector.py`、`console/app.py`、`static/index.html`、`static/txn.js`、`static/styles.css` | passing |
| T11 | 测量：下推基准、条件 F × 30 | 4 节 | `scripts/ar038_pushdown_bench.py`、`docs/results/AR038_*` | passing |

## 测试

| 文件 | 覆盖 |
|---|---|
| `tests/test_ar038_first_impression.py` | T1–T4：检出 / 安装两种路径、`STEP_RL_HOME`、零依赖子进程（doctor 通过、Studio 给提示）、`Key`、类型失配诊断、`pinned`、围栏 JSON / 说明页 / 响应头 / `drain` / 监听器、事务内围栏事件、`txn` 全模块无领域词 |
| `tests/test_ar038_plan_handoff_record.py` | T5–T9（纯内存）：`ReadPlan` 范围与兼容、下推等价、一级升级与交接包、截图失败、事件顺序、坏接收方、消歧选择 / 拒绝 / 近似记录、录制草稿推断与自检、源码重建、换主键复用、记账字段与业务日期、外键误判 |
| `tests/test_ar038_live.py` | ServiceDesk 下推 `scoped == trim(full)`；真实浏览器录制 → 全新系统上草稿契约 + 围栏 `COMMITTED`（两类任务）；Studio 事务观察台 API（同名消歧、一级交接、现场截图、接管、关闭、审计）；真实 django-helpdesk 下推等价与条件 F（环境缺失时跳过）；`txn audit` 篡改检测；`txn record` 参数校验 |
| `tests/test_ops_cli.py` | doctor 检查项名称更新 |
