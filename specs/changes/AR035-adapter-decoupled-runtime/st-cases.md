# AR035 ST 验收测试用例

| 字段 | 内容 |
|------|------|
| AR 编号 | AR035 |
| 关联 srs.md | ./srs.md |
| 生成日期 | 2026-11-28 |
| 执行方式 | 自动化（pytest JUnit 报告逐用例回填）+ CLI（unified / ruff / privacy-scan）+ 1 条真实京东 MANUAL 用例 |

> 每条用例的“实际结果”由本轮执行的 JUnit 报告生成，列出覆盖该验收标准的测试函数及其结果；含真实 Edge 的用例已在本机执行（无 skip）。

## 测试用例列表

### ST-001：AC1.1 内存后端无服务器 / 网络运行，规划使用后端目录

**关联需求：** srs.md §3.1 F1 AC1.1　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_ac11_memory_backend_without_server_or_network`

**状态：** PASS

---

### ST-002：AC1.2 本地商城既有调用方式 unified 30/30、0 LLM

**关联需求：** srs.md §3.1 F1 AC1.2　**测试类型：** 回归测试　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** `step-rl eval --suite unified`：30/30，LLM 步 0

**状态：** PASS

---

### ST-003：AC1.3 无 server 且无 backend → ValueError(backend)

**关联需求：** srs.md §3.1 F1 AC1.3　**测试类型：** 异常处理　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 4/4 通过：`test_ac13_no_server_and_no_backend_raises_value_error`、`test_ac13_resolve_backend_empty_base_url_or_no_server_raises`、`test_ac13_resolve_backend_explicit_returned_as_is`、`test_ac13_resolve_backend_local_server_builds_local_backend`

**状态：** PASS

---

### ST-004：AC1.4 后端 catalog / promos 异常原样上抛

**关联需求：** srs.md §3.1 F1 AC1.4　**测试类型：** 异常处理　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 2/2 通过：`test_ac14_catalog_error_propagates_unchanged`、`test_ac14_promos_error_propagates_unchanged`

**状态：** PASS

---

### ST-005：AC1.5 真实 Edge：AR028 成功 / 故障回滚、AR017 Saga 经后端取消订单

**关联需求：** srs.md §3.1 F1 AC1.5　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 4/4 通过：`test_ac15_ar017_saga_cancels_through_backend`、`test_ac15_ar028_fault_order_rolls_back_without_cancel`、`test_ac15_ar028_success_goes_through_backend_state`、`test_contract_local_shop_backend_real_edge`

**状态：** PASS

---

### ST-006：AC1.6 执行期间后端目录对层级分解可见，返回后复位

**关联需求：** srs.md §3.1 F1 AC1.6　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_ac16_scoped_catalog_visible_to_hierarchy_then_removed`

**状态：** PASS

---

### ST-007：AC1.7 订单序列 / 购物车事务的 compute_progress 收到后端目录

**关联需求：** srs.md §3.1 F1 AC1.7　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 2/2 通过：`test_ac17_cart_transform_passes_backend_catalog`、`test_ac17_order_sequence_passes_backend_catalog`

**状态：** PASS

---

### ST-008：AC2.1 6 个核心模块无 site.PRODUCTS / PROMOS 导入（AST）

**关联需求：** srs.md §3.2 F2 AC2.1　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 7/7 通过：`test_all_core_modules_have_no_site_catalog_import`、`test_core_module_does_not_import_products_or_promos_from_site[expert]`、`test_core_module_does_not_import_products_or_promos_from_site[hierarchical]`、`test_core_module_does_not_import_products_or_promos_from_site[observation]`、`test_core_module_does_not_import_products_or_promos_from_site[skill_induction]`、`test_core_module_does_not_import_products_or_promos_from_site[skill_memory]` 等 7 个

**状态：** PASS

---

### ST-009：AC2.2 既有 tests/test_edge_* 零修改通过

**关联需求：** srs.md §3.2 F2 AC2.2　**测试类型：** 回归测试　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 190/190 通过：`test_evidence_writer_blocks_path_traversal`、`test_evidence_writer_paths`、`test_evidence_writer_redacts_secrets`、`test_jd_helpers_are_real_and_safe`、`test_jd_submit_is_disabled_in_dry_run`、`test_local_adapter_golden_contract` 等 190 个

**状态：** PASS

---

### ST-010：AC2.3 显式目录关键词命中；未注册且无目录为假

**关联需求：** srs.md §3.2 F2 AC2.3　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 2/2 通过：`test_search_done_false_without_catalog_when_pid_unregistered`、`test_search_done_true_via_explicit_catalog_keyword`

**状态：** PASS

---

### ST-011：AC2.4 目录与注册表均无目标 pid → 仅按 search_query

**关联需求：** srs.md §3.2 F2 AC2.4　**测试类型：** 边界条件　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_search_done_true_when_query_equals_search_query_and_pid_unknown_anywhere`

**状态：** PASS

---

### ST-012：AC2.5 induce_batch_template 使用显式目录名称

**关联需求：** srs.md §3.2 F2 AC2.5　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_induce_batch_template_uses_explicit_catalog_for_unregistered_pids`

**状态：** PASS

---

### ST-013：AC2.6 注册表作用域名称等价；未知 pid 不抛异常

**关联需求：** srs.md §3.2 F2 AC2.6　**测试类型：** 边界条件　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 2/2 通过：`test_induce_batch_template_resolves_names_from_scoped_registry_with_empty_catalog`、`test_induce_batch_template_unknown_pids_do_not_raise`

**状态：** PASS

---

### ST-014：AC2.7 作用域条目进入层级分解与观测，退出后复位

**关联需求：** srs.md §3.2 F2 AC2.7　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_hierarchical_and_observation_use_scoped_registry_entry`

**状态：** PASS

---

### ST-015：AC2.8 同 pid 不同定义注册 → ValueError，原条目不变

**关联需求：** srs.md §3.2 F2 AC2.8　**测试类型：** 异常处理　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_register_catalog_rejects_different_name_for_resident_pid`

**状态：** PASS

---

### ST-016：AC3.1 cdp 未开开关 → PermissionError，Playwright 未启动

**关联需求：** srs.md §3.3 F3 AC3.1　**测试类型：** 异常处理　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 4/4 通过：`test_ac3_1_cdp_without_switch_raises_permission_error_and_no_playwright`、`test_ac3_1_env_switch_other_than_one_is_denied`、`test_ac3_1_explicit_allow_cdp_false_is_denied`、`test_ac3_1_switch_is_checked_before_endpoint_host`

**状态：** PASS

---

### ST-017：AC3.2 非本机端点 → ValueError

**关联需求：** srs.md §3.3 F3 AC3.2　**测试类型：** 异常处理　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 6/6 通过：`test_ac3_2_env_switch_enables_cdp_then_host_check_applies`、`test_ac3_2_non_local_endpoint_raises_value_error_with_host`、`test_ac3_2_other_non_local_hosts_rejected[http://0.0.0.0:9222-0.0.0.0]`、`test_ac3_2_other_non_local_hosts_rejected[http://127.0.0.1.evil.com:9222-127.0.0.1.evil.com]`、`test_ac3_2_other_non_local_hosts_rejected[http://192.168.1.10:9222-192.168.1.10]`、`test_ac3_2_other_non_local_hosts_rejected[http://example.com:9222-example.com]`

**状态：** PASS

---

### ST-018：AC3.3 无监听端点 → RuntimeError 提示 --remote-debugging-port

**关联需求：** srs.md §3.3 F3 AC3.3　**测试类型：** 异常处理　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_ac3_3_cdp_connect_failure_runtime_error_mentions_debug_port`

**状态：** PASS

---

### ST-019：AC3.4 真实 Edge cdp 接管：用户浏览器、端点、预开标签页存活，自开标签页关闭

**关联需求：** srs.md §3.3 F3 AC3.4　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_ac3_4_cdp_session_leaves_user_browser_and_preopened_tab_alone`

**状态：** PASS

---

### ST-020：AC3.5 persistent profile 跨会话保留 cookie（真实 Edge）

**关联需求：** srs.md §3.3 F3 AC3.5　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_ac3_5_persistent_profile_keeps_cookie_across_sessions`

**状态：** PASS

---

### ST-021：AC3.6 profile 路径为文件 → RuntimeError(含路径)

**关联需求：** srs.md §3.3 F3 AC3.6　**测试类型：** 异常处理　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 2/2 通过：`test_ac3_6_profile_dir_under_a_file_raises_runtime_error_with_path`、`test_ac3_6_profile_path_is_file_raises_runtime_error_with_path`

**状态：** PASS

---

### ST-022：AC3.7 默认 profile 目录（有 / 无 LOCALAPPDATA）

**关联需求：** srs.md §3.3 F3 AC3.7　**测试类型：** 边界条件　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 2/2 通过：`test_ac3_7_default_profile_dir_falls_back_to_home`、`test_ac3_7_default_profile_dir_uses_localappdata`

**状态：** PASS

---

### ST-023：AC3.8 未知模式 → ValueError

**关联需求：** srs.md §3.3 F3 AC3.8　**测试类型：** 异常处理　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_ac3_8_unknown_mode_raises_value_error_at_construction`

**状态：** PASS

---

### ST-024：AC3.9 异步限流不阻塞事件循环

**关联需求：** srs.md §3.3 F3 AC3.9　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_ac3_9_rate_limit_does_not_block_event_loop`

**状态：** PASS

---

### ST-025：AC3.10 CLI 与 run_remote 暴露模式参数，真实站点默认 persistent 有界面

**关联需求：** srs.md §3.3 F3 AC3.10　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 4/4 通过：`test_ac3_10_cli_help_exposes_browser_mode_options`、`test_ac3_10_run_remote_defaults_to_persistent_headed`、`test_ac3_10_run_remote_ephemeral_is_headless`、`test_ac3_10_run_remote_forwards_cdp_endpoint_and_profile_dir`

**状态：** PASS

---

### ST-026：AC3.11 模式默认值与既有调用方兼容

**关联需求：** srs.md §3.3 F3 AC3.11　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 2/2 通过：`test_ac3_11_default_mode_is_ephemeral_and_headless_true`、`test_ac3_11_persistent_defaults_to_headed`

**状态：** PASS

---

### ST-027：AC4.1 按 SKU 改量只改目标行

**关联需求：** srs.md §3.4 F4 AC4.1　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_ac41_set_quantity_targets_only_sku_row`

**状态：** PASS

---

### ST-028：AC4.2 多行未指定 SKU 改量 → 零动作失败

**关联需求：** srs.md §3.4 F4 AC4.2　**测试类型：** 异常处理　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_ac42_set_quantity_without_sku_on_multi_row_fails_zero_action`

**状态：** PASS

---

### ST-029：AC4.3 按 SKU 删除只点目标行删除控件

**关联需求：** srs.md §3.4 F4 AC4.3　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_ac43_remove_clicks_only_sku_row_delete`

**状态：** PASS

---

### ST-030：AC4.4 多行未指定 SKU 删除 → 零动作失败

**关联需求：** srs.md §3.4 F4 AC4.4　**测试类型：** 异常处理　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_ac44_remove_without_sku_on_multi_row_fails_zero_action`

**状态：** PASS

---

### ST-031：AC4.5 加购只点主购买区按钮

**关联需求：** srs.md §3.4 F4 AC4.5　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_ac45_add_to_cart_clicks_only_main_buy_area`

**状态：** PASS

---

### ST-032：AC4.6 主区两个加购按钮 → 零动作失败

**关联需求：** srs.md §3.4 F4 AC4.6　**测试类型：** 异常处理　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_ac46_add_to_cart_with_two_main_candidates_fails_zero_action`

**状态：** PASS

---

### ST-033：AC4.7 has_submit：页脚支付链接 / 可见提交按钮 / 隐藏按钮

**关联需求：** srs.md §3.4 F4 AC4.7　**测试类型：** 边界条件　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 3/3 通过：`test_ac47_footer_pay_link_is_not_submit`、`test_ac47_hidden_submit_button_is_not_submit`、`test_ac47_visible_submit_buttons_set_has_submit`

**状态：** PASS

---

### ST-034：AC4.8 金额只取应付总额区域；无标签为 None

**关联需求：** srs.md §3.4 F4 AC4.8　**测试类型：** 边界条件　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 3/3 通过：`test_ac48_amount_comes_from_total_region`、`test_ac48_amount_none_without_total_label`、`test_ac48_product_page_amount_is_none`

**状态：** PASS

---

### ST-035：AC4.9 订单号只认“订单号”标签

**关联需求：** srs.md §3.4 F4 AC4.9　**测试类型：** 边界条件　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 2/2 通过：`test_ac49_read_orders_extracts_only_labelled_ids`、`test_ac49_read_orders_without_label_is_empty`

**状态：** PASS

---

### ST-036：AC4.10 revision 稳定且随元素变化

**关联需求：** srs.md §3.4 F4 AC4.10　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 1/1 通过：`test_ac410_revision_stable_then_changes_with_elements`

**状态：** PASS

---

### ST-037：AC4.11 dry-run 危险 goto 拒绝且不导航

**关联需求：** srs.md §3.4 F4 AC4.11　**测试类型：** 异常处理　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 3/3 通过：`test_ac411_dry_run_goto_allows_safe_url`、`test_ac411_dry_run_goto_blocks_dangerous_urls[https://pay.jd.com/x]`、`test_ac411_dry_run_goto_blocks_dangerous_urls[https://trade.jd.com/shopping/order/submitOrder.action]`

**状态：** PASS

---

### ST-038：AC4.12 dry-run 危险点击拒绝且点击 0 次

**关联需求：** srs.md §3.4 F4 AC4.12　**测试类型：** 异常处理　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 5/5 通过：`test_ac412_dry_run_click_allows_safe_element`、`test_ac412_dry_run_click_blocks_dangerous_elements[#icon-icon]`、`test_ac412_dry_run_click_blocks_dangerous_elements[#pay-pay]`、`test_ac412_dry_run_click_blocks_dangerous_elements[#submit1-submit1]`、`test_ac412_dry_run_click_blocks_dangerous_input_value`

**状态：** PASS

---

### ST-039：AC4.13 去结算只点主区按钮；两个主区按钮零动作失败

**关联需求：** srs.md §3.4 F4 AC4.13　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 2/2 通过：`test_ac413_open_checkout_clicks_only_main_area_button`、`test_ac413_open_checkout_with_two_main_buttons_fails_zero_action`

**状态：** PASS

---

### ST-040：AC4.14 add_to_cart(quantity>1) 按 SKU 改量；无 SKU 点击前失败

**关联需求：** srs.md §3.4 F4 AC4.14　**测试类型：** 正常路径　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 3/3 通过：`test_ac414_add_to_cart_quantity_navigates_to_cart_and_sets_sku_row`、`test_ac414_add_to_cart_quantity_takes_sku_from_item_url`、`test_ac414_add_to_cart_quantity_without_sku_fails_before_click`

**状态：** PASS

---

### ST-041：BND 设计边界矩阵（单行购物车、未知 / 推荐区 SKU、quantity<1、行内控件、多金额、主购买区 SKU、cdp 无端口 / 无上下文）

**关联需求：** srs.md design §6.3–6.5 BND　**测试类型：** 边界条件　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 14/14 通过：`test_boundary_add_quantity_uses_main_buy_area_sku`、`test_boundary_add_to_cart_quantity_one_does_not_open_cart`、`test_boundary_in_row_bulk_delete_controls_are_excluded`、`test_boundary_quantity_below_one_is_clamped_to_one`、`test_boundary_recommendation_sku_is_not_a_cart_row`、`test_boundary_row_without_exactly_one_quantity_input_fails_zero_action[N]` 等 14 个

**状态：** PASS

---

### ST-042：GRD dry-run 护栏加固（隐性名称、链接 / 表单目标、网络层兜底、弹窗、后台提交、cdp 归属、信号失败、导航重试）

**关联需求：** srs.md design §6.4 / D8–D10 GRD　**测试类型：** 异常处理　**优先级：** High

**期望结果：** 见 srs.md 对应验收标准

**实际结果：** 45/45 通过：`test_is_dangerous_url_negative[]`、`test_is_dangerous_url_negative[http://127.0.0.1:8000/checkout.html]`、`test_is_dangerous_url_negative[https://cart.jd.com/cart.action]`、`test_is_dangerous_url_negative[https://item.jd.com/1.html]`、`test_is_dangerous_url_negative[https://pay.jd.com.evil.example/x]`、`test_is_dangerous_url_negative[https://trade.jd.com/shopping/order/getOrderInfo.action]` 等 45 个

**状态：** PASS

---

### ST-043：真实京东只读 + 购物车 dry-run（MANUAL）

**关联需求：** srs.md §3.3 F3 / §3.4 F4、§5 约束（AR029 合规边界）　**测试类型：** 正常路径 + 校准　**优先级：** High

**前置条件：**
- 用户在 `persistent` 模式弹出的 Edge 中手动完成京东登录 / 验证码；单笔 ≤ 200 元、≤ 20 页、动作间隔 ≥ 5s

**测试步骤：**
1. `python scripts/ar029_jd_dryrun.py --browser-mode persistent --manual-login --query <关键词> --pick-first --add-to-cart --to-checkout`
2. 记录测试商品 SKU；`--cart-quantity 2 --sku <SKU>` 改量
3. `--remove-cart --sku <SKU>` 移除测试商品，确认购物车恢复
4. 以脱敏真实 HTML 校准 `SKU_ATTRS`、推荐区规则、总额标签，回存夹具

**期望结果：**
- 全程未提交订单、未支付；金额读自应付总额；改量 / 删除只作用于测试 SKU；结束后购物车无测试商品

**实际结果：** 未执行——需要用户在场完成人工登录

**状态：** BLOCKED

---

## 执行摘要

| 总计 | 通过 | 失败 | 阻塞 |
|------|------|------|------|
| 43 | 42 | 0 | 1 |

## ST 执行报告

| 字段 | 内容 |
|------|------|
| 执行日期 | 2026-11-28 |
| 执行结果 | PASS（自动化部分）· 真实京东用例 BLOCKED |
| 执行轮次 | 第 1 轮 |

### 需求覆盖矩阵

| 需求 | 测试用例 | 结果 |
|------|---------|------|
| §3.1 F1 | ST-001, ST-002, ST-003, ST-004, ST-005, ST-006, ST-007 | PASS |
| §3.2 F2 | ST-008, ST-009, ST-010, ST-011, ST-012, ST-013, ST-014, ST-015 | PASS |
| §3.3 F3 | ST-016, ST-017, ST-018, ST-019, ST-020, ST-021, ST-022, ST-023, ST-024, ST-025, ST-026 | PASS |
| §3.4 F4 | ST-027, ST-028, ST-029, ST-030, ST-031, ST-032, ST-033, ST-034, ST-035, ST-036, ST-037, ST-038, ST-039, ST-040 | PASS |
| design §6.3–6.5 | ST-041 | PASS |
| design §6.4 / D8–D10 | ST-042 | PASS |
| §3.4 F4（真实站点） | ST-043 | BLOCKED |

**需求覆盖率：** srs 验收标准 40/40（100%）均有自动化用例；真实站点校准 1 条待人工执行

### 测试执行汇总

| 类型 | 总计 | 通过 | 失败 | 阻塞 |
|------|------|------|------|------|
| 正常路径 | 19 | 19 | 0 | 0 |
| 回归测试 | 2 | 2 | 0 | 0 |
| 异常处理 | 14 | 14 | 0 | 0 |
| 边界条件 | 7 | 7 | 0 | 0 |
| 正常路径（MANUAL） | 1 | 0 | 0 | 1 |
| **合计** | **43** | **42** | **0** | **1** |

### 回归与非功能

| 检查 | 结果 |
|------|------|
| `pytest tests -q` | 527 passed / 3 skipped / 0 failed（共 530） |
| unified 套件 | 30/30 · LLM 步 0 |
| ruff --no-cache | All checks passed |
| privacy-scan | CLEAN |
| 覆盖率（标准库 settrace） | catalog_registry 100% · backend 100% · session 90.6% · jd 86.5%（未覆盖行均为 AR035 前既有代码） |

### 遗留问题

| 严重性 | 描述 | 处理方式 |
|-------|------|---------|
| — | ST-043 真实京东校准需用户人工登录 | 用户在场时执行；执行前不归档 |

### 结论

> 自动化部分 Go：srs 全部验收标准、设计边界与护栏用例通过，无回归。整体判定待 ST-043 真实京东用例执行后由用户确认 Go / No-Go，届时再归档。
