# AR035 任务跟踪

| 字段 | 内容 |
|------|------|
| AR 编号 | AR035 |
| 关联 srs.md | ./srs.md |
| 关联 design.md | ./design.md（方案 B：常驻注册表 + contextvars 覆盖层，已批准） |
| 创建日期 | 2026-11-27 |

## 任务列表

| ID | 任务描述 | 依赖 | 状态 | 验证方式 |
|----|---------|------|------|---------|
| T001 | F2：`catalog_registry.py`（常驻层 `register_catalog`、`ContextVar` 覆盖层 `scoped_catalog`、`lookup` 返回 `CatalogEntry`）；`site.py` 末尾注册 `PRODUCTS` | - | passing | AC2.8 + 注册表单测（嵌套 / 异常复位 / gather 与线程隔离） |
| T002 | F2：`verifier.py`、`skill_induction.py` 改为“显式目录优先、注册表兜底”，去除 `PRODUCTS` 导入 | T001 | passing | AC2.3–AC2.6 + 既有 verifier / induction 测试零修改通过 |
| T003 | F2：`hierarchical.py`、`observation.py`、`expert.py`、`skill_memory.py` 改查注册表，去除 `PRODUCTS` 导入 | T001, T002 | passing | AC2.1、AC2.7 + 既有 edge 测试零修改通过（AC2.2） |
| T004 | F1：`backend.py`（`SiteBackend`、`LocalShopBackend(env)`、`InMemoryBackend`、`resolve_backend`）；`run_task` 经后端取目录 / 券 / 重规划目录，执行期间 `scoped_catalog` | T002, T003 | passing | AC1.1、AC1.3、AC1.4、AC1.6 |
| T005 | F1：`run_cart_transform`、`run_order_sequence` 拆为公开入口（解析后端 + 作用域）+ 内部实现，经后端取状态 / 取消订单，`compute_progress` 传后端目录；`run_task` 直接调用内部实现 | T004 | passing | AC1.2（unified）、AC1.5 真实 Edge、AC1.7 |
| T006 | F3：`BrowserSession` 模式参数 + `persistent` 模式 + 默认 profile 路径 + 模式默认值 | - | passing | AC3.5–AC3.8、AC3.11 |
| T007 | F3：`cdp` 模式（显式开关、本机端点校验、连接失败提示、只关自开页面） | T006 | passing | AC3.1–AC3.4 |
| T008 | F3：异步限流（`BrowserSession` 及 JD / 远程适配器调用点改为 await） | T006 | passing | AC3.9 + 既有 adapter 测试 |
| T009 | F3：`system.run_remote` 与 `ar029_jd_dryrun.py` 暴露模式参数，真实站点默认 `persistent` 且有界面 | T006, T007 | passing | AC3.10 |
| T010 | F4：JD 离线夹具服务（购物车 / 商品 / 结算 / 订单四类手写页面 + 点击 / 输入计数） | - | passing | 夹具自检单测 |
| T011 | F4：改量 / 删除 / 加购（含 quantity>1 按 SKU 改量）/ 去结算的唯一定位与零动作失败；`ar029_jd_dryrun.py --sku` | T008, T010 | passing | AC4.1–AC4.6、AC4.13、AC4.14 |
| T012 | F4：`has_submit`、金额、订单号、`revision`、dry-run 点击 / `goto` 拦截 | T008, T010 | passing | AC4.7–AC4.12 |
| T013 | NFR：全量回归（pytest ≥303、ruff、unified 30/30 0 LLM、privacy-scan） | T003, T005, T007, T009, T011, T012 | passing | srs §4 检查口径 |

> T004 依赖 T003：`run_task` 的 `scoped_catalog` 只有在 4 个内部模块改查注册表后才对内存后端的真实执行路径生效（AC1.6 以替身验证作用域本身，不依赖 T003，但端到端语义依赖）。
>
> F4 任务依赖 T008：JD 适配器写操作调用 `_rate_limit`，T008 将其改为协程后调用点需同步改为 `await`。

## 状态说明

- `pending`：待开始
- `in_progress`：进行中（当前会话）
- `passing`：开发完成，测试通过
- `failed`：测试失败，需修复

## 进度记录

> 每个开发会话结束后追加，记录完成情况。

### 2026-11-27 开发会话

- 完成：T001–T013 全部 passing（Red 测试由独立子代理编写，Green 由主代理实现）
- 新增测试：`test_ar035_registry.py` 48、`test_ar035_backend.py` 20、`test_ar035_session.py` 58（含真实 Edge AC1.5 / AC3.4 / AC3.5）、`test_ar035_jd_fixtures.py` 58（`tests/fixtures/jd/` 19 页离线夹具，`*.jd.com` 全部拦截）
- 回归：`pytest tests` 487 passed / 3 skipped（基线 303）；`ruff check step_rl tests scripts` 通过；`eval --suite unified` 30/30、0 LLM 步、276 技能步；`privacy-scan` CLEAN
- 覆盖率：本机未安装 `pytest-cov` / `coverage`，内网 pip 源无该包，design §6.5 覆盖率目标未出具量化证据，留待 review 阶段评估
- 行为变化：JD 写操作改为“唯一定位，否则零动作抛错”；`read_orders` 只认“订单号”标签后的数字；`has_submit` 仅匹配可点击控件前缀

## 阶段门控记录

### 2026-11-27 req 门控记录

- 门控结果：FAIL（第 1 轮）
- 失败项：G4 范围漏列 hierarchical/observation/expert/skill_memory 的 PRODUCTS 导入；G3/F2 “去导入”与“既有调用点逐字段不变”可行性冲突
- 严重性：Important
- 审查代理：sdd-gate-reviewer

### 2026-11-27 req 门控记录

- 门控结果：FAIL（第 2 轮）
- 失败项：G2/G3 AC1.5 用 AR028 故障注入断言 cancel_order=1 不可执行；G4 Out of Scope 声明 site.py / scripts 不改与 T003、F3 冲突；G4/G2 expert.py 函数内导入 LocalShopServer 与 AC2.1 冲突；G3 危险动作精确匹配会放行“提交订单(3)”等变体
- 严重性：Important
- 审查代理：sdd-gate-reviewer

### 2026-11-27 req 门控记录

- 门控结果：FAIL（第 3 轮）
- 失败项：G2/G8 AC1.6 假定 run_task 自身调用 compute_progress（实际在 skill_library / rollout 内部），目录无法传达，无任务覆盖
- 严重性：Important
- 修复（已落盘，待复审）：F1 改为 run_task 执行期间 scoped_catalog 注册后端目录；AC1.6 重写、新增 AC1.7；Minor：AC2.7 函数名、AC1.1 库存、run_remote 有界面、F4 行为变化与 AC4.14、T009 依赖、pytest 口径
- 审查代理：sdd-gate-reviewer
- 上报：累计 3 轮 FAIL，用户选择“继续修复并复审”

### 2026-11-27 req 门控记录

- 门控结果：PASS（第 4 轮）
- 遗留 Minor（已修复）：F2/AC2.5–2.6 目标函数改为 `induce_batch_template`；T003 依赖 T002；`ar029_jd_dryrun.py --sku`（F4 / T011）
- 遗留 WARN（留给设计阶段）：并发内存后端注册相同 pid 的退出语义；直接调用 `run_order_sequence` / `run_cart_transform` 是否包 scoped_catalog
- 审查代理：sdd-gate-reviewer

### 2026-11-27 design 门控记录

- 门控结果：PASS（第 1 轮）
- 遗留 Minor（已并入 design.md）：`induce_batch_template` 注册表名称并入 `name_map`；`RemoteReadOnlyAdapter.headless` 改 `Optional`；CLI 用例断言 `--sku`
- 审查代理：sdd-gate-reviewer
