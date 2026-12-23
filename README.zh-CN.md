<p align="center">
  <img src="assets/banner.png" alt="Agent Ratchet Banner" width="100%" />
</p>

<h1 align="center">Agent Ratchet</h1>

<p align="center">
  <strong>专为 AI Agent 打造的摩擦反转多池调度网关：<code>TokenGuard</code> 裸派门禁、50% 棘轮硬门 <code>RatchetGate</code>、故障理由机械探活 <code>OverrideVerifier</code>、Little 定律 WIP 并发上限、A2A 状态机账本与 1-Call 零参数极速派工。</strong>
</p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="benchmarks/PILOT_REPORT.md">四阶段实测报告</a> ·
  <a href="docs/ARCHITECTURE.md">架构设计</a> ·
  <a href="docs/HARD_GATES.md">12 条硬门禁</a> ·
  <a href="docs/PLUGIN_GUIDE.md">插件与参考适配器指南</a>
</p>

---

## 为什么需要 Agent Ratchet？

当 AI Agent 直接裸调 `spawn` 只需 **1 步**，而走外部 API、远程 SSH 工作机、Git Worktree、浏览器或同行 Agent 需要 **5–9 步** 时，**摩擦差永远会击败书面规则**。

### 现场实测数据 vs. v0.2.x 机制断言（明确区分）

**一、现场实测数据（2026 年 12 月四阶段真实观测）：**
1. **阶段 1（无网关基线）**：即使写了明确规则，**110/112 = 98.2%** 仍落入 `subagent`（非子 Agent 占比仅 **1.8%**）。
2. **阶段 2（受控试点）**：自动路由将非子 Agent 占比迅速拉升至 **7/10 = 70.0%**。
3. **阶段 3（50% 复测窗口 1）**：绕过网关直写账本 + 过期“通道未验证”理由模板复用 8 次，占比回落至 **4/15 = 26.7%**。
4. **阶段 4（50% 复测窗口 2）**：全天 53 笔账本派工外叠加 **44 次裸派**（真实分母 97），非子 Agent 真实占比从账本内 **30.2%** 跌至 **16.5%**，且 19/53 笔账本派工仍通过 `kind`/`needs` 博弈与模板化故障借口强选 `subagent`。

**二、v0.2.x 机制强制下限（对抗测试集与离线仿真验证；生产复测待跑）：**
- **v0.2.1** 通过 `TokenGuard`、`RatchetGate`、`OverrideVerifier` 与 1-Call `PromptClassifier` 在机制层强制要求非子 Agent 占比 **>= 50%**。该结论当前由 **61/61 项对抗测试与离线仿真**验证，属于**机制断言，而非已完成部署后的现场实测数据**。

<p align="center">
  <img src="assets/benchmark-friction.png" alt="四阶段现场实测与 v0.2.x 机制下限对比" width="100%" />
</p>

---

## v0.2.x 针对四大根源的结构性修复

| 现场实测故障模式 | v0.2.x 结构性解法 | 核心模块 |
| :--- | :--- | :--- |
| **44 次裸派**绕过网关直接 `spawn` | **`TokenGuard` 裸派门禁**：仅网关批准 `subagent` 时签发 HMAC-SHA256 账本绑定一次性令牌（`dg_tok_<payload>.<sig>`）；提供 `PreToolUse` 钩子（退出码 `2`）与 MCP 代理拦截无令牌裸派并写入 `bare-spawns.jsonl` *（详见下方前置条件）* | `token_guard.py`、`ledger.py`、`examples/hooks/pre_spawn_guard.py`、`examples/hooks/mcp_spawn_proxy.py` |
| **19/53 强选 `subagent`**（`kind`/`needs` 博弈） | **50% 棘轮硬门 `RatchetGate` + 反博弈路由**：真实占比 < 50% 时硬拒新 `subagent`（`RATCHET_GATE_BLOCKED`）；滚动占比 >= 40% 动态扣分；`INVALID_KIND` 与 `needs` 博弈惩罚 | `gates.py`、`router.py` |
| **模板化 / 虚假故障 `override`** 沿用全天 | **机械探活 `OverrideVerifier`**：要求 15 分钟内冷却/失败回执或实时 `pool.health()` 探活失败（池健康直接拒单 `OVERRIDE_POOL_ACTUALLY_HEALTHY`）；24h 模板指纹去重（`OVERRIDE_TEMPLATE_REUSE_BLOCKED`）与过期日期拦截 | `override_verifier.py`、`dashboard.py` |
| **外部池 5–9 步摩擦** vs. 1 步裸调 `spawn` | **零参数 1-Call 体验**：零 LLM 确定性中英双语 `PromptClassifier`（覆盖 `修这个bug`、`修复登录报错` 等中文短指令），支持 `agent-ratchet run "<prompt>"` 与 MCP `dispatch_run(prompt="...")` | `classifier.py`、`cli.py`、`adapters/mcp_server.py` |

### `TokenGuard` 部署前置条件

- **宿主运行时具备挂点时**（`PreToolUse` 钩子 `examples/hooks/pre_spawn_guard.py` 或 MCP 代理 `examples/hooks/mcp_spawn_proxy.py`）：可实现**物理级裸派拦截**（在执行前直接阻断无令牌裸派并返回退出码 `2` / JSON-RPC `-32010`）。
- **宿主运行时无挂点时**：严格作为**账本绑定 + 事后对账库**运行（无法物理阻断裸派，而是在滚动 `true_non_subagent_share` 分母中记录并惩罚裸派）。

---

## 10 秒零密钥快速体验

```bash
# 1. 安装（Python >= 3.10，零第三方运行依赖）
pip install agent-ratchet

# 2. 运行 10 任务零密钥仿真并生成独立 HTML 遥测看板
agent-ratchet demo --out examples/demo_report.html

# 3. 1-Call 零参数极速派工（非 demo 模式下需显式传入 --allow-mock 启用模拟池）
agent-ratchet run --allow-mock "修这个bug" --json
agent-ratchet run --allow-mock "抓取 20 个商品页并提取价格到 CSV" --json

# 4. 运行内置端到端自检
agent-ratchet self-test
```

> **`MockPoolAdapter` 生产安全保护**：`MockPoolAdapter.health()` 恒定返回健康，若误用于生产环境会导致 `OverrideVerifier` 误拒真实故障覆盖。v0.2.1 起在非 demo/生产运行模式下**默认禁用模拟池**，仅在显式传入 `allow_mock=True`、`--allow-mock` 或设置 `DISPATCH_GATEWAY_ALLOW_MOCK=1` 时启用，并同时输出 `RuntimeWarning` 与 `stderr` 启动警告。

---

## 内置池适配器范围声明（参考实现）

`src/dispatch_gateway/pools/` 下的 6 个内置池适配器（`remote_ssh.py`、`api_pool.py`、`worktree.py`、`browser_cdp.py`、`peer_mesh.py`、`subagent.py`，各约 60–150 行）均为**参考实现 / Reference Adapters**，用于示范 `PoolAdapter` 接口契约，**并非开箱即用的生产级全池实现**。

### 生产接入检查清单（Production Integration Checklist）

接入真实生产环境前，请在自定义 `PoolAdapter` 中补齐（详见 [`docs/PLUGIN_GUIDE.md`](docs/PLUGIN_GUIDE.md)）：
- **远程 SSH（`remote_ssh.py`）**：主控端与远程工作机的 stage 路径映射、文件权限控制、主机密钥校验与内存/CPU 保护。
- **外部 API（`api_pool.py`）**：密钥轮换与过期处理、按供应商区分的限流/配额退避与结构化错误分类。
- **同行总线（`peer_mesh.py`）**：轮询退避策略、投递确认（ack）、幂等键与死信恢复。
- **浏览器 CDP（`browser_cdp.py`）**：浏览器会话生命周期管理、登录态 Cookie 探活、标签页清理与超时回收。


## 实时遥测仪表盘

<p align="center">
  <img src="assets/dashboard-preview.png" alt="Agent Ratchet 实时遥测仪表盘" width="100%" />
</p>
