# AR037 设计：外部系统、写入围栏、并发归因与定向修复

## 1. 模块

| 模块 | 职责 |
|---|---|
| `txn/fence.py` | `WriteFence`：`arm(writes, bindings)` / `disarm()` / `decide(method, url)` / `attach(context)`；`FenceEvent` |
| `txn/contract.py` | 新增 `Write`、`Contract.writes`、`Verdict.excess` |
| `txn/transaction.py` | 新增 `_watch`、`_baseline`、`_execute`；`run_transaction(..., fence, watch, repair)`；`Outcome.REPAIRED`、`SUCCESS` |
| `integrations/django_helpdesk/host.py` | 模板库构建、`runserver` 生命周期、有界重置、邮件文件读取 |
| `integrations/django_helpdesk/adapter.py` | 读取通道（`ApiSession`）、任务与契约、admin 界面补偿器、SQLite 裁判 |
| `integrations/django_helpdesk/executors.py` | 脚本执行者、LLM 执行者、观察脚本 |
| `integrations/django_helpdesk/experiment.py` | 场景、环境事件、单次试验、并行编排、断点续跑、汇总 |
| `integrations/django_helpdesk/report.py` / `run.py` | Markdown 报告；命令行入口 |
| `integrations/django_helpdesk/`（仓库顶层） | 宿主 Django 工程 `deskhost` 与种子数据 |

## 2. 事务外壳流程（相对 AR036 的变化）

```
before = read()
if preconditions fail: REFUSED
fence.arm(contract.writes, bindings); start watcher(history)
claim = await executor(bindings)
stop watcher; fence.disarm()
base = last snapshot in history taken before fence.first_write   # 之前的变化属于他人
after = settle(read, base)
verdict = contract.verify(base, after)
if verdict.ok: COMMITTED
elif repair and no "missing" violation and verdict.excess:
    notes = compensator(verdict.excess, base); recheck → REPAIRED / ESCALATED
else: full compensation as AR036 (base vs current)
any irreversible note → ESCALATED
```

## 3. 关键上游事实（均在虚拟环境里读源码确认）

| 事实 | 后果 |
|---|---|
| 回复表单带着隐藏的 title / owner / priority / queue / due_date，`update_ticket` 用它们覆盖数据库 | 他人中途的修改被静默冲掉（丢更新） |
| 状态选“已解决”时，`resolution` 被回复内容覆盖 | 契约里 `resolution = reply` 是上游语义，不是我们的假设 |
| 工单 API `PATCH` 不写跟进、不发通知 | 不能拿 API 当“写通道”替代界面；SLA/同事事件用它模拟外部系统 |
| `FollowUpSerializer.create` 会调用 `update_ticket` | 这类操作其实存在正确的 API 写法——报告如实写出，界面写的前提只对没有 API 的系统成立 |
| `followup_delete` 仅超级用户可用、GET 直接删除 | 补偿改走 Django admin，留下 LogEntry |
| 基本认证每次请求约 0.6 s（PBKDF2） | 读取通道改用会话 cookie，否则观察间隔太粗，会漏掉并发 |

## 4. 决策

| 编号 | 决策 | 理由 |
|---|---|---|
| D1 | 围栏在浏览器路由层，而不是服务器中间件 | 不能改上游；同一机制适用于任何网页系统 |
| D2 | 围栏挡下的请求返回 409 而不是中止连接 | 执行者能看到明确失败，自述与结局一致 |
| D3 | 基线取“第一次放行写入之前”的最后快照 | 执行前与执行中、写入之前的他人改动都不该算到执行者头上 |
| D4 | 目标已达成时只修多余改动，而不是整体回滚 | 整体回滚会撤回已发给客户的回复，制造新的不一致；邮件撤不回 |
| D5 | 补偿走 Django admin 界面 | 仍然是“只走界面”；admin 是上游自带的管理界面 |
| D6 | 邮件属于不可逆副作用，补偿器只能报告不能撤回 | 外壳必须升级给人，而不是报“已补偿” |
| D7 | 重置用单个 `BEGIN IMMEDIATE` 事务逐表复制，超时就换新库文件重启服务器 | `sqlite3.backup` 遇锁会无限重试，曾导致整个实验挂死 |
| D8 | 每次试验 `asyncio.wait_for` 硬超时，阻塞操作放进线程 | 一个卡住的试验不能拖住其他工作者 |

## 5. 实验设计

- 场景见 `experiment.SCENARIOS`，种子由 `crc32(场景, 序号)` 决定，各条件使用相同任务与事件时刻。
- 他人改动在执行者打开目标工单页面后 0.3 s 通过上游 API 发生（真实 SLA 机器人 / 同事操作的时间窗口）。
- 网关 504：第一次保存请求先真实送达服务器（`route.fetch`），再向浏览器返回 504。
- LLM 执行者只跑 raw（A/B）与 C，并排除双击场景（双击是脚本属性）。
