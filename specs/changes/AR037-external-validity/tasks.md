# AR037 任务清单

| 编号 | 任务 | 对应验收 | 产物 | 状态 |
|---|---|---|---|---|
| T1 | 写入围栏与事件记录 | AC1.1–1.4 | `step_rl/txn/fence.py`、`txn/contract.py`（`Write`） | passing |
| T2 | 执行期并发观察、基线归因 | AC2.1–2.3 | `step_rl/txn/transaction.py` | passing |
| T3 | `excess`、定向修复、不可逆说明升级 | AC3.1–3.3 | `txn/contract.py`、`txn/transaction.py` | passing |
| T4 | 宿主工程、种子数据、服务器生命周期、有界重置 | AC4.1、NFR | `integrations/django_helpdesk/`、`integrations/django_helpdesk/host.py` | passing |
| T5 | 读取通道、契约、admin 补偿器、SQLite + 邮件裁判 | AC4.2–4.3 | `integrations/django_helpdesk/adapter.py` | passing |
| T6 | 环境事件与场景 | AC4.4 | `integrations/django_helpdesk/experiment.py` | passing |
| T7 | 脚本执行者、LLM 执行者、本地模型服务 | AC5.1–5.3 | `executors.py`、`scripts/llm_server.py` | passing |
| T8 | 实验编排、断点续跑、硬超时、报告、命令行 | AC6.1–6.3 | `experiment.py`、`report.py`、`run.py`、`step_rl/cli.py` | passing |
| T9 | 访谈工具包与二手资料 | AC7.1–7.2 | `docs/validation/INTERVIEW_KIT.md`、`docs/validation/DESK_RESEARCH.md` | passing（访谈本身未执行） |

## 测试

| 文件 | 覆盖 |
|---|---|
| `tests/test_ar037_fence_watch.py` | T1–T3（纯内存：围栏放行 / 拦截 / 次数、基线归因、定向修复、不可逆升级） |
| `tests/test_ar037_helpdesk.py` | T5 裁判与契约（纯内存）；真实 django-helpdesk + Edge 下的围栏、并发观察与修复（环境缺失时跳过） |
| `tests/test_architecture_boundaries.py` | `integrations` 不导入研究包 |
