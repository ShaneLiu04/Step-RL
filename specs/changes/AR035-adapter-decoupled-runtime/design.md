# 1 AR概述（必要）

| 组件名称 | Step-RL `step_rl.edge`（统一运行时 / 验证器 / 远程适配器） |
| --- | --- |
| AR系统流水号 | AR035 |
| AR描述 | 运行时与站点解耦：引入 `SiteBackend` 契约与按执行上下文隔离的商品目录注册表，让规划 / 验证 / 事务 / LLM 回退观测路径不再直接依赖本地商城；`BrowserSession` 支持 ephemeral / persistent / cdp 三种接入并改为异步限流；JD 适配器全部写操作改为“唯一定位，否则零动作失败”。本地商城全部既有能力零回退。 |

选定方案：**方案 B（常驻注册表 + `contextvars` 上下文覆盖层）**。

# 2 动态行为（必要）

## 2.1 交互时序图

### 2.1.1 F1/F2：run_task 经后端执行（内存后端 / 本地商城后端同一路径）

```plantuml
@startuml
title AR035 run_task 经 SiteBackend 执行
autonumber
participant "调用方" as C
participant "runtime.run_task" as RT
participant "backend.resolve_backend" as RB
participant "SiteBackend" as B
participant "catalog_registry" as REG
participant "planner.plan_instruction" as P
participant "skill_library.run_skill_hierarchy" as SK
participant "verifier / hierarchical /\nobservation / expert / skill_memory" as CORE

C -> RT: run_task(env, instruction, ..., backend=None|mem)
RT -> RB: resolve_backend(env, backend)
alt backend 显式传入
  RB --> RT: backend
else env.server.base_url 存在
  RB --> RT: LocalShopBackend(env)
else
  RB --> RT: ValueError("... backend ...")
end
RT -> B: catalog()
RT -> B: promos()
RT -> REG: with scoped_catalog(catalog)
note right of REG: ContextVar 覆盖层\n仅当前线程 / asyncio 任务可见\n本地商城目录与常驻 PRODUCTS 相同 → 无新增
RT -> P: plan_instruction(instruction, catalog, promos)
alt spec is None
  RT --> C: fallback_required=True
else cart_transform
  RT -> RT: _cart_transform(env, spec, backend, catalog)
else 一般任务
  RT -> SK: run_skill_hierarchy(env, spec, ...)
  SK -> CORE: decompose_task / compute_progress / prune_elements
  CORE -> REG: lookup(pid)
  REG --> CORE: 覆盖层优先，再常驻层
  SK --> RT: rollout
end
RT -> REG: 退出作用域（恢复进入前覆盖层）
RT --> C: result
@enduml
```

### 2.1.2 F1：购物车事务与 Saga 经后端取状态 / 取消订单

```plantuml
@startuml
title AR035 run_cart_transform / run_order_sequence 经后端
autonumber
participant "runtime" as RT
participant "SiteBackend" as B
participant "skill_library" as SK
participant "verifier.compute_progress" as V

RT -> B: state()
loop 每个目标 pid
  RT -> SK: run_skill(update_quantity)
  RT -> B: state()
  alt 校验失败
    RT -> SK: _rollback_cart(..., backend)
    RT --> RT: return 失败（compensated）
  end
end
opt require_checkout
  RT -> SK: run_skill(checkout)
  RT -> B: state()
  RT -> V: compute_progress(state, url, spec, catalog=后端目录)
  alt 未成功
    opt state.order 存在
      RT -> B: cancel_order(order_id)
    end
    RT -> SK: _rollback_cart
  end
end
== run_order_sequence(compensate=True) ==
loop 每笔订单
  RT -> B: state()（前）
  RT -> SK: run_skill_hierarchy(subtask)
  alt 成功
    RT -> B: state()（后，收集新订单 id）
  else 失败
    loop 已下订单
      RT -> B: cancel_order(id)
    end
  end
end
RT -> B: state()
RT -> V: compute_progress(state, url, task, catalog=后端目录)
@enduml
```

### 2.1.3 F3：三种浏览器接入

```plantuml
@startuml
title AR035 BrowserSession.open_session
autonumber
participant "适配器" as A
participant "BrowserSession" as S
participant "Playwright" as PW
participant "用户 Edge\n(--remote-debugging-port)" as E

A -> S: open_session(storage_state, manual_login)
alt mode == cdp
  S -> S: 开关检查（allow_cdp / STEP_RL_ALLOW_CDP）→ PermissionError
  S -> S: 端点主机 ∈ {127.0.0.1, localhost, ::1} → 否则 ValueError
  S -> PW: start()
  S -> PW: chromium.connect_over_cdp(endpoint)
  PW -> E: CDP 连接
  alt 连接失败
    S --> A: RuntimeError("... msedge --remote-debugging-port=<port> ...")
  end
  S -> E: contexts[0].new_page()（记入 _owned_pages）
else mode == persistent
  S -> S: 校验 / 创建 profile 目录 → RuntimeError(含路径)
  S -> PW: chromium.launch_persistent_context(profile, headless, channel)
else mode == ephemeral
  S -> PW: chromium.launch + new_context(storage_state)
end
== close ==
alt cdp
  S -> E: 仅关闭 _owned_pages（不 close 浏览器 / 默认上下文）
  S -> PW: stop()（断开连接）
else 其他
  S -> PW: context.close / browser.close / stop
end
@enduml
```

# 3 功能点分解（必要）

| **序号** | **功能点名称** | **功能点描述** | srs 追溯 |
| --- | --- | --- | --- |
| 1 | 商品目录注册表 | 新模块 `catalog_registry`：常驻层 `register_catalog`、上下文覆盖层 `scoped_catalog`、查询 `lookup`；冲突抛 `ValueError` | F2 / AC2.8 |
| 2 | 本地商城注册 | `site.py` 末尾注册 `PRODUCTS` 到常驻层（site.py 唯一改动） | F2 |
| 3 | verifier 去站点导入 | `compute_progress(..., catalog=None)`：关键词来源 显式目录 → 注册表 | F2 / AC2.3–2.4 |
| 4 | skill_induction 去站点导入 | `induce_batch_template` 目标商品名 显式目录 → 注册表 → pid | F2 / AC2.5–2.6 |
| 5 | 4 模块去站点导入 | `hierarchical` / `observation` / `expert` / `skill_memory` 的 `PRODUCTS.get/[]/in` 改为 `lookup` | F2 / AC2.1、AC2.7 |
| 6 | SiteBackend 契约与实现 | 新模块 `backend`：`SiteBackend` Protocol、`LocalShopBackend(env)`、`InMemoryBackend`、`resolve_backend` | F1 |
| 7 | run_task 经后端 | `backend=` 参数；取目录 / 券 / 重规划目录经后端；全程 `scoped_catalog` | F1 / AC1.1、1.3、1.4、1.6 |
| 8 | 事务 / Saga 经后端 | `run_cart_transform` / `run_order_sequence` 新增 `backend=`；状态 / 取消订单经后端；`compute_progress` 显式传目录；公开入口同样包作用域 | F1 / AC1.2、1.5、1.7 |
| 9 | persistent 模式 | `launch_persistent_context` + 默认 profile 路径 + 目录校验 + 模式相关 headless 默认 | F3 / AC3.5–3.8、3.11 |
| 10 | cdp 模式 | 显式开关、本机端点白名单、连接失败提示、只关自开页面 | F3 / AC3.1–3.4 |
| 11 | 异步限流 | `_rate_limit` 改协程，全部调用点 `await` | F3 / AC3.9 |
| 12 | 模式参数暴露 | `run_remote(site, query, *, mode, cdp_endpoint, profile_dir)`；`ar029_jd_dryrun.py --browser-mode/--cdp-endpoint/--profile-dir` | F3 / AC3.10 |
| 13 | JD 唯一定位写操作 | 改量 / 删除 / 加购（含按 SKU 改量）/ 去结算：页内脚本标记候选并计数，恰为 1 才执行；`--sku` | F4 / AC4.1–4.6、4.13、4.14 |
| 14 | JD 观测信号与拦截 | `has_submit`、结算总额金额、订单号、`revision`、dry-run 点击 / goto 拦截 | F4 / AC4.7–4.12 |
| 15 | JD 离线夹具 | 本地 HTTP 服务 + 手写 JD 结构页面 + 点击 / 输入计数器 | F4 测试基础 |

# 4 实现设计（必要）

## 4.1 功能实现思路 （必要）

**总体原则**：只新增可选参数与新模块，不改既有公开签名；本地商城路径通过“本地商城后端 + 常驻注册”保持逐字段一致。

1. **F2 先行（依赖倒置）**：新建中立模块 `step_rl/edge/catalog_registry.py`，不导入任何 `step_rl.edge` 模块（避免循环）。`site.py` 末尾 `register_catalog(PRODUCTS.values())`。`step_rl/edge/__init__.py` 第 8 行先导入 `site`，因此任何 `step_rl.edge.*` 导入都先完成常驻注册。6 个核心模块把 `PRODUCTS.get(pid)` 改为 `lookup(pid)`：`lookup` 返回带 `.name` / `.keywords` 属性的 `CatalogEntry`（`NamedTuple`），调用点只改一行，访问语义不变。
2. **方案 B 覆盖层**：`scoped_catalog` 把条目写入模块级 `ContextVar[Mapping[str, CatalogEntry]]` 的新副本，退出时用 token 复位。asyncio 每个 Task 创建时复制上下文、每个新线程从空上下文起步，所以 `suites.run_suite` 的 `asyncio.gather` 并发与 `concurrency.run_concurrent` 的线程并发天然隔离，无需锁或引用计数。常驻层只在导入期写入，读多写少，用一把 `threading.Lock` 保护写入即可。
3. **F1 后端契约**：新建 `step_rl/edge/backend.py`。本地商城 `/api/state` 是按浏览器会话 cookie 区分的，所以 `LocalShopBackend` 的 `state()` / `cancel_order()` 委托 `env.get_state()` / `env.cancel_order()`；`catalog()` / `promos()` 委托 `planner.fetch_catalog/fetch_promos(env.server.base_url)`。运行时其余直接 `env.get_state` / `env.cancel_order` 调用点改为经后端。
4. **入口作用域**：`run_task`、`run_cart_transform`、`run_order_sequence` 三个公开入口都先解析后端、取一次目录、进入 `scoped_catalog`，再调用内部实现 `_cart_transform` / `_order_sequence`；`run_task` 内部直接调用 `_cart_transform`，保证 AC1.1 的 `catalog()` 恰调用 1 次（重规划路径会再调用一次，与现状 `fetch_catalog` 两次一致）。
5. **F3 会话模式**：`BrowserSession.__init__` 新增 `mode`、`profile_dir`、`cdp_endpoint`、`allow_cdp`，`headless` 改为 `Optional[bool]`；所有校验（模式名、开关、端点、profile）在启动 Playwright 之前完成。`JDAdapter` / `RemoteReadOnlyAdapter` 透传这些参数；Taobao / Amazon 经 `**kwargs` 自动继承。
6. **F4 JD 定位**：新增一段页内脚本 `_JD_LOCATE_JS`，按“可点击 / 可见 / 非推荐广告区 / 商品行”规则筛选候选，给唯一候选打 `data-steprl-pick` 标记并返回计数与原因；Python 侧仅在计数 = 1 时对 `[data-steprl-pick]` 执行 `click` / `fill`，否则抛 `RuntimeError`（零动作失败）。观测信号由另一段只读脚本 `_JD_SIGNALS_JS` 产出。

**对现有功能影响**：本地商城全部路径行为不变（AC1.2、AC2.2）；JD `signals.amount` 在商品页变为 `None`（srs 已接受）；`run_remote` 默认改为有界面 persistent（srs 已接受）。不从其他特性移植代码。

## 4.2 功能实现设计（必要）

```plantuml
@startuml
title AR035 用例图
left to right direction
actor "运行时调用方\n(console / suites / system)" as Caller
actor "企业系统后端\n(下一个 AR)" as Ent <<External>>
actor "用户 Edge" as Edge <<External>>
actor "JD 站点" as JD <<External>>
rectangle "step_rl.edge" {
  usecase "经后端规划 / 验证" as UC1
  usecase "购物车事务 / Saga 补偿" as UC2
  usecase "目录作用域隔离" as UC3
  usecase "persistent / cdp 接入" as UC4
  usecase "JD 唯一定位写操作" as UC5
  usecase "dry-run 危险动作拦截" as UC6
}
Caller --> UC1
Caller --> UC2
UC1 ..> UC3 : <<include>>
UC2 ..> UC3 : <<include>>
Ent --> UC1
UC4 --> Edge
UC5 ..> UC4 : <<include>>
UC5 ..> UC6 : <<include>>
UC5 --> JD
@enduml
```

### 4.2.1 流程图

#### (a) scoped_catalog 进入 / lookup

```plantuml
@startuml
title scoped_catalog / lookup
start
partition "scoped_catalog(items) 进入" {
  :overlay = 当前 ContextVar 值（默认空）;
  :new = dict(overlay);
  repeat
    :entry = CatalogEntry(name, tuple(keywords));
    if (pid 在常驻层且定义不同?) then (是)
      :ValueError(pid);
      stop
    elseif (pid 在 overlay 且定义不同?) then (是)
      :ValueError(pid);
      stop
    elseif (pid 在常驻层且定义相同?) then (是)
      :跳过（幂等，不写覆盖层）;
    else (否)
      :new[pid] = entry;
    endif
  repeat while (还有条目?)
  :token = _OVERLAY.set(new);
}
:执行作用域内代码;
:_OVERLAY.reset(token)（异常时同样执行）;
stop
@enduml
```

```plantuml
@startuml
title lookup(pid)
start
if (pid in 当前上下文覆盖层?) then (是)
  :返回覆盖层条目;
elseif (pid in 常驻层?) then (是)
  :返回常驻条目;
else (否)
  :返回 None;
endif
stop
@enduml
```

#### (b) resolve_backend

```plantuml
@startuml
title resolve_backend(env, backend)
start
if (backend 不为 None?) then (是)
  :返回 backend;
  stop
endif
if (env 有 server 且 server.base_url 非空?) then (是)
  :返回 LocalShopBackend(env);
  stop
endif
:ValueError("run_task requires a SiteBackend: pass backend=... or an env with a local server");
stop
@enduml
```

#### (c) BrowserSession.open_session 校验顺序

```plantuml
@startuml
title BrowserSession 模式校验与打开
start
:__init__: mode ∉ {ephemeral, persistent, cdp} → ValueError;
:__init__: headless=None → ephemeral:True / persistent:False / cdp:不适用;
:open_session();
if (mode == cdp?) then (是)
  if (allow_cdp 或 STEP_RL_ALLOW_CDP=1?) then (否)
    :PermissionError（不启动 Playwright）;
    stop
  endif
  if (urlparse(endpoint).hostname ∈ 本机白名单?) then (否)
    :ValueError(含主机名);
    stop
  endif
  :pw.start(); connect_over_cdp(endpoint, timeout=5s);
  if (连接异常?) then (是)
    :pw.stop(); RuntimeError(含 --remote-debugging-port);
    stop
  endif
  :ctx = contexts[0] 或 new_context（记 owned）;
  :page = ctx.new_page()（记 owned）;
elseif (mode == persistent?) then (是)
  :profile = profile_dir 或 default_profile_dir(site);
  if (profile 可创建且可写?) then (否)
    :RuntimeError(含路径)（不启动 Playwright）;
    stop
  endif
  :pw.start(); launch_persistent_context(profile, headless, channel/executable, viewport);
  :page = pages[0] 或 new_page();
else (ephemeral)
  :现状：launch + new_context(storage_state);
endif
:page.set_default_timeout(15000); _last_action = now;
stop
@enduml
```

#### (d) JD 写操作唯一定位（以改量为例）

```plantuml
@startuml
title JD set_cart_quantity(quantity, sku=None)
start
:await _rate_limit();
:清除旧 data-steprl-pick 标记;
:rows = 最外层带 SKU_ATTRS 且非推荐广告区的可见行;
if (sku 为 None?) then (是)
  if (len(rows) == 1?) then (是)
    :row = rows[0];
  else (否)
    :RuntimeError("cart has N rows; pass sku")（零动作）;
    stop
  endif
else (否)
  :row = SKU 值等于 sku 的行;
  if (恰 1 行?) then (否)
    :RuntimeError("sku not found / ambiguous")（零动作）;
    stop
  endif
endif
:inputs = row 内可见的 text/number/无 type 输入框;
if (len(inputs) == 1?) then (否)
  :RuntimeError（零动作）;
  stop
endif
:标记 inputs[0];
:fill(quantity) + dispatch change/blur;
:settle → observe;
stop
@enduml
```

#### (e) JD dry-run execute 拦截

```plantuml
@startuml
title JD execute(action)（allow_submit=False）
start
if (action == goto?) then (是)
  if (is_dangerous_url(url)?) then (是)
    :ActionResult(False, "blocked dangerous navigation")（不导航）;
    stop
  endif
  :await goto(url);
  stop
endif
if (action == click 且有 element?) then (是)
  :locator = [data-eid=eid]，count != 1 → 失败;
  :_JD_CLICK_TARGET_JS 读取可访问名集合
   （aria-labelledby 引用文本、aria-label / title / alt、innerText、value、
    子孙 alt / aria-label / title）与点击目标 URL（所在链接 href、表单 action / formaction）;
  if (任一名称包含 DANGEROUS 任一词?) then (是)
    :ActionResult(False, "blocked dangerous action in dry-run")（不点击）;
    stop
  endif
  if (任一目标 URL 满足 is_dangerous_url?) then (是)
    :ActionResult(False, "blocked dangerous link target in dry-run")（不点击）;
    stop
  endif
  :await _rate_limit(); click; settle;
  stop
endif
:ActionResult(False, "unsupported action");
stop
@enduml
```

**网络层兜底（dry-run，`open_session` 安装，`close` 移除）**：`context.route(is_dangerous_url, _block_dangerous)` 覆盖整个上下文（含脚本 `window.open` 弹出页）。处理规则：

| 请求 | 处理 |
| --- | --- |
| 非本会话页面发出（仅 cdp 模式：请求所在页面及其 opener 都不在 `_owned_pages` 中） | `fallback`，不干预用户标签页 |
| 导航请求 | `fulfill(204)`：取消导航并保持当前文档（`abort` 会留下 chrome-error 页）；弹出页首个导航被 204 时浏览器不创建窗口 |
| 非 GET 且 `is_submit_request`（支付主机，或 trade 主机路径含 `submit`） | `abort("blockedbyclient")` |
| 其余（如结算页读取支付方式的后台 GET） | `fallback`，保证 dry-run 页面正常渲染 |

本会话页面的 `popup` 事件把弹出页登记到 `_owned_pages`，cdp 模式关闭时一并关闭。

### 4.2.2 流程说明

**正常流程**

- **本地商城（既有调用方式不传 backend）**：`resolve_backend` 得到 `LocalShopBackend(env)`；目录与常驻 `PRODUCTS` 完全相同，`scoped_catalog` 全部条目走“常驻层相同 → 跳过”分支，覆盖层不变；内部模块 `lookup` 命中常驻层，结果与改动前 `PRODUCTS.get` 逐字段一致。
- **内存后端（企业系统前置形态）**：目录中 `t1` 不在常驻层，写入当前上下文覆盖层；`plan_instruction` 用后端目录规划出 `{"t1": 2}`；内部 `decompose_task` / `compute_progress` / `observation` 经 `lookup` 取得“工单打印机”；退出后覆盖层复位，`lookup("t1")` 为 `None`。编译技能（`skill_library` 字面量）在内存后端上的执行不在本 AR 验收范围。
- **并发**：`suites.run_suite` 的每个 `asyncio.gather` 子任务、`run_concurrent` 的每个线程各自持有覆盖层副本，互不可见。

**异常流程（必须说明）**

| 场景 | 处理 | 对应 AC |
| --- | --- | --- |
| 无 backend 且 env 无 server | `ValueError`，消息含 “backend” | AC1.3 |
| `backend.catalog()` / `promos()` 抛异常 | 原样上抛，不进入作用域、不返回空目录 | AC1.4 |
| 作用域条目与常驻层 / 外层作用域冲突 | `ValueError(pid)`，覆盖层不变 | AC2.8 |
| 作用域内代码抛异常 | `finally` 中 `reset(token)`，覆盖层恢复 | AC1.6 同理 |
| 订单校验失败且已有订单 | `backend.cancel_order` 后回滚购物车 | AC1.5 |
| cdp 未开开关 / 非本机端点 / 连接失败 | `PermissionError` / `ValueError` / `RuntimeError`，前两者不启动 Playwright；连接失败时先 `pw.stop()` 再抛 | AC3.1–3.3 |
| profile 路径是文件 / 不可写 | `RuntimeError(含路径)`，不启动 Playwright | AC3.6 |
| JD 候选数 ≠ 1 / SKU 缺失 | `RuntimeError(原因)`，零动作 | AC4.2、4.4、4.6、4.13、4.14 |
| JD 危险点击 / 导航 | `ActionResult(False, ...)`，不执行；直接 `goto` 危险 URL → `PermissionError`；漏网的导航 / 提交请求由网络层兜底取消 | AC4.11、4.12 |
| JD 页面导航中执行脚本（上下文销毁） | `_evaluate_with_retry`：观察、信号、定位三类脚本统一最多 4 次，非导航类异常立即上抛 | — |
| JD 信号脚本失败 | `has_submit=None` 并记录 `signals_error`；`verify_checkout_dryrun` 的 `no_submit` 仅在 `has_submit is False` 时成立 | AC4.7 |
| 网络超时（真实站点） | Playwright 超时异常上抛；`run_remote` 捕获后 `ok=False` 记录错误（现状） | — |

**已知风险**

- JD 真实 DOM 与手写夹具不一致：`SKU_ATTRS`、推荐区正则、总额标签、删除确认弹窗需 ST 阶段以真实页面校准；不一致时表现为零动作失败（安全方向）。
- 推荐 / 广告区正则对英文 `ad` 采用**整词匹配**（`(^|[\s_-])ads?([\s_-]|$)`），避免误伤 `btn-addcart`、`header`、`address` 等主区元素；其余词按子串匹配。这是对 srs 正则的收紧实现，语义不变（目标仍是排除推荐 / 广告区）。

## 4.3 接口描述（必要）

无服务器接口、无第三方 SDK 新增；Playwright 使用 `chromium.launch_persistent_context` 与 `chromium.connect_over_cdp`（Playwright Python async API 官方接口）。内部接口如下。

### 4.3.1 `step_rl/edge/catalog_registry.py`（新增）

```python
class CatalogEntry(NamedTuple):
    name: str
    keywords: Tuple[str, ...]

def register_catalog(items: Iterable[Any]) -> None
    # items: 任意带 .pid/.name/.keywords 属性的对象（Product、CatalogItem）
    # 常驻层；同 pid 定义不同 → ValueError；相同 → 幂等

@contextmanager
def scoped_catalog(items: Iterable[Any]) -> Iterator[None]
    # 当前执行上下文覆盖层；冲突 → ValueError；退出恢复

def lookup(pid: str) -> Optional[CatalogEntry]
    # 覆盖层 → 常驻层 → None
```

### 4.3.2 `step_rl/edge/backend.py`（新增）

```python
class SiteBackend(Protocol):
    def catalog(self) -> List[CatalogItem]: ...
    def promos(self) -> List[PromoInfo]: ...
    async def state(self) -> Dict[str, Any]: ...          # Φ 的唯一输入
    async def cancel_order(self, order_id: str) -> Dict[str, Any]: ...

class LocalShopBackend:            # 本地商城
    def __init__(self, env: BrowserEnv) -> None
    # catalog/promos → fetch_catalog/fetch_promos(env.server.base_url)
    # state → await env.get_state()；cancel_order → await env.cancel_order(id)

class InMemoryBackend:             # 测试 / 企业系统前置形态
    def __init__(self, catalog, promos=(), state=None) -> None
    # cancel_order 把 state["orders"] 中对应订单 status 置为 "cancelled"

def resolve_backend(env: Any, backend: Optional[SiteBackend]) -> SiteBackend
```

### 4.3.3 运行时签名（仅新增可选关键字参数）

| 函数 | 变更 |
| --- | --- |
| `runtime.run_task(env, instruction, model, tokenizer, *, ..., backend=None)` | 新增 `backend` |
| `runtime.run_cart_transform(env, spec, *, backend=None)` | 新增 `backend` |
| `runtime.run_order_sequence(env, task, model, tokenizer, *, ..., backend=None)` | 新增 `backend` |
| `verifier.compute_progress(state, url, task, catalog=None)` | 新增 `catalog` |
| `skill_induction.induce_batch_template(task, records, catalog)` | 签名不变，名称来源改为 显式目录 → 注册表 → pid；经注册表解析出的商品名同步并入 `name_map`（回退为 pid 时不并入） |

### 4.3.4 `BrowserSession` / 适配器

```python
BrowserSession(*, site_name, evidence=None, headless: Optional[bool]=None,
               min_action_interval=5.0, max_pages=20,
               mode: str = "ephemeral", profile_dir: Optional[str] = None,
               cdp_endpoint: str = "http://127.0.0.1:9222",
               allow_cdp: Optional[bool] = None)
MODES = ("ephemeral", "persistent", "cdp")
def default_profile_dir(site: str) -> Path        # 模块函数
async def _rate_limit(self) -> None               # 原同步方法改协程
```

- `headless=None` 解析：ephemeral → `True`（现状默认）、persistent → `False`；`JDAdapter` 保持构造默认 `headless=False`。
- `allow_cdp=None` 时读取环境变量 `STEP_RL_ALLOW_CDP == "1"`。
- persistent 模式下 `storage_state` 参数被忽略（登录态在 profile 内），不报错。
- `JDAdapter.__init__` / `RemoteReadOnlyAdapter.__init__` 新增并透传 `mode`、`profile_dir`、`cdp_endpoint`、`allow_cdp`；`RemoteReadOnlyAdapter` 的 `headless` 默认值改为 `Optional[bool] = None`（不传 `mode` 时仍解析为 ephemeral + `True`）。

### 4.3.5 `system.run_remote` 与 CLI

```python
async def run_remote(self, site: str, query: str, *, mode: str = "persistent",
                     cdp_endpoint: Optional[str] = None,
                     profile_dir: Optional[str] = None) -> Dict[str, Any]
# create_adapter(site, mode=mode, headless=(mode == "ephemeral"), [cdp_endpoint], [profile_dir])
```

`ar029_jd_dryrun.py` 新增：`--browser-mode {ephemeral,persistent,cdp}`（默认 `persistent`）、`--cdp-endpoint URL`（默认 `http://127.0.0.1:9222`）、`--profile-dir DIR`（默认 `default_profile_dir("jd")`）、`--sku SKU`（透传给 `--cart-quantity` / `--remove-cart`）。cdp 模式由脚本以 `allow_cdp=True` 构造（选择 `--browser-mode cdp` 即视为显式开启）。

### 4.3.6 `JDAdapter`（F4）

| 方法 | 新语义 |
| --- | --- |
| `set_cart_quantity(quantity, sku=None)` | 指定 SKU 行内唯一数量输入；未指定且行数 ≠ 1 零动作失败 |
| `remove_from_cart(sku=None)` | 指定 SKU 行内唯一删除控件（名称含“删除 / 移除”，且不含“选中 / 清空 / 批量”） |
| `add_to_cart(quantity=1)` | 主区唯一“加入购物车”；`quantity>1` 先取 SKU（按钮最近的 SKU 祖先 → 页面主购买区 SKU，即页面上唯一的非推荐 / 广告区 SKU 值 → URL `item.jd.com/<sku>.html`），取不到在点击前失败；点击后 `goto(CART_URL)` 再 `set_cart_quantity(quantity, sku)` |
| `open_checkout()` | 主区唯一名称以“去结算”开头的可点击元素 |
| `observe()` | `signals.has_submit` / `signals.amount` 来自 `_JD_SIGNALS_JS`；`revision` = sha256(url + role/name/value 序列)[:16] |
| `read_orders()` | `order_ids` = `ORDER_LABEL_RE.findall(text)` |
| `execute(action)` | 见 4.2.1(e) |

常量：`SKU_ATTRS = ("data-sku", "data-skuid")`；`SUBMIT_PREFIXES = ("提交订单", "立即购买", "去支付", "确认支付", "立即支付")`；`ORDER_LABEL_RE = re.compile(r"订单号\s*[:：]?\s*(\d+)")`；`CART_URL = "https://cart.jd.com/cart.action"`（类属性，测试可覆盖）；`PAY_HOSTS = ("pay.jd.com", "cashier.jd.com", "pcashier.jd.com")`；`is_dangerous_url(url)`：主机为 `PAY_HOSTS` 之一或其子域，或主机为 `trade.jd.com`（含子域）且 `unquote` 后的小写路径含 `submit` / `pay` / `cashier`；`is_submit_request(url)`：支付主机，或 trade 主机路径含 `submit`（网络层拦截非 GET 请求用）。既有 `extract_amount`（取最后一个金额）保留以兼容既有测试，新增 `first_amount(text)` 供总额区域使用。

## 4.4 代码设计（必要）

```plantuml
@startuml
title AR035 模块依赖（箭头 = 导入）
package "step_rl.edge" {
  [catalog_registry] as REG #LightGreen
  [backend] as BE #LightGreen
  [site] as SITE
  [planner] as PL
  [runtime] as RT
  [verifier] as V
  [skill_induction] as SI
  [hierarchical] as H
  [observation] as O
  [expert] as EX
  [skill_memory] as SM
  [skill_library] as SL
  [system] as SYS
  package "adapters" {
    [session] as SES
    [jd] as JD
    [remote] as REM
  }
}
SITE --> REG : 末尾 register_catalog(PRODUCTS)
V --> REG
SI --> REG
H --> REG
O --> REG
EX --> REG
SM --> REG
RT --> BE
RT --> REG : scoped_catalog
BE --> PL : CatalogItem / fetch_*
SL --> SITE : 已知耦合（Out of Scope）
JD --> SES
REM --> SES
SYS --> JD : create_adapter(mode=...)
note bottom of REG : 不导入任何 step_rl.edge 模块
@enduml
```

**新增 / 修改文件清单**

| 文件 | 类型 | 内容 |
| --- | --- | --- |
| `step_rl/edge/catalog_registry.py` | 新增 | 4.3.1 |
| `step_rl/edge/backend.py` | 新增 | 4.3.2 |
| `step_rl/edge/site.py` | 修改 | 仅末尾注册一行（+ 一行导入） |
| `step_rl/edge/verifier.py`、`skill_induction.py`、`hierarchical.py`、`observation.py`、`expert.py`、`skill_memory.py` | 修改 | 去 `PRODUCTS` 导入，改 `lookup` / 显式目录 |
| `step_rl/edge/runtime.py` | 修改 | `backend=`、作用域、内部 `_cart_transform` / `_order_sequence` |
| `step_rl/edge/adapters/session.py` | 修改 | 模式、persistent、cdp、异步限流、`default_profile_dir` |
| `step_rl/edge/adapters/jd.py` | 修改 | F4 全部 + 模式透传 |
| `step_rl/edge/adapters/remote.py` | 修改 | 模式透传（业务不改） |
| `step_rl/edge/system.py` | 修改 | `run_remote` 模式参数 |
| `scripts/ar029_jd_dryrun.py` | 修改 | 模式参数 + `--sku` |
| `tests/fixtures/jd/*.html` | 新增 | cart / cart_single / product / product_dup / product_nosku / checkout / checkout_nototal / order / footer 页面 |
| `tests/test_ar035_registry.py`、`test_ar035_backend.py`、`test_ar035_session.py`、`test_ar035_jd_fixtures.py` | 新增 | 第 6 节 |

**MVP 考虑**：`SiteBackend` 只含 4 个方法，是下一个 AR（企业参考系统：后端 API 作 Φ）所需的最小面；`InMemoryBackend` 即企业后端的测试替身形态。

# 5 重构设计（可选）

- `runtime.run_cart_transform` / `run_order_sequence` 拆为“公开入口（解析后端 + 作用域）+ 内部实现”，内部实现逻辑逐行保持，只把 `env.get_state` / `env.cancel_order` 换为 `backend.state` / `backend.cancel_order`，`compute_progress` 增加 `catalog=` 实参。`_rollback_cart` 增加 `backend` 参数。
- `BrowserSession.open_session` 拆为 `_open_ephemeral` / `_open_persistent` / `_open_cdp` 三个私有方法；`close` 按模式分支。
- 不做其他重构；`skill_library` 字面量耦合按 srs 保留。

# 6 测试设计（必要）

| 测试点描述 | 选择测试专项 | 测试因子描述 | 组合方式 | 逻辑覆盖程度 |
| --- | --- | --- | --- | --- |
| 注册表 | DT ①基本功能 ②可靠性 | 层（常驻 / 覆盖）× 定义（相同 / 不同）× 上下文（同任务 / 并发任务 / 线程） | 全遍历 | 判定覆盖 |
| 后端解析 | DT ① | backend（有 / 无）× env.server（有 / 无） | 全遍历 | 判定覆盖 |
| 浏览器模式 | DT ①② | 模式 × 开关 × 端点主机 × profile 状态 | Pairwise | 判定覆盖 |
| JD 定位 | DT ①② | 页面类型 × SKU（指定 / 未指定 / 不存在）× 候选数（0 / 1 / 2） | Pairwise | 判定覆盖 |

## 6.1 单元测试（UT）

| 用例文件 | 覆盖 |
| --- | --- |
| `test_ar035_registry.py` | AC2.1（AST 遍历 6 模块全部 `Import` / `ImportFrom` 节点，含函数内）、AC2.3–2.8；覆盖层：嵌套作用域、异常退出复位、`asyncio.gather` 两任务各自作用域互不可见、两线程各自作用域互不可见、常驻层冲突 `ValueError` |
| `test_ar035_backend.py` | AC1.1（env 桩 + `InMemoryBackend` 计数 + `monkeypatch` `urllib.request.urlopen` 计数 0；`plan_instruction` 规划“买两件 工单打印机”）、AC1.3、AC1.4、AC1.6（替换 `runtime.run_skill_hierarchy`）、AC1.7（替换 `runtime.compute_progress` 捕获 `catalog`）、`InMemoryBackend.cancel_order` |
| `test_ar035_session.py` | AC3.1（替换 `async_playwright` 断言未调用）、AC3.2、AC3.3（空闲端口）、AC3.6、AC3.7（`monkeypatch` `LOCALAPPDATA`）、AC3.8、AC3.9（`min_action_interval=1.0` + 50ms 计数协程）、AC3.10（替身工厂 + `--help` 子进程，同时断言 `--sku` 存在）、AC3.11 |
| `test_ar035_jd_fixtures.py` | AC4.1–AC4.14：`http.server` 线程在 127.0.0.1 随机端口托管 `tests/fixtures/jd/`；页面以 `window.__clicks[id]` 记录点击；`JDAdapter(mode="ephemeral", headless=True, min_action_interval=0)`，`CART_URL` 指向夹具购物车；Edge 不可用时 skip；`is_dangerous_url` 与 `ORDER_LABEL_RE` 另有纯函数用例 |

## 6.2 接口测试

- `SiteBackend` 契约：同一组断言（`catalog()` 返回 `CatalogItem` 列表、`state()` 返回 dict 且含 `cart` / `orders`、`cancel_order` 后订单状态为 cancelled）分别跑 `InMemoryBackend` 与 `LocalShopBackend`（真实 Edge，不可用时 skip）。
- 运行时签名向后兼容：既有全部调用点不传新参数（AC1.2、AC2.2 由既有用例零修改通过保证）。
- `run_remote` 参数契约：AC3.10（mode / headless 组合）。

## 6.3 业务场景测试

- unified 30 场景（`step-rl eval --suite unified`）：30/30、0 LLM（AC1.2）。
- AR028 购物车加倍结算成功 / 订单故障注入、AR017 Saga 补偿，经“记录调用并委托本地商城”的后端（AC1.5，真实 Edge）。
- AC3.4：`subprocess` 启动 `msedge --headless=new --remote-debugging-port=<空闲端口> --user-data-dir=<tmp> about:blank`，经 cdp 会话导航本地商城首页后关闭，断言进程存活、`/json/version` 可达、`/json/list` 仍含 about:blank、本会话标签页已关闭；用例结束终止该 Edge。
- AC3.5：persistent 模式写入本地商城 cookie（`document.cookie`）后重开同一 tmp profile 读取。
- ST（非自动化）：用户手动登录 JD，以 `persistent` 模式跑 搜索 → 商品 → 加购 → 读购物车 → 改量（`--sku`）→ 去结算 dry-run → 删除测试商品（`--sku`），全程不提交 / 支付；保存脱敏 HTML 校准夹具。

## 6.4 异常场景测试

- 后端 `catalog()` 抛错（AC1.4）、作用域内抛错后覆盖层复位、并发冲突定义隔离。
- cdp：未开开关 / 非本机 / 连接拒绝（AC3.1–3.3）；profile 为文件（AC3.6）；未知模式（AC3.8）。
- JD：多行未指定 SKU、SKU 不存在、主区重复按钮、推荐区同名按钮、无 SKU 时 `quantity>1`（AC4.2、4.4、4.6、4.13、4.14）——全部断言点击 / 输入计数为 0（零动作）。
- JD dry-run：危险 goto / 危险点击（含 `aria-label`、带后缀文本）全部拒绝（AC4.11、4.12）；`submit_order` 仍抛 `PermissionError`。
- 回归：`pytest tests -q` 0 failed，passed ≥ 303 + 新增 − 3；`ruff check step_rl tests scripts`；`step-rl privacy-scan` CLEAN。

## 6.5 边界条件矩阵与覆盖率目标

| 对象 | 正常 | 边界 | 异常 / 前置条件违反 |
| --- | --- | --- | --- |
| `register_catalog` | 新 pid 注册 | 空迭代（无操作）；同定义重复注册（幂等） | 同 pid 不同名称或关键词 → `ValueError` 且原条目不变（AC2.8） |
| `scoped_catalog` | 新 pid 进入可见、退出不可见（AC1.6、AC2.7） | 空目录；全部与常驻层相同（本地商城，覆盖层不变）；嵌套两层（内层退出后外层条目仍可见） | 与常驻层 / 外层冲突 → `ValueError`；作用域内抛异常 → 覆盖层复位；并发任务 / 线程互不可见 |
| `lookup` | 覆盖层命中、常驻层命中 | 覆盖层与常驻层同 pid 同定义 | 未注册 → `None`；空字符串 pid → `None` |
| `compute_progress(catalog=)` | 显式目录关键词命中（AC2.3） | `catalog=None` 走注册表；空目录列表走注册表 | 目标 pid 两处都缺 → 仅 `search_query`（AC2.4） |
| `resolve_backend` | 显式 backend；env.server 存在 | `env.server.base_url` 为空串 → 视为无 server | 两者皆无 → `ValueError` 含 “backend”（AC1.3） |
| `InMemoryBackend.cancel_order` | 已有订单置 cancelled | 重复取消同一订单（幂等） | 不存在的订单 id → 返回 `{"ok": False}`，不抛异常 |
| `BrowserSession` 构造 | 三种模式 | `min_action_interval=0`（不等待）；`headless` 显式传值覆盖模式默认 | 未知模式 → `ValueError`（AC3.8） |
| cdp 端点 | `http://127.0.0.1:<port>`、`localhost`、`[::1]` | 端点无端口（按 URL 默认端口） | 非本机主机 → `ValueError`（AC3.2）；无监听 → `RuntimeError`（AC3.3）；未开开关 → `PermissionError`（AC3.1） |
| profile 目录 | 不存在则创建；已存在目录复用（AC3.5） | `LOCALAPPDATA` 未设置 → `~/.step_rl/profiles/<site>`（AC3.7） | 路径为普通文件 → `RuntimeError` 含路径（AC3.6） |
| JD `set_cart_quantity` | 指定 SKU（AC4.1）；单行未指定 SKU | `quantity` < 1 按 1 处理（保留现状 `max(1, q)`） | 多行未指定（AC4.2）；SKU 不存在 / 行内输入框 ≠ 1 → 零动作 |
| JD `add_to_cart` | 主区唯一按钮（AC4.5）；`quantity=2` 按 SKU 改量（AC4.14） | `quantity=1` 不导航购物车 | 主区重复（AC4.6）；`quantity>1` 无 SKU（AC4.14） |
| JD `has_submit` | “提交订单(3)”“去支付 ¥128” 为真 | 名称恰为“支付” 为真 | “京东支付”、隐藏按钮为假（AC4.7） |
| JD 金额 / 订单号 | 应付总额 128.0（AC4.8）；订单号恰 1 个（AC4.9） | 总额区含多个金额取第一个 | 无总额区 → `None`；无“订单号”标签 → `[]` |

**覆盖率目标**：新增模块 `catalog_registry.py`、`backend.py` 语句覆盖 ≥ 95%、判定覆盖 100%（上表每个分支 ≥ 1 用例）；`session.py` 模式分支与 `jd.py` F4 新增 / 修改函数判定覆盖 100%（以上表与 AC 用例逐分支对照）；本机安装 `pytest-cov` 时以 `pytest --cov=step_rl.edge.catalog_registry --cov=step_rl.edge.backend` 测量并在 review 阶段留证，未安装时以“分支 → 用例”对照表留证。

# 7 设计决策记录

| 编号 | 决策 | 备选 | 理由 |
| --- | --- | --- | --- |
| D1 | 目录经 `contextvars` 覆盖层传达（方案 B） | A 全局注册表 + 引用计数；C 全链路显式传参 | B 天然隔离 `asyncio.gather` / 线程并发，无锁无计数；C 违反 AC2.2 与 `skill_library` Out of Scope（用户 2026-11-27 选定 B） |
| D2 | `catalog()` / `promos()` 同步、`state()` / `cancel_order()` 异步 | 全部异步 | 规划器与现有 `fetch_catalog` 为同步；本地商城状态必须经浏览器会话（异步）取得 |
| D3 | 三个公开入口各自解析后端并进入作用域，`run_task` 调内部实现 | 仅 `run_task` 进作用域 | 消除 req 门控 WARN：直接调用 `run_order_sequence` / `run_cart_transform` 也能拿到后端目录；同时保持 `catalog()` 在 `run_task` 中恰调用 1 次 |
| D4 | cdp 关闭只关自开页面并 `pw.stop()`，不调用 `browser.close()` | `browser.close()` | 避免任何清理用户上下文的可能（AC3.4） |
| D5 | JD 写操作由页内脚本标记唯一候选，Python 只对标记元素动作 | Playwright `get_by_role` 链式过滤 | 推荐区祖先判断、SKU 最外层行、可见性规则需遍历祖先，页内脚本一次完成且可返回候选数作为零动作失败依据 |
| D6 | 推荐区英文 `ad` 整词匹配 | srs 子串正则 | 子串会误伤 `btn-addcart` 导致主按钮被排除；整词匹配保持“排除推荐 / 广告区”原意 |
| D7 | 保留 `extract_amount`（取最后一个），新增 `first_amount` | 直接改 `extract_amount` | 既有 `test_edge_adapters` 断言零修改（AC2.2 精神） |
| D8 | dry-run 增加上下文级网络兜底，导航以 204 取消，非 GET 提交请求 abort；cdp 下按页面归属过滤并在 `close` 时 `unroute` | 仅名称 / URL 拦截；`page.route`；全部请求 abort | 名称拦截无法覆盖脚本跳转与 `window.open`；`page.route` 管不到弹出页；后台 GET 全拦会破坏结算页渲染；归属过滤保证不干预用户标签页（review 第 1–2 轮） |
| D9 | 点击拦截读取完整可访问名集合与点击目标 URL | 仅 aria-label / innerText / value / title | `aria-labelledby`、图标按钮 alt、`input[type=image]` 与指向支付页的无害文案链接均可绕过旧规则（review 第 1 轮） |
| D10 | 信号脚本失败时 `has_submit=None`（未知） | 吞异常返回 False | False 会让 `no_submit` 误判为成立，违背“安全方向失败”原则（review 第 1 轮） |
