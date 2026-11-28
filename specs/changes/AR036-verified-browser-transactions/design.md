# AR036 设计：浏览器写操作的可验证事务层

## 1. 模块

| 模块 | 职责 |
|---|---|
| `txn/snapshot.py` | `normalize`、`diff` → `Delta`、`digest` |
| `txn/contract.py` | `Exists` / `Created` / `Updated` / `Deleted`、`Contract.check_preconditions`、`Contract.verify` → `Verdict` |
| `txn/transaction.py` | `run_transaction`：前置 → 执行 → 等待落库 → 验证 → 补偿 → 重试 → `TxnResult` |
| `txn/audit.py` | `AuditLog` 追加式 JSONL，`prev` 哈希链，`verify_chain` |
| `txn/guard.py` | `locate_unique`：Playwright 定位器计数必须为 1，否则 `AmbiguousTarget`（零动作） |
| `txn/stats.py` | Wilson 95% 区间 |
| `edge/transactions.py` | 商城状态 → 快照；技能执行者与补偿器（放在 `edge` 而不是 `txn`，保证 `txn` 不依赖任何领域） |
| `refsys/servicedesk.py` | 服务台 HTTP 服务（标准库），读接口 + 界面写 + 故障控制面 |
| `refsys/servicedesk_agent.py` | 服务台执行者、补偿器、任务生成器、独立裁判 |
| `refsys/desk_experiment.py` | 实验编排与报告（依赖 Playwright 与服务台，因此不放在 `txn`） |

## 2. 关键数据结构

```python
Snapshot = Dict[str, Dict[str, Dict[str, Any]]]          # 集合 → 主键 → 记录

@dataclass
class Delta:
    created: Dict[str, Dict[str, Record]]
    deleted: Dict[str, Dict[str, Record]]
    updated: Dict[str, Dict[str, Dict[str, Tuple[Any, Any]]]]   # 字段 → (旧, 新)

class Outcome(Enum): COMMITTED, REFUSED, NO_EFFECT, COMPENSATED, ESCALATED
```

## 3. 契约验证算法

1. 在前置快照上解析每个 `Updated` / `Deleted` 的目标（`where` 匹配，数量必须等于 `count`）。
2. 对 `diff(before, after)` 的每一项变化，寻找能解释它的效果：
   - 新增记录：被某个 `Created(collection, where)` 匹配，且该效果的已用配额 < `count`；
   - 修改字段：记录是某个 `Updated` 的目标，且字段在 `set` 中；
   - 删除记录：是某个 `Deleted` 的目标。
3. 效果满足条件：`Created` 恰好新增 `count` 条匹配记录；`Updated` 目标在后置快照中 `set` 字段等于期望值；`Deleted` 目标不存在。
4. `strict_frame=True` 时，未被解释的变化进入 `collateral`，超额新增进入 `duplicate`；二者非空即违约。

## 4. 事务外壳流程

```
before = read()
if preconditions fail: return REFUSED (executor not called)
for attempt in 1..max_attempts:
    claim = await executor(bindings)            # 异常 → claim=False
    after = poll read() until verify ok or settle timeout
    verdict = contract.verify(before, after)
    if verdict.ok: return COMMITTED
    delta = diff(before, after)
    if delta empty: outcome = NO_EFFECT
    elif compensator is None: return ESCALATED
    else: await compensator(delta, before); restored = read()
          outcome = COMPENSATED if diff(before, restored) empty else return ESCALATED
    if attempt == max_attempts: return outcome
```

## 5. 实验设计

- 条件：A 只信执行者自述；B 只验效果（执行后在同样的落库等待内重读状态，检查“同标题的某条记录已具有目标字段值”，不做前置唯一性检查、不查帧条件、无补偿——这是“执行后再看一眼”的常见做法）；C 完整契约 + 补偿；D 完整契约 + 补偿 + 重试 1 次。
- 指标补充：静默损坏 = 报告成功且终态被改坏；残留损坏 = 终态被改坏且未升级给人。
- 故障：无故障、丢写、重复提交、隐藏字段覆盖、部分失败、同名记录、文案漂移、慢提交。故障在每次试验开始前由控制面设置，一次性生效。
- 裁判：读取服务器进程内存储（不经 `/api/snapshot`），按任务语义判定终态为 `CORRECT` / `CLEAN` / `CORRUPT`；同名记录任务的正确终态是 `CLEAN`（多义意图不得猜测）。
- 指标：完成率（终态 CORRECT）、假成功率（报告成功但终态非 CORRECT）、静默损坏率（终态 CORRUPT 且未升级）、无故障误报率；Wilson 95% 区间。

## 6. 决策

| 编号 | 决策 | 理由 |
|---|---|---|
| D1 | 违约时全量回滚（原子性），而不是只修副作用 | 事务语义清晰；保留意图效果需要判断副作用是否可接受，应交给人 |
| D2 | 前置唯一性在后端解析，而不是界面解析 | 界面只是投影，后端主键才是身份 |
| D3 | 故障控制面是进程内属性，不暴露为 HTTP 接口 | 执行者与外壳无法探测或绕过故障设置 |
| D4 | 补偿通过界面执行 | 符合“写只能走界面”的目标场景 |
| D5 | 落库等待期间，若违约含副作用 / 重复且快照已稳定，提前结束等待 | 已发生的损坏不会因等待而消失；只有“未达成”可能是慢提交 |
| D6 | 隐藏字段无界面控件时不尝试其他写通道，直接升级 | 外壳不得绕过“写只能走界面”的边界；无法恢复就交给人 |
