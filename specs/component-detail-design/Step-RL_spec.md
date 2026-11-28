# Step-RL 组件详细设计（基线 v3.1）

| 字段 | 内容 |
|------|------|
| 组件 | Step-RL |
| 版本 | 3.1（AR001 之前基线） |
| 日期 | 2026-11-03 |
| 状态 | Active |

## 1. 组件职责

Step-RL 是面向 Web 自动化 Agent 的长链路强化学习框架，覆盖：
观测 → 动作生成 → 动作执行/校验 → 稠密奖励 → 策略优化 → 评测部署。

## 2. 现有模块与真实状态

| 模块 | 路径 | 状态 |
|------|------|------|
| Web 环境 | `step_rl/environment/playwright_env.py` | 真实 Playwright 实现，但 finish 无任务校验 |
| 动作校验 | `step_rl/environment/grounding_validator.py` | 规则式奖励，缓存键缺 action 类型 |
| 训练基类 | `step_rl/training/base_trainer.py` | 自定义循环，log-prob 对齐有误 |
| PPO/GRPO | `step_rl/training/*_trainer.py` | 未接 TRL，config 与构造器不匹配 |
| 奖励模型 | `step_rl/reward/progress_estimator.py` | 可用，但标签来源为合成数据 |
| 评测 | `step_rl/evaluation/benchmark.py` | 支持 `--mock` 随机结果，不能作为证据 |
| 测试 | `tests/` | 105 个函数，未覆盖训练器/真实环境 |

## 3. 设计约束

1. **真实性优先**：任何用于结论的指标必须来自真实环境执行，不允许随机数或硬编码。
2. **端侧优先**：以 0.5B–1.5B 模型、16GB 显存为第一目标。
3. **可复现**：固定种子；数据、checkpoint、评测 JSON 全部落盘。
4. **可回退**：创新组合必须在留出集上优于上一最优组合，否则回退。
5. **安全**：动作白名单、URL 白名单、选择器转义、执行超时。

## 4. AR001 的插入点

新增独立子包 `step_rl/edge/`，不改动已验证的底层工具模块，避免与旧训练器耦合：

```
step_rl/edge/
  site.py        # 真实本地商城（HTTP + 服务端状态）
  tasks.py       # 任务规格与训练/留出划分
  verifier.py    # 可执行稠密进度 Φ(s)
  browser.py     # Playwright(msedge) 真实浏览器环境
  expert.py      # 脚本专家真实交互采集轨迹
  policy.py      # Prompt / JSON 解析 / DOM 接地修复
  sft.py         # LoRA 监督微调
  rollout.py     # 真实轨迹采样
  step_grpo.py   # 步级 GRPO + VGDP
  evaluate.py    # 真实评测矩阵
```

## 5. 既有缺陷处理策略

AR001 必须修复会阻断真实实验的缺陷（配置映射、任务注册、finish 校验、KL 返回值）；其余历史 trainer 的深度重构放入后续 AR，避免一次变更过大。

## 6. AR035 站点解耦契约

来源：`specs/changes/AR035-adapter-decoupled-runtime/design.md`。

### 6.1 站点后端 `step_rl/edge/backend.py`

运行时（`run_task` / `run_cart_transform` / `run_order_sequence`）只经 `SiteBackend` 访问站点：

| 方法 | 同步性 | 语义 |
|------|--------|------|
| `catalog()` | 同步 | `List[CatalogItem]` |
| `promos()` | 同步 | `List[PromoInfo]` |
| `state()` | 异步 | 权威状态 dict，Φ 的唯一输入 |
| `cancel_order(order_id)` | 异步 | 取消订单（Saga 补偿） |

实现：`LocalShopBackend(env)`（本地商城；状态按浏览器会话 cookie 区分，故经 `env` 取）、`InMemoryBackend`（测试 / 企业系统前置形态）。未显式注入时由 `resolve_backend` 从 `env.server` 构造本地商城后端，二者皆无抛 `ValueError`。

### 6.2 商品目录注册表 `step_rl/edge/catalog_registry.py`

- 不导入任何 `step_rl.edge` 模块；`site.py` 导入时把 `PRODUCTS` 注册到常驻层。
- `scoped_catalog(items)` 把条目写入 `ContextVar` 覆盖层：按线程 / asyncio 任务隔离，退出复位。
- `lookup(pid)` → 覆盖层 → 常驻层 → `None`，返回 `CatalogEntry(name, keywords)`。
- 核心模块（verifier / skill_induction / hierarchical / observation / expert / skill_memory）不得从 `site` 导入 `PRODUCTS` / `PROMOS`。已知例外：`skill_library.py`（站点字面量耦合，随企业技能包 AR 处理）。

### 6.3 真实浏览器接入 `adapters/session.py`

| 模式 | 用途 | 关键约束 |
|------|------|----------|
| `ephemeral` | 测试 / CI（默认） | launch + new_context |
| `persistent` | 真实站点默认 | 专用 profile（`%LOCALAPPDATA%\StepRL\profiles\<site>`），默认有界面 |
| `cdp` | 接管用户 Edge | 显式开关；仅本机端点；只关闭本会话页面 |

限流为协程（`await _rate_limit()`）。

### 6.4 真实站点写操作原则

写操作必须唯一定位目标元素，否则零动作失败；dry-run 拦截危险点击（完整可访问名含危险词，或点击目标链接 / 表单指向危险 URL）与危险导航（提交 / 支付 / 收银台 URL）；另在浏览器上下文安装网络层兜底：危险导航以 204 取消、非 GET 提交请求中止，cdp 模式只作用于本会话页面并在关闭时移除。信号无法读取时按“未知”处理，不得当作“安全”。
