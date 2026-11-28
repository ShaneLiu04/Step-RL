# AR036 任务清单

| 编号 | 任务 | 对应验收 | 产物 | 状态 |
|---|---|---|---|---|
| T1 | 快照规范化、字段级差分、摘要 | AC1.1–1.3 | `step_rl/txn/snapshot.py` | passing |
| T2 | 契约：`Exists` / `Created` / `Updated` / `Deleted`、`Ref` 绑定、帧条件、仅效果模式 | AC2.1–2.5 | `step_rl/txn/contract.py` | passing |
| T3 | 事务外壳：拒绝 / 落库等待 / 提交 / 无效果 / 补偿 / 升级 / 重试 / 自述不符 | AC3.1–3.6、3.8 | `step_rl/txn/transaction.py` | passing |
| T4 | 哈希链审计 | AC3.7 | `step_rl/txn/audit.py` | passing |
| T5 | 唯一定位护栏 | AC5.2 | `step_rl/txn/guard.py` | passing |
| T6 | 服务台：读接口、界面写、5 类一次性故障 + 改版漂移 + 同名工单 | AC4.1–4.3 | `step_rl/refsys/servicedesk.py` | passing |
| T7 | 朴素执行者、主键锚定补偿器、任务生成、独立裁判 | AC5.1–5.2 | `step_rl/refsys/servicedesk_agent.py` | passing |
| T8 | 商城适配：技能执行者 / 技能补偿 / 同一契约 | AC5.3 | `step_rl/edge/transactions.py` | passing |
| T9 | 实验编排、Wilson 区间、报告 | AC6.1–6.2 | `step_rl/refsys/desk_experiment.py`、`step_rl/txn/stats.py` | passing |
| T10 | `step-rl txn-eval` 与复现脚本 | AC6.3 | `step_rl/cli.py`、`scripts/ar036_txn_eval.py` | passing |
| T11 | 架构边界与 `txn` 纯标准库检查 | AC6.4、NFR | `tests/test_architecture_boundaries.py` | passing |
| T12 | 演示 GIF（截图与字幕均来自真实运行） | — | `scripts/showcase/make_txn_demo.py` → `docs/assets/txn-shell.gif` | passing |
| T13 | 帧条件范围 `Scope`：范围外变化记为外部变化，不判违约、不补偿；实验加入并发场景与全局帧条件消融 G | 评审新增 | `txn/contract.py`、`txn/transaction.py`、`refsys/*` | passing |

## 测试

| 文件 | 覆盖 |
|---|---|
| `tests/test_ar036_txn_core.py` | T1–T4、范围（`Scope`）与外部变化、Wilson 区间（22 项，纯内存） |
| `tests/test_ar036_servicedesk.py` | T6–T7、配对任务、真实浏览器下 9 类场景的外壳结局，以及全局帧条件在并发下的破坏 |
| `tests/test_ar036_shop_txn.py` | T8：真实商城上的提交、部分失败补偿、补偿后重试 |
| `tests/test_architecture_boundaries.py` | T11 |
