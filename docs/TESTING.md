# 测试方法与质量证据（AR039）

本文记录 AR039 的"深度测试优化"：做了什么、量到了什么、**哪些结论不能下**。所有数字来自本机真实运行，复现命令附在每节末尾。

## 1. 先说结论

| 项 | 结果 | 不能说明什么 |
|---|---|---|
| 测试数 | 766 passed，3 skipped（此前 699） | 数量不是质量 |
| 全量耗时 | 分片并行 146 s；原来顺序运行约 390 s（8 逻辑核） | 分片看不到跨文件的相互影响，所以 CI 仍然顺序跑 |
| 变异探测（`txn` 8 个模块，314 个变异） | 最终 314 / 314 被检出（其中 21 个靠超时：变异把循环改成了死循环） | 见 §4：测试是照着幸存者写的，这个数是"被调到饱和"，不是独立的质量度量 |
| 变异探测首次诚实运行 | 314 个里 225 个被检出，**89 个幸存**（检出率 72%），幸存集中在 `record`（37）和 `handoff`（18） | — |
| 抗干扰（CPU 饱和下的抖动测试） | 修之前 6 轮失败 5 轮；修之后连续 10、12 轮（8 个占满 CPU 的进程）零失败 | 只覆盖了抖动最严重的两个文件，其余计时测试见 §6 |
| 发现的真实缺陷 | 1 个（Windows 时钟分辨率导致的基线归属错误，§3） | — |

## 2. 工具（全部仅标准库）

- `scripts/pytest_shards.py [-j N] [--plan] [pytest 参数]`：按文件拆分、用上次实测耗时做最长优先均衡，并行跑 pytest。耗时记录在 `outputs/test_durations.json`；没有记录时按文件大小估计。
- `scripts/flake_hunt.py <目标> --rounds N [--burn N] [--idle]`：先起 N 个占满 CPU 的进程，再重复跑目标，按测试 id 统计失败次数，并列出超过 5 s 的慢测试。能在空闲机器上通过、在忙机器上失败的测试，就是坏测试——CI 与分片运行都是忙的。
- `scripts/mutation_probe.py [-m 模块] [--max N] [--seed S] [-j N] [--timeout T] [--control]`：用 `ast` 在 `step_rl/txn` 里一次改一个运算符（比较、`and`/`or`、`in`、`not`、布尔常量），在复制出来的目录里重跑快速测试集；测试失败就算"检出"。行尾加 `# no-mutate` 可以跳过确实等价的变异。结果写入 `docs/results/AR039_mutation.json`。
- `tests/test_ar039_model_based.py`：带种子的模型化测试。随机生成世界与动作序列，用一个独立写的"预言机"判断事务外壳应该给出什么结局，覆盖 committed / refused / compensated / repaired / escalated。每个性质是一个测试，失败时报出种子。
- `tests/test_ar039_gaps.py`：见 §4。
- `tests/test_static_js.py`：`static/*.js` 必须被 `index.html` 引用，且能通过 `node --check`（没有 node 时跳过）。

```bash
python scripts/pytest_shards.py -j 8
python scripts/flake_hunt.py tests/test_ar037_fence_watch.py --rounds 10 --burn 8
python scripts/mutation_probe.py -j 8            # 约 13 分钟（8 核）
python scripts/mutation_probe.py --control       # 必须全部"幸存"，否则探测器本身有问题
```

## 3. 通过抖动测试找到的真实缺陷

**现象：** `test_watch_attributes_the_concurrent_edit…` 与 `test_without_repair…` 在 CPU 忙时失败（6 轮里 5 轮）。

**先排除测试本身：** 测试用 `sleep(0.05)` 等待"观察线程读到同事的修改"，这是赌运气，已改成"读取次数握手"。但只改测试，8 次里仍然 8 次失败。

**根因在核心：** Windows 上 `time.monotonic()` 的分辨率是 15.6 ms（`GetTickCount64`），而 `perf_counter()` 是 100 ns。`WriteFence` 与观察线程各自打时间戳；同事修改之后的快照与"我们的第一次写入"落在同一个时钟刻度里，就会被判成 `stamp == first`，而基线只保留 `stamp < first` 的快照，于是同事的修改被算成了我们的。另外 asyncio 短于一个刻度的定时器会立刻触发，所以靠 `watch=0.01` 的测试时序也不稳。

**修复：** `fence.py` 的默认时钟与 `transaction.py::_watch` 的快照时间戳都改为 `time.perf_counter`；`_settle` 的截止时间仍用 `monotonic`（只是上限，不影响归属）。

**对已发布结果的影响（诚实说明）：** 这个缺陷只出现在"同事修改与我们的第一次写入相隔不足一个刻度"时，后果是**把同事的修改误判为我们的**，因此补偿可能多回滚一点。AR037 / AR038 已发布的试验我**没有重跑**，也没有逐条核对存档数据里有没有受影响的试验；已发布的"假成功 / 静默损坏"指标看的是最终状态，按理不受归属影响，但这一点同样没有重新验证。需要的话应当重跑 `helpdesk-eval`。Linux / macOS 上 `monotonic` 分辨率很高，这个问题不会出现。

## 4. 变异探测：怎么用、怎么会骗人

**第一次 100% 是假的。** 复制出来的目录缺了 `docs/results`，所有测试在复制目录里都失败，于是所有变异"被检出"。修复方式：探测前先在**未变异**的复制上跑一遍（基线闸门），再加 `--control`（未变异的副本必须"幸存"）。现在 `--control` 的 8 个模块全部幸存，说明检出的确来自变异本身。

**幸存者分析：** 89 个幸存变异最后全部被新测试杀死，所以没有一个是"等价变异"——每个都对应一条此前没人断言的行为。例如：哈希链的字段顺序、`ReadPlan` 在解析阶段是否下推、`describe_changes` 对声明删除的措辞、`txn record` 对非 `id` 主键的处理、围栏 409 的正文是否保留中文。`tests/test_ar039_gaps.py` 分三批补了这些断言，共 51 个测试。写测试时有几次是我对被测代码的行为猜错了（例如把 `user: 2` 当成"不是外键"，而代码按"字段名等于集合名且值是其主键"判断），都是改测试而不是改代码。

**这个结果的局限：**

1. **照着幸存者写的测试，检出率必然上升。** 314 / 314 说明"这一组运算符变异无一幸存"，不说明没有别的缺陷。独立的度量需要换一组运算符（常量改动、语句删除、返回值改动）或换一个人写变异——都还没做。
2. **只变异了 `step_rl/txn`，且只有几类运算符（比较、`and`/`or`、`in`、`not`、布尔常量）。** `ops/`、`integrations/`、`edge/` 没有测。
3. **21 个"超时"算检出。** 它们是把循环条件改反后死循环，确实是被发现了，但比"断言失败"弱。
4. **探测的是"快速测试集"（6 个文件）。** 全量测试里别的文件可能还能检出，但不属于这个口径。
5. **哈希向量被固定了。** `digest` 与审计链的哈希值写成了常量（`tests/test_ar039_gaps.py`）。这是有意的：改了序列化方式，旧的审计文件就验证不过。

## 5. 为了能并行而改的东西

- django-helpdesk 与 Edge 的真实测试以前写死端口，并行必撞；现在由 `integrations/django_helpdesk/host.py::free_port()` 分配。
- 计时依赖的测试改成"读取次数握手"，不再靠 `sleep` 猜。

## 6. 还没有做的

- `tests/test_console.py` 里约 190–220 行的固定 `sleep`、`test_ar035_*`、`test_ar036_txn_core.py:221` 没有做过 CPU 饱和下的抖动排查。
- 没有语句 / 分支覆盖率（`pytest-cov` / `coverage` 在内网源装不上）；AR035 里有一次用 `sys.settrace` 的手工测量，不是持续的。
- 没有 hypothesis 式的收缩：模型化测试失败时只报种子，不会自动缩小反例。
- 变异探测没有进 CI（13 分钟太长）；CI 里跑的是普通测试与 `node --check`。
