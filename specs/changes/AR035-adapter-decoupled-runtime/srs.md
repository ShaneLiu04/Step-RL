# AR035 需求设计说明书

| 字段 | 内容 |
|------|------|
| AR 编号 | AR035 |
| AR 主题 | adapter-decoupled-runtime（运行时与站点解耦 + 真实浏览器接入 + JD 适配器安全修复） |
| 关联 SR | 项目重定位：面向企业内部系统的“编译 + 验证层”（FDE 路线） |
| 日期 | 2026-11-27 |
| 状态 | Approved（req 门控第 4 轮 PASS） |

## 1. 背景与目标

深度审查（2026-11-27）确认三处结构性问题，它们使项目的核心能力只能在自建本地商城中成立：

1. **运行时与本地商城硬耦合**：`runtime.run_task` 直接请求 `env.server.base_url` 的
   `/api/products`、`/api/promos`；`verifier.py`、`skill_induction.py`、`hierarchical.py`、
   `observation.py`、`expert.py`、`skill_memory.py`、`skill_library.py` 直接
   `from .site import PRODUCTS`。`SiteAdapter` 契约（AR029）未被运行时使用，只在
   `system.run_remote` 中做搜索。即使任意真实站点登录成功，规划器 / 验证器 Φ / 事务也无法运行。
2. **真实浏览器接入方式必然触发风控**：`BrowserSession` 每次 `chromium.launch` +
   `new_context` 新建自动化上下文（跨站评测还是 headless），JD 返回“访问频繁”属预期结果。
3. **JD 适配器存在危险盲操作**：改量填页面第一个文本框、删除点击第一个“删除 / 移除”文本、
   加购点击第一个“加入购物车 / 加购”文本、去结算点击第一个“去结算 / 结算”文本、
   `has_submit` 对整页文本做子串匹配（近似恒真）、金额取页面最后一个 ¥、订单号取任意
   8–20 位数字、`revision=id(raw)` 无意义、dry-run 拦截只覆盖 click 不覆盖 goto；
   其共用的 `BrowserSession._rate_limit` 在异步代码中 `time.sleep` 阻塞事件循环。

**目标**：让规划 / 验证 / 事务 / LLM 回退观测路径只依赖站点无关的后端契约与商品目录
（企业内部系统定位的前置条件），让真实站点使用持久化 / 用户自有浏览器接入，并消除 JD
适配器的危险操作；本地商城全部既有能力零回退。编译技能层（`skill_library.py`）的
站点字面量耦合本 AR 不处理，如实列为已知耦合。

## 2. 需求范围

**In Scope（本 AR 要做的）：**
- F1 站点后端契约 `SiteBackend`，本地商城为第一个实现；`run_task` / `run_cart_transform` / `run_order_sequence` 经契约取目录 / 券 / 权威状态 / 取消订单。
- F2 新增中立商品目录注册表；`site.py` 末尾增加一条注册语句（`site.py` 唯一改动），在模块导入时注册 `PRODUCTS`；`verifier.py`、`skill_induction.py`、`hierarchical.py`、`observation.py`、`expert.py`、`skill_memory.py` 不再从 `site` 导入 `PRODUCTS`，其中 `verifier.py`、`skill_induction.py` 为“显式目录优先、注册表兜底”，其余 4 个模块查注册表；既有调用点结果逐字段不变。
- F3 `BrowserSession` 支持三种接入模式：`ephemeral`（现状，测试 / CI）、`persistent`（专用 profile，有界面，真实站点默认）、`cdp`（接管用户手动启动的 Edge，需显式开关）；限流改为异步；`system.run_remote` 与 `ar029_jd_dryrun.py` 暴露模式参数。
- F4 JD 适配器危险操作修复 + 离线夹具测试。

**Out of Scope（本 AR 不做的）：**
- 企业参考系统（工单 / 审批等非购物后端）—— 下一个 AR。
- `skill_library.py` 中的站点字面量（“加入购物车”“收货人”“林知远先生”、`PRODUCTS`/`PROMOS` 导入）—— 记为已知耦合，随企业技能包 AR 处理。因此内存后端（非本地商城目录）上的**编译技能执行**不在本 AR 验收范围，本 AR 对内存后端只验收规划与验证。
- `step_rl/edge/__init__.py` 对外导出 `PRODUCTS` 保持不变（公开 API 兼容）；`site.py` 除末尾注册语句外不改；`tasks.py` 任务库不改；`scripts/` 下除 `ar029_jd_dryrun.py`（F3 增加模式参数；F4 增加 `--sku` 参数供改量 / 删除指定商品行）外不改。
- `expert.py` 中 `collect_expert_trajectories(server_url=None)` 与 `main()` 在函数内导入 `LocalShopServer` 自起本地商城，属本地商城专用训练工具，保持不变（AC2.1 只约束 `PRODUCTS` / `PROMOS` 目录符号的导入）。
- 淘宝 / Amazon 适配器业务改动（仅自动继承 F3 的会话模式）。
- 从 MCP / browser-use 轨迹导入编译技能、WebArena 基准、README / 研究账本去水分。
- 任何真实提交订单 / 支付 / 取消。

## 3. 功能需求

### 3.1 F1 站点后端契约 SiteBackend

**描述：** 定义运行时所需的最小站点后端接口，运行时不再直接访问本地商城 HTTP 路由。

**触发条件：** `run_task` / `run_cart_transform` / `run_order_sequence` 需要目录、券、权威状态或取消订单时。

**期望行为：**
- 契约提供：商品目录（`CatalogItem` 列表）、券列表（`PromoInfo` 列表）、权威状态（dict，Φ 的唯一输入）、取消订单。
- 本地商城提供默认实现；`run_task(env, instruction, model, tokenizer, ...)` 既有签名与默认行为不变，新增可选关键字参数 `backend` 显式注入后端。
- 未显式注入时，从 `env` 解析默认后端（`env.server.base_url` 存在即构造本地商城后端）；两者皆无时抛 `ValueError`，不静默回退。
- `run_task` 自身不调用 `compute_progress`，验证发生在 `skill_library.run_skill_hierarchy`、`hierarchical.run_hierarchy` / `rollout` 内部。因此 `run_task` 在整个执行期间以 `scoped_catalog(后端目录)`（F2）注册后端目录，使这些内部调用经注册表取得后端目录，而不修改它们的签名；退出时移除本次新增的 pid。本地商城后端目录与已注册的 `PRODUCTS` 完全相同，注册为幂等操作，行为不变。
- `run_cart_transform`、`run_order_sequence` 新增可选关键字参数 `backend`，语义同 `run_task`；二者内部直接调用 `compute_progress` 处显式传入后端目录；`run_task` 调用 `run_cart_transform` 时透传。
- `scoped_catalog` 的作用域按执行上下文（线程 / asyncio 任务）隔离：并发运行的两个会话各自看到自己的后端目录，互不串扰；同一上下文内作用域条目与常驻注册或外层作用域对同一 pid 给出不同名称 / 关键词时抛 `ValueError`（显式失败）。

**异常处理：** 后端取数失败按原异常向上抛出，不吞异常、不返回空目录冒充成功。

**验收标准：**
- AC1.1 Given 一个不含 `server` 属性、目录与 `PRODUCTS` 完全不同的内存后端（pid `t1` 名为“工单打印机”、关键词 (“工单”,)、价格 899、库存 5）与一个记录调用的 env 桩，When `run_task(env, "写一首诗", None, None, backend=mem)`，Then 返回 `fallback_required=True`，`mem.catalog()`、`mem.promos()` 各被调用 1 次，`urllib.request.urlopen` 调用计数为 0；When 用 `run_task` 内部的同一规划入口规划“买两件 工单打印机”，Then `TaskSpec.targets == {"t1": 2}`。
- AC1.6 Given AC1.1 的内存后端，且 `runtime.run_skill_hierarchy` 被替身函数替换（替身在调用时记录 `lookup("t1")` 并返回成功的 rollout），When `run_task(env, "买两件 工单打印机", None, None, backend=mem)`，Then 替身记录到的 `lookup("t1")` 名称为“工单打印机”，`run_task` 返回 `success=True`，且返回后 `lookup("t1")` 为 `None`。
- AC1.7 Given 注入“记录调用并委托给本地商城”的后端，When `run_order_sequence` / `run_cart_transform` 计算最终进度，Then `compute_progress` 收到的 `catalog` 参数为该后端目录（在 `runtime` 模块替换 `compute_progress` 捕获参数断言）。
- AC1.2 Given 既有本地商城调用方式（不传 `backend`），When 运行 unified 30 场景，Then 30/30、0 LLM，与改动前一致。
- AC1.3 Given `env` 无 `server` 属性且未传 `backend`，When 调用 `run_task`，Then 抛 `ValueError`，消息包含 “backend”。
- AC1.4 Given 内存后端的 `catalog()` 抛 `RuntimeError("boom")`，When 调用 `run_task`，Then 同一 `RuntimeError` 向上抛出。
- AC1.5 Given 注入“记录调用并委托给本地商城”的后端，真实 Edge：
  - When 运行购物车加倍并结算（AR028 成功场景），Then 成功且后端 `state()` 调用次数 ≥ 1；
  - When 运行 AR028 订单故障注入（`fault_order_once`，订单创建前返回 500），Then 失败、购物车恢复原数量、后端 `cancel_order` 调用次数 = 0（无订单可取消）；
  - When 运行 AR017 Saga 场景（`stock_overrides={"p4": 0}`，`run_order_sequence(..., compensate=True, backend=...)`，第一单成功、第二单缺货），Then 后端 `cancel_order` 调用次数 = 1，且服务端全部订单为 cancelled。

### 3.2 F2 商品目录注册表与核心模块去站点导入

**描述：** 新增中立模块保存“pid → 名称 / 关键词”目录；本地商城导入时注册 `PRODUCTS`；核心模块改为“显式目录优先、注册表兜底”。

**触发条件：** `compute_progress` 计算 `search_done`；`induce_batch_template` 取目标商品名；`hierarchical` / `observation` / `expert` / `skill_memory` 查商品名或关键词。

**期望行为：**
- `compute_progress(state, url, task, catalog=None)`：`search_done` 可接受查询集合 = 任务 `search_query` ∪ 目标商品关键词；关键词来源依次为传入 `catalog`、注册表。
- `induce_batch_template(task, records, catalog)` 的目标商品名（现为 `PRODUCTS[pid].name`）优先取传入 `catalog`（该参数现已存在），缺失时取注册表，再缺失用 pid。`induce_skill` 本身只用传入 `catalog`、不引用 `PRODUCTS`，不改。
- `hierarchical` / `observation` / `expert` / `skill_memory` 中原 `PRODUCTS.get(pid)` / `PRODUCTS[pid]` 一律改为注册表查询，语义不变（缺失返回 `None`；`expert.py` 原 `pid in PRODUCTS` 分支同理）。
- 因 `step_rl/edge/__init__.py` 第 8 行在导入任何核心模块前导入 `site`，而 `site.py` 末尾注册 `PRODUCTS`，所以任何 `step_rl.edge.*` 导入都先完成注册；既有调用点不传 `catalog` 时结果与改动前逐字段一致。

**注册表语义：**
- `register_catalog(items)`：按 pid 合并；pid 已存在且名称或关键词不同时抛 `ValueError`（不覆盖、不静默）；完全相同时幂等。
- `scoped_catalog(items)`：上下文管理器，进入时在当前执行上下文叠加作用域条目、退出时恢复进入前状态（即移除本次新增的 pid），供运行时 / 测试 / 临时后端隔离使用；进入时若与常驻注册或外层作用域的同一 pid 冲突同样抛 `ValueError`；其他线程 / 任务不可见。
- `lookup(pid)`：返回 (名称, 关键词) 或 `None`。

**异常处理：** 目标商品在显式目录与注册表中都不存在时，仅使用 `search_query`（与现状 `PRODUCTS.get` 缺失行为一致），不抛异常。

**验收标准：**
- AC2.1 Given 上述 6 个模块源码，When 用 `ast` 遍历全部导入语句（含函数内导入），Then 不存在从 `site` 模块导入 `PRODUCTS` 或 `PROMOS` 的语句。
- AC2.2 Given 全部既有 `tests/test_edge_*` 用例（含手工构造 `TaskSpec`、query 为商品关键词如“充电器”的 `search_done` 用例），When 运行，Then 全部通过且不修改任何既有断言。
- AC2.3 Given 显式目录中 pid=`t1`、关键词 (“工单”,)，任务 `search_query`=“x”、targets={t1:1}，When state.query=“工单”，Then `search_done` 为真；When 不传目录且 `t1` 未注册，Then 为假。
- AC2.4 Given 显式目录与注册表都不含目标 pid，When 计算 `search_done` 且 state.query 等于 `search_query`，Then 为真且无异常。
- AC2.5 Given 显式目录含 `t1`=“工单打印机”、`t2`=“审批终端”（均未注册），targets={t1:1, t2:1}，轨迹为分别对两者执行“移除 <名称>”的两个块，When `induce_batch_template`，Then 返回非 `None` 模板，且其单品单元以 `移除 {product}` 结尾。
- AC2.6 Given 显式目录为空、`scoped_catalog` 注册 `t1`/`t2`，When 处理同一轨迹，Then 结果与 AC2.5 相同；Given 显式目录与注册表都不含目标 pid，Then 不抛异常（以 pid 作为名称匹配，按现有语义返回模板或 `None`）。
- AC2.7 Given `scoped_catalog` 注册 `t1`=(“工单打印机”, (“工单”,))，When 对 targets={t1:1}、`require_checkout=True` 的任务做层级分解（`hierarchical.decompose_task`），Then 第一个子任务 `search_query=="工单"` 且 goal 含“工单打印机”；When 计算 `observation._missing_keywords(task, ["product_viewed"])`，Then `result["product_viewed"]` 含“工单打印机”；退出作用域后 `lookup("t1")` 为 `None`。
- AC2.8 Given 已注册的 `p3`，When `register_catalog` 以不同名称注册 `p3`，Then 抛 `ValueError` 且 `lookup("p3")` 仍为原名称“无线充电器”。

### 3.3 F3 真实浏览器接入模式

**描述：** `BrowserSession` 支持 `ephemeral` / `persistent` / `cdp` 三种模式；真实站点（JD CLI、`system.run_remote`）默认 `persistent`。

**触发条件：** 远程适配器 `open_session`。

**期望行为：**
- `ephemeral`：保持现状（launch + new_context，可加载 storage_state），供测试 / CI；`BrowserSession` 构造默认值仍为 `ephemeral`，既有调用方不受影响。
- `persistent`：`launch_persistent_context` 使用专用 profile 目录（默认 `%LOCALAPPDATA%\StepRL\profiles\<site>`；`LOCALAPPDATA` 不存在时 `~/.step_rl/profiles/<site>`），默认有界面；登录一次后跨会话复用。
- `cdp`：`connect_over_cdp` 接管用户已启动的 Edge；必须显式开启（构造参数 `allow_cdp=True` 或环境变量 `STEP_RL_ALLOW_CDP=1`）；端点主机只允许 `127.0.0.1` / `localhost` / `::1`；关闭时只关闭本会话新开的页面，不关闭用户浏览器及其上下文。
- 限流等待改为 `await asyncio.sleep`，不阻塞事件循环。
- `system.run_remote(site, query, mode=...)` 与 `ar029_jd_dryrun.py --browser-mode {ephemeral,persistent,cdp} --cdp-endpoint URL --profile-dir DIR` 暴露模式参数。`run_remote` 默认 `persistent` 且有界面（不再固定 `headless=True`）；仅 `ephemeral` 模式保持 `headless=True`。

**异常处理：**

| 场景 | 处理 |
|------|------|
| `cdp` 未开启开关 | `PermissionError`，提示如何开启，且不发起任何连接 |
| `cdp` 端点主机非本机 | `ValueError`，消息包含该主机名 |
| `cdp` 连接失败 | `RuntimeError`，提示用 `msedge --remote-debugging-port=<port>` 启动 |
| profile 目录不可创建 / 不可写 | `RuntimeError`，消息包含目录路径 |
| 未知模式名 | `ValueError` |

**验收标准：**
- AC3.1 Given 模式 `cdp` 且未开启开关，When `open_session`，Then 抛 `PermissionError`，且 Playwright 未启动。
- AC3.2 Given 端点 `http://10.0.0.5:9222`（已开启开关），When `open_session`，Then 抛 `ValueError`。
- AC3.3 Given 本机端口无监听的端点 `http://127.0.0.1:<空闲端口>`，When `open_session`，Then 抛 `RuntimeError` 且消息包含 `--remote-debugging-port`。
- AC3.4 Given 测试以 `--remote-debugging-port` 在本机启动的 Edge（预先打开 1 个 about:blank 标签页），When 以 `cdp` 打开会话、导航本地商城首页、关闭会话，Then 导航成功；关闭后该 Edge 进程仍存活、CDP 端点仍可连接、预先打开的标签页仍存在、本会话新开的标签页已关闭。
- AC3.5 Given `persistent` 模式访问本地商城并写入 cookie，When 关闭后用同一 profile 目录重开，Then cookie 仍在。
- AC3.6 Given profile 路径指向一个已存在的普通文件，When `persistent` 模式 `open_session`，Then 抛 `RuntimeError` 且消息包含该路径。
- AC3.7 Given 设置 `LOCALAPPDATA=X`，When 计算 site=`jd` 的默认 profile 目录，Then 为 `X/StepRL/profiles/jd`；Given 不设 `LOCALAPPDATA`，Then 为 `~/.step_rl/profiles/jd`。
- AC3.8 Given 模式名 `"foo"`，When 构造会话，Then 抛 `ValueError`。
- AC3.9 Given `min_action_interval=1.0` 的会话进入限流等待，同时一个每 50ms 计数一次的协程并发运行，When 等待结束，Then 计数 ≥ 5 且等待时长 ≥ 0.9s（事件循环未被阻塞：阻塞式 `time.sleep` 只会得到 0–1 次计数；阈值取 5 而非理论值约 20，以容忍全量回归时的调度抖动）。
- AC3.10 Given `ar029_jd_dryrun.py --help`，Then 输出包含 `--browser-mode`、`--cdp-endpoint`、`--profile-dir`，且 `--browser-mode` 默认值为 `persistent`；Given `system.run_remote` 不传 `mode`，Then 适配器以 `mode="persistent"`、`headless=False` 构造；传 `mode="ephemeral"` 时以 `mode="ephemeral"`、`headless=True` 构造（以替身工厂捕获参数断言）。
- AC3.11 Given `persistent` 模式且未显式指定 `headless`，When 构造会话，Then `headless` 为 `False`；Given `BrowserSession` 不传 `mode`，Then 模式为 `ephemeral`（既有调用方行为不变）。

### 3.4 F4 JD 适配器危险操作修复

**描述：** 所有写操作必须唯一定位到目标元素，无法唯一定位时**零动作失败**。

**定义：**
- **危险词表**：沿用 `jd.py` 的 `DANGEROUS`（提交订单、立即购买、去支付、支付、确认支付）。两处用法语义不同：
  - **dry-run 执行拦截（安全闸门，宁严勿松）**：被点击元素的可访问名、`innerText`、`value`、`aria-label` 任一**包含**任一危险词即拒绝（比现状只看 `innerText` 更严）。
  - **`has_submit` 观测信号**：存在可见可点击元素，其可访问名去首尾空白后**以**“提交订单”“立即购买”“去支付”“确认支付”“立即支付”之一**开头**，或**等于**“支付”。因此“提交订单(3)”“去支付 ¥128”为真，“京东支付”页脚链接为假。
- **可点击元素**：`button`、`a[href]`、`[role=button]`、`[role=link]`、`input[type=submit|button]`，且可见（非 `display:none` / `visibility:hidden`、宽高 > 0）。
- **购物车商品行**：带 SKU 属性的行容器，属性清单为常量 `SKU_ATTRS = ("data-sku", "data-skuid")`（ST 校准后如需扩展，只改该常量并补夹具）；行外元素一律不得写入。
- **推荐 / 广告区域**：祖先容器的 id / class / 可访问名命中 `recommend|guess|ad|sponsor|推荐|猜你喜欢|广告|赞助` 的区域。
- **结算总额区域**：可见文本含“应付总额”或“实付款”的最小元素及其后继兄弟节点。

**期望行为：**
- 改量：仅在指定 SKU 的商品行内定位数量输入；未指定 SKU 且商品行 ≠ 1 时零动作失败。
- 删除：仅点击指定 SKU 行内的删除控件；永不点击可访问名含“选中”“清空”“批量”的控件；未指定 SKU 且商品行 ≠ 1 时零动作失败。
- 加购：仅点击推荐 / 广告区域之外、可访问名去空白后等于“加入购物车”的唯一可点击元素；候选数 ≠ 1 时零动作失败。`quantity > 1` 时，从商品主购买区的 SKU 属性（`SKU_ATTRS`）或商品 URL（`item.jd.com/<sku>.html`）取得 SKU，导航到购物车后按 SKU 改量；取不到 SKU 时在点击前零动作失败。
- 行为变化（如实接受）：`signals.amount` 只在结算总额区域存在时有值，商品页为 `None`；`ar029_jd_dryrun.py` 输出的 `product_amount` 随之为 `None`。商品页价格读取不在本 AR 范围。多商品购物车上不指定 SKU 的改量 / 删除零动作失败；`ar029_jd_dryrun.py` 新增 `--sku` 透传给 `--cart-quantity` / `--remove-cart`，ST 清理测试商品时使用。
- 去结算：仅点击推荐 / 广告区域之外、可访问名去空白后以“去结算”开头的唯一可点击元素；候选数 ≠ 1 时零动作失败。
- `has_submit`：按上文观测信号定义判定。
- 金额：仅从结算总额区域读取第一个金额；该区域不存在时返回 `None`。
- 订单号：仅提取紧跟“订单号”标签（允许中英文冒号与空白）的数字串。
- `revision`：= SHA-256(URL + 元素表的 role/name/value 序列) 的前 16 位十六进制；同一页面内容不变时相同，元素表变化时不同。
- dry-run 下 `goto` 目标 URL 命中提交 / 支付路径（`trade.jd.com` 下含 `submit`、`pay` 或 `cashier` 的路径，或任意 `pay.jd.com` / `cashier.jd.com` 主机）时拒绝。

**异常处理：** 所有定位失败返回 / 抛出包含原因的明确错误，不做“取第一个”式兜底。

**验收标准（离线夹具：本地 HTTP 服务提供手写的 JD 结构页面）：**
- AC4.1 Given 购物车页含顶部搜索框 + SKU A、B 两个商品行 + “删除选中商品”，When 对 B 改量为 2，Then 仅 B 行数量值变为 2，搜索框与 A 行值不变。
- AC4.2 Given 同上，When 不指定 SKU 改量，Then 抛错且所有输入值不变。
- AC4.3 Given 同上，When 删除 A，Then 仅 A 行删除控件被点击（页面计数器记录），“删除选中商品”点击次数为 0。
- AC4.4 Given 同上，When 不指定 SKU 删除，Then 抛错且所有点击计数为 0。
- AC4.5 Given 商品页含主购买区“加入购物车”与“猜你喜欢”区内“加入购物车”，When 加购，Then 仅主购买区按钮被点击。
- AC4.6 Given 商品页含两个主购买区“加入购物车”，When 加购，Then 抛错且点击计数为 0。
- AC4.7 Given 页脚含可见链接“京东支付”且无其他危险按钮，When 观测，Then `has_submit` 为假；Given 存在可见按钮“提交订单(3)”或“去支付 ¥128”，Then 为真；Given “提交订单”按钮 `display:none`，Then 为假。
- AC4.8 Given 结算页含推荐商品价 ¥9999 与“应付总额 ¥128.00”，When 读金额，Then 为 128.0；Given 页面无“应付总额 / 实付款”，Then 为 `None`。
- AC4.9 Given 订单页含手机号 13800000000、时间戳 20261127120000 与“订单号：123456789012”，When 提取，Then 结果恰为 ["123456789012"]；Given 无“订单号”标签，Then 为空列表。
- AC4.10 Given 同一页面连续观测两次，Then `revision` 相同；Given 页面增删一个按钮后观测，Then `revision` 不同。
- AC4.11 Given dry-run，When `execute(goto https://trade.jd.com/shopping/order/submitOrder.action)` 或 `goto https://pay.jd.com/x`，Then 返回 `ok=False`，页面未导航。
- AC4.12 Given dry-run 且页面有按钮“提交订单(1)”、按钮“去支付 ¥128”、`aria-label="确认支付"` 的图标按钮，When 分别 `execute(click)` 它们，Then 均返回 `ok=False`，页面点击计数为 0。
- AC4.13 Given 购物车页含主区“去结算”与推荐区“去结算”，When `open_checkout`，Then 仅主区按钮被点击；Given 主区有两个“去结算”，Then 抛错且点击计数为 0。
- AC4.14 Given 商品页主购买区带 `data-sku="B"`，When `add_to_cart(quantity=2)`，Then 加购按钮点击 1 次、随后导航到购物车页且仅 B 行数量为 2；Given 主购买区无 SKU 属性且 URL 不含 SKU，When `add_to_cart(quantity=2)`，Then 抛错且加购按钮点击计数为 0。

## 4. 非功能需求

| 类型 | 指标 | 要求 | 检查口径 |
|------|------|------|----------|
| 回归 | unified 套件 | 30/30、0 LLM、0 tokens | `step-rl eval --suite unified` 的 summary.json |
| 回归 | pytest | 0 failed；passed + 允许的 skip ≥ 303 + 本 AR 新增用例数；本机（Edge 可用）passed ≥ 303 + 新增用例数 − 3（3 = 既有可选依赖 skip）；允许的 skip 仅限可选依赖缺失 / Edge 不可用 | `pytest tests -q` |
| 质量 | ruff | 全部通过 | `ruff check step_rl tests scripts` |
| 隐私 | privacy-scan | CLEAN | `step-rl privacy-scan`；profile 目录与 storage_state 位于仓库外 |
| 安全 | CDP 端点 | 非本机主机 100% 拒绝 | AC3.2 |
| 安全 | 用户浏览器 | cdp 模式关闭会话后 Edge 进程存活 | AC3.4 |
| 安全 | 不可逆动作 | dry-run 下危险点击 / 导航 100% 拒绝 | AC4.11、AC4.12 + `submit_order` 仍抛 `PermissionError` |
| 并发 | 限流不阻塞 | 1.0s 限流期间 50ms 周期协程计数 ≥ 5（阻塞时为 0–1） | AC3.9 |

## 5. 约束与假设

**约束：**
- 既有公开函数签名保持向后兼容（只新增可选参数）；既有 JSON 产物形状不变。
- JD 真实访问遵守 AR029 合规边界：1 会话、动作间隔 ≥ 5s、每 run ≤ 20 页、单笔 ≤ 200 元、登录 / 验证码人工完成、禁止提交 / 支付。
- ST 阶段 JD 加购会改动用户真实购物车，用例结束必须移除测试商品并留证。

**假设：**
- 本地无 AR029 的 JD 真实 HTML 证据；F4 离线夹具按 JD 公开页面结构手写，ST 阶段用户登录后以真实页面校准选择器，并回存脱敏夹具。
- 用户可在 ST 阶段于弹出的 Edge 中手动完成 JD 登录 / 验证码。
- 本机可用系统 Edge（msedge channel）；AC3.4 在 Edge 不可用时 skip。

## 6. 术语说明

| 术语 | 定义 |
|------|------|
| SiteBackend | 运行时所需的站点后端最小契约：目录、券、权威状态、取消订单 |
| 商品目录注册表 | 中立模块中的 pid → (名称, 关键词) 映射；站点在导入时注册，核心模块在未获显式目录时查询 |
| 权威状态 | 来自站点后端（而非页面文本 / 模型自述）的状态，Φ 的唯一输入 |
| persistent 模式 | Playwright 持久化上下文 + 专用 profile 目录 |
| cdp 模式 | 通过 Chrome DevTools Protocol 接管用户已启动的浏览器 |
| 零动作失败 | 定位不唯一时在执行任何写操作之前返回失败 |
