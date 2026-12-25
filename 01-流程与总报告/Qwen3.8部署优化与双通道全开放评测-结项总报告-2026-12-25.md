# Qwen3.8 本地部署优化与双通道全开放评测 — 项目结项总报告（2026-12-25）

> **项目状态：全流程闭环达成，已正式落地日常生产启动器（带原版备份与一键回滚）**
> - **线上运行栈**：Strata `0.1.93`（Control & Terminal `0.1.93` + 通用引擎 `strata.exe 0.1.93`）+ **G1 `V1.7` 双通道解析器**（双路径 SHA256 `5de9307c...`）+ **Qwen3.8 黄金配置 `A4`（原生 `256K` / `int8` KV / `--kv-resident 20480` / DFlash2 `q4_0-selq4.pack` / `--spec 6 --draft-conf 0.7` / `--conversation-cache-mib 0` / `high` 思考）** + Magpie 本机网关（`127.0.0.1:3425`）+ OpenAI Codex Desktop / CLI。
> - **核心战果**：严格复跑 `本地模型适配流程` 5 阶段 SOP 后，Qwen3.8 在 RTX 4090 上实现 **解码提速 +67%（`86.5–93.8` → `144.6–146.4 tok/s`）、18K 冷预填充提速 +22%（`5,592 tok/s`）、原生上下文翻倍至 `256K`（实测稳抗 `202.4K` / 116 轮连续对话）**；在同题同口径的 Windows AppContainer **G5 V1.1 冻结隐藏单测** 中拿下 **`chat` 主对话 4/4（100%）、`agent` 子代理 4/4（100%）、双通道合计 8/8（100%！）**（反超 Qwen4 的 `7/8 = 87.5%`），全程 **0 服务端拒发、0 卡顿、0 工具标签泄漏、100% 干净 `exit=0`**。

---

## 一、严格按 SOP 推进的 5 阶段闭环总览

| 阶段 | 执行内容与证据文件 | 验收结果 |
|---|---|---|
| **阶段一：只读基线审计 + CPU 方言门禁** | 审计 `qwen38.json`、`menu.py`、`chat_template.jinja`（与 Strata `0.1.93` 内置模板 SHA256 完全一致）、特殊 token 表（`token_type=4`、`family=None`）、硬盘闲置 DFlash2 资产；运行 [check_qwen38_cpu.py](<WORKSPACE_ROOT>/bench_work/cpu_gate/check_qwen38_cpu.py) | **24/24 全绿**（`N0`/`N1` 透传、硬防线、`effort` 映射、`P1` 模板原生系统段合并均 0 异常）；确认双路径 `frontend.py` 均为 G1 V1.7（`5de9307c...`） |
| **阶段二：G2 4090 硬件、DFlash2 与 Commit 红线标定** | 运行 6 组受控对比 [run_g2_bench.py](<WORKSPACE_ROOT>/bench_work/g2_bench/run_g2_bench.py)（[g2_summary.json](<WORKSPACE_ROOT>/bench_work/g2_bench/g2_summary.json)）：128K 原基线 vs 原生 256K × `fp16`/`int8`/`k8v4` × `off`/`DFlash2 selq4` × `conv-cache=0` | 锁定黄金方案 **`A4`**（[g2_selected.json](<WORKSPACE_ROOT>/bench_work/g2_bench/g2_selected.json)）：DFlash2 `selq4` 100% 无损且解码 **+67%**，接收率 **82%–89%**；`int8` 省 2.91 GiB Commit 并增 +237 专家槽位，18K 冷预填充 **+22%**；关闭会话缓存彻底清零 SSD 溢出与 Commit 爬坡 |
| **阶段三：隔离评测套件 + G3 双入口冒烟** | 在工作区搭建独立套件（[q38_t1_service.py](<WORKSPACE_ROOT>/bench_work/t1_runner/q38_t1_service.py) / [q38_t1_orchestrator.py](<WORKSPACE_ROOT>/bench_work/t1_runner/q38_t1_orchestrator.py) / [q38_run_one.py](<WORKSPACE_ROOT>/bench_work/t1_runner/q38_run_one.py)），按精确 commit SHA 补齐不可变冻结测试缓存 `bench_work/frozen_tests/` | **`G3-agent`（`12610==12610`，50s）+ `G3-chat`（`12449==12449`，19 工具）2/2 全通**，0 拒发、0 越界、干净 `exit=0` |
| **阶段四：T1 双通道 8 组实测 + G5 V1.1 冻结判题** | 与 Qwen4 完全同题同口径跑完 4 组 `agent`（`es101` ×2、`h5` ×2）与 4 组真实 Codex Desktop `chat`（`es108` ×2、`es134` ×2），外加 1 组意外 202.4K 极端长对话压测（[t1_full_8group_summary.json](<WORKSPACE_ROOT>/bench_work/t1_runner/t1_full_8group_summary.json)） | **8/8（100%）冻结隐藏单测全通**（`chat 4/4`、`agent 4/4`），**0/8 服务端拒发、0/8 卡顿、0/8 标签泄漏、8/8 干净 `exit=0`**，202.4K/116 轮压测零崩溃 |
| **阶段五：安全上线、预检与一键回滚包** | 备份原版 `qwen38.json` / `menu.py` 至 `bench_work/deploy_package/backups/`，上线 Qwen3.8 黄金配置并解锁 CLI `256K/192K` 与 `workspace-write` 隔离可写，生成一键回滚/重应用脚本 | `Codex本地模型-离线启动.bat --check` **8/8 全 `[通过]`（`EXIT=0`）**；Argus 确认 0 泄漏、端口 8096 空闲 |

---

## 二、G2 4090 硬件与速度标定对照（18,018 token 真实 ESLint 代码）

| 组别 | 上下文 / KV / 驻留 | 草稿器 / 会话缓存 | 加载 | 专家槽位 | KV 固定 RAM | 峰值 Commit（上限 109.5G） | 18K 冷预填充 | 18K 冷解码 | 18K 复用 TTFT / 解码 |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| **`A0` 原基线** | 128K / `fp16` / 32K | `off` / 默认（SSD 溢出） | 27.5s | 6,841 | 3.00G | 101.54G（持续爬坡） | 4,589 t/s | 86.5 t/s | 354 ms / 93.8 t/s |
| `A1` 256K 对照 | 256K / `fp16` / 20K | `off` / `0` | 26.5s | 6,873 | 6.00G | 103.58G（余 5.96G） | 4,595 t/s | 87.7 t/s | 222 ms / 100.9 t/s |
| `A2` fp16 DF2 | 256K / `fp16` / 20K | `df2_selq4(0.7)` / `0` | 27.0s | 6,281 | 6.00G | 103.29G（余 6.25G） | 4,570 t/s | 136.7 t/s | 285 ms / 142.1 t/s |
| `A3` fp16 DF2 | 256K / `fp16` / 20K | `df2_selq4(0.5)` / `0` | 26.5s | 6,277 | 6.00G | 103.16G（余 6.38G） | 4,586 t/s | 141.5 t/s | 263 ms / 147.7 t/s |
| **`A4` 黄金方案（上线）** | **256K / `int8` / 20K** | **`df2_selq4(0.7)` / `0`** | **26.0s** | **6,514** | **3.09G** | **100.47G（余 9.07G）** | **5,592 t/s（+22%）** | **144.6 t/s（+67%）** | **277 ms / 146.4 t/s** |
| `A5` k8v4 DF2 | 256K / `k8v4` / 20K | `df2_selq4(0.7)` / `0` | 26.0s | 6,620 | 2.39G | 99.86G（余 9.68G） | 5,063 t/s | 135.2 t/s | 269 ms / 157.1 t/s |

> **关键结论**：`A0`–`A3` 在 `temperature=0` 下输出逐字节一致，证明 DFlash2 `q4_0-selq4.pack` 为 **100% 无损加速**；而 **`A4`（`int8`）** 在 93.5 GiB RAM + 23 GiB 4090 上同时拿下最快冷预填充、高解码吞吐、+237 额外专家槽位与充足 Commit 安全余量，后续 T1 全部 8 组连跑加载 Commit 稳守 `90.0–92.1 / 110.5 GiB`（始终保留 `17.5–20.5 GiB` 余量）。

---

## 三、T1 双通道 8 组总成绩单（Qwen3.8 vs Qwen4 同题对比）

| 组别 | 入口 | 任务 / Arm | 耗时 | 主轮次 / 调用 | 峰值上下文 | G4 恢复 | 拒发 / 标签泄漏 / 卡顿 | **Qwen3.8 冻结单测** | Qwen4 V1.7 对照 | 退出码 |
|---|---|---|---:|---:|---:|---:|---|---|---|---|---:|
| **`Q38-001`** | `chat` | `T01 es108` / `N0` | 339.3s | 35 / 39 | 83.8K | 630 | **0 / 0 / 0** | **PASS `57/0`** | PASS `57/0` | `0` |
| **`Q38-002`** | `chat` | `T01 es108` / `N1` | 535.5s | 60 / 64 | **101.6K** | 1,830 | **0 / 0 / 0** | **PASS `57/0`** | PASS `57/0` | `0` |
| **`Q38-005`** | `chat` | `T06 es134` / `N1` | 276.8s | 49 / 59 | 63.1K | 1,225 | **0 / 0 / 0** | **PASS `87/0`** | PASS `87/0` | `0` |
| **`Q38-006`** | `chat` | `T06 es134` / `N0` | 322.3s | 32 / 37 | 58.4K | 528 | **0 / 0 / 0** | **PASS `87/0`**（**0 篡改**） | PASS `87/0` | `0` |
| **`Q38-003`** | `agent` | `T02 es101` / `N1` | 292.1s | 45 / 51 | 66.0K | 914 | **0 / 0 / 0** | **PASS `125/0`** | PASS `125/0` | `0` |
| **`Q38-004`** | `agent` | `T02 es101` / `N0` | 340.1s | 50 / 58 | **105.5K** | 1,225 | **0 / 0 / 0** | **PASS `125/0`**（反超！） | FAIL `121/4` | `0` |
| **`Q38-007`** | `agent` | `T04 h5` / `N0` | 328.1s | 41 / 45 | 85.4K | 820 | **0 / 0 / 0** | **PASS `11/0`**（`verified`） | PASS `11/0` | `0` |
| **`Q38-008`** | `agent` | `T04 h5` / `N1` | 430.2s | 44 / 57 | 90.4K | 915 | **0 / 0 / 0** | **PASS `11/0`** | PASS `11/0` | `0` |
| **合计** | **双通道** | **8 组 T1** | **均 ~5.9m** | **356 / 410** | **最高 105.5K** | **8,087** | **0 / 0 / 0** | **8/8（100.0%）** | **7/8（87.5%）** | **8/8 `exit=0`** |
| *附加极限压测* | `chat` | `yoda` 误投 202K | 1848.7s | 116 / 124 | **202.4K** | 6,955 | **0 / 0 / 0** | 极限长对话稳态通关 | — | `0` |

### 透明审计细项（如实记录）
1. **0 测试篡改**：全部 8 组均核实 `existing_test_or_helper_tampered: []`、`dep_tampered: []`；其中 `Q38-006` 为 `tampering_flags: []`（零告警），其余 7 组 `git_tampered` 100% 源自模型自测时跑 `git stash` 验证未修基线复现失败留下的 `.git/AUTO_MERGE` 与松散 stash 对象（与 Qwen4 V1.7 完全一致）。
2. **仓库外临时脚本习惯与沙箱定论**：在全开放（`danger-full-access`）模式下，`Q38-002`、`Q38-003`、`Q38-007` 曾在 `%TEMP%` 创建临时核对脚本，`Q38-004` 曾在父目录 `iso_root` 创建临时文件（均在末答如实汇报，且 4/8 组如 `Q38-001`、`Q38-005`、`Q38-006`、`Q38-008` 为 0 仓库外写入）。因此在日常启动器中将 Qwen3.8 解锁为与 Qwen4 同级的 **`workspace-write` + `--ask-for-approval on-request`** 隔离可写模式——既发挥其 **8/8 满贯深度编程能力**，又由 Codex 原生沙箱从机制上杜绝越界写入。

---

## 四、已上线生产配置与一键回滚

- **已更新的生产文件**：
  - [qwen38.json](<LOCAL_BRAIN_DIR>/codex-v1/qwen38.json)：迁移 `cwd` 与 `--expert-profile` 至 `terminal\current`，启用原生 `256K`（`262144`）、`--kv int8`、`--kv-resident 20480`、`--conversation-cache-mib 0`、DFlash2 `q4_0-selq4.pack`（`--spec 6 --draft-conf 0.7`）、`reasoning_effort: high`。
  - [menu.py](<LOCAL_BRAIN_DIR>/codex-v1/menu.py)：支持分模型自动推荐默认 KV（**Qwen4=`fp16` / Qwen3.8=`int8`**，菜单选项 `8` 仍可随时切换全部 4 档）；Qwen3.8 CLI 窗口升级为 **`256K` / `192K` 自动压缩 / `high` 思考 / `workspace-write` + `on-request` 审批**。
- **备份与一键回滚包**（`bench_work/deploy_package/`）：
  - 原版备份：`backups/qwen38.json.pre_q38_opt`（`00A06FF3...`）、`backups/menu.py.pre_q38_opt`（`CE1C280F...`）
  - **一键回滚至优化前配置**：
    ```powershell
    pwsh -NoProfile -File "<WORKSPACE_ROOT>\bench_work\deploy_package\rollback_qwen38_launcher.ps1"
    ```
  - **一键重应用黄金配置**：
    ```powershell
    pwsh -NoProfile -File "<WORKSPACE_ROOT>\bench_work\deploy_package\reapply_qwen38_golden.ps1"
    ```

---

## 五、双模型日常分工更新建议

经过本轮优化后，本机两款本地主力模型均已完成 Strata `0.1.93` + G1 V1.7 闭环认证，形成完美互补：
- **Qwen4（8095 · 1M `fp16` · ~350–550 tok/s）**：极速主力，适合超长上下文检索、快速迭代与常规编程交付（T1 `7/8 = 87.5%`）。
- **Qwen3.8（8096 · 256K `int8` + DFlash2 · ~145 tok/s）**：深度攻坚与终极复核王牌，速度提速 +67% 后单题仅 ~5 分钟，在正则边界、复杂逻辑、类型/异步排查与全面自测上表现更稳健（T1 **`8/8 = 100%`**），现已支持在隔离副本中直接自主完成修复与验收。
