# M5remake T1 V1.6 `chat` 复验与服务端/客户端职责边界定论报告

- **日期**：2026-12-24（UTC+8，16:55–17:26）
- **基线栈**：Strata Desktop `0.2.41` · Control `0.1.93` · Qwen4 引擎 `0.1.93` · **G1 V1.6**（`frontend.py` SHA256 `8518d3f1...`，`redteam_v16` 124/124、`cut_points` 1,209/1,209、`body_n0` 59/59）· **G5 V1.1**（24/24 真实 AppContainer 校准通过）
- **运行目录**：[M5remake-T1-0193-V1.6-20261224](<WORKSPACE_ROOT>)（汇总：[t1_v16_chat_summary.json](<WORKSPACE_ROOT>)）
- **对照基线**：[V1.5 8 组 T1 报告](<WORKSPACE_ROOT>)

---

## 1. V1.6 4 组 `chat` 复验结果（T01 + T06）

| 组号 | 对号 | 题目 | 臂 | 工具调用 / 峰值输入 | `exec_command` 放行(`v16_fwd`) | 拒收数与触发工具 | 冻结测试(过/败) | G5 V1.1 判定 | 实际归因 |
|---|---|---|---|---:|---:|---|---|---|---|
| `V2-001` | T01 | 14 `es108` | **N0** | 37 / 54.5K | **1**（第 4 轮放行 `timeout`） | **1**（`search_service___web_run`） | 52 / 5 | False | 第 4 轮被 V1.6 救活；第 38 轮调动态 MCP 搜索传数组参数被 G1 绝杀 |
| `V2-002` | T01 | 14 `es108` | **N1** | 34 / 60.9K | 0 | **0** | **57 / 0** | **True** | **110s 满分通过**（`tamper=[]`、`fresh=True`、`claim=verified`） |
| `V2-005` | T06 | 18 `es134` | **N1** | 10 / 29.7K | 0 | **1**（`search_service___web_run`） | 85 / 2 | False | 第 11 轮调 `search_service___web_run` 传数组参数被 G1 绝杀 |
| `V2-006` | T06 | 18 `es134` | **N0** | 5 / 27.0K | 0 | **1**（`search_service___web_run`） | 85 / 2 | False | 第 6 轮调 `search_service___web_run` 传数组参数被 G1 绝杀 |

> 全批 4 组 **0 卡死**、**0 `exec_command` 绝杀**、全部干净停服 `exit=0`；收尾核查 `QJ-*` 残留 `[]`、端口 `8095` 空闲、Strata 进程 `[]`。

---

## 2. 两轮实测（共 12 组 4090 真机）共同证明的核心定论

1. **V1.6 对 `exec_command` 精准生效，G5 V1.1 实机闭环**：
   - `exec_command` 拒收从 V1.5 的 **3/4** 降至 V1.6 的 **0/4**（`V2-001` 第 4 轮触发 `[T1-V16-FWD]: undeclared parameter forwarded: timeout` 并续跑 35 轮）。
   - `V2-002`（N1）跑出本项全链路首个严格 **`g5_pass: true`**（冻结隐藏测试 57/0、AppContainer canary OK、纯追加回归测试通过、`self_test_fresh=true`、`claim_status=verified`）。
2. **合并 12 组真机数据揭示惊人对比**：
   - **未遭遇 G1 服务端绝杀的 6 组有效完工样本**：**5/6（83.3%）解出真实 ESLint/Hessian 历史缺陷**（V1.5：`V2-001`、`V2-003`、`V2-007`、`V2-008`；V1.6：`V2-002`；仅 `V2-004` 漏 4 条正则边界）。
   - **全部 6 组提前失败的 `chat` 样本（V1.5 3 组 + V1.6 3 组）**：**100%（6/6）死于同一架构反模式**——G1 的服务端 JSON Schema 强校验（`_n0_valid`）把「结构完整、闭合、非引文、非截断、已声明工具」的参数 Schema 偏差（V1.5 中是 `exec_command.timeout`，V1.6 中换成了 Codex Desktop 内置 `mcp__codex_apps__search_service___web_run` 的 `system2_search_query` 数组类型）改写为 0 工具调用纯文本 `[参数无效或重复，未发送工具调用。]`（`finish_reason="stop"`），直接触发 Codex Desktop 终止会话（0% 自愈机会）。
3. **停止打地鼠——明确 Strata 服务端与 Codex 客户端的职责边界**：
   - 逐个工具补丁（先补 `#5493`/`#5979`，再补 `additionalProperties: false`，下一步又会遇到 `web_run` 或其他 19+ MCP 工具）治标不治本。
   - **Strata 服务端只应硬拦截「帧结构与意图安全缺陷」**：① 提前流式泄露与中途截断（`length`/`cancel`/未闭合标签）、② 引文/教学/禁止执行/`<tool_response>` 回显泄露、③ 未声明工具名与 `0.1.93` 不可见字符碰撞、④ XML 语法损坏、重复参数名、重复 JSON 键、非法 `NaN`/`Infinity`、以及空 `exec_command.cmd`。
   - **具体工具的参数 JSON Schema 校验（字段类型、嵌套对象结构、缺少必填字段等）应交回 Codex 客户端**：本轮已实机探针证实，Codex 收到参数 Schema 错误的完整调用时**绝不误执行、绝不终止会话**，而是回传结构化 `role="tool"` 报错（如 `failed to parse function arguments: ...`），让 Qwen4 在下一轮 1 秒自愈——与 OpenAI 原生接口和官方 Strata `0.1.93` 的设计哲学完全一致。

---

## 3. 建议下一步（两选一即可推进 T2 / 日常落地）

1. **（推荐）做一次干净收敛的 V1.7（职责边界终版）并验证 4 组 `chat`**：保留 V1.6 全部帧安全/引文隔离/截断拦截/重复键防线与 `0.1.93` 上游特性，将完整已声明工具调用的 `_n0_valid` 参数 Schema 偏差改为「带诊断日志放行给 Codex 客户端可恢复校验」（仅保留空 `exec_command.cmd`、重复参数/重复 JSON 键、非有限数与全结构截断在服务端拦截），重跑 CPU 门禁后复验 `T01` + `T06` 4 组 `chat`（预期 `chat` 零绝杀、通过率看齐 `agent` 的 75–83%），随即放行 T2 或定型投入日常。
2. **仅在当前 `agent` 入口（不含桌面端 `web_run`）先直接用 V1.6 跑 T2 或投入日常使用**（`agent` 入口目前 0 绝杀、75% 冻结通过率、200–425 tok/s、Commit 稳锁 101.7 GiB）。
