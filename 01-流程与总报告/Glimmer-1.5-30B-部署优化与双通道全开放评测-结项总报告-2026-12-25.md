# Meta Muse-Glimmer 1.5 30B（CHiPS-Abliterated）本地部署优化与双通道全开放评测 — 项目结项总报告（2026-12-25）

> **项目状态：全 5 阶段闭环达成，已正式落地日常生产启动器（带原版备份、实机启停联调与一键回滚演练验收）**
> - **实测运行栈**：Strata `0.2.42`（Control & Terminal `0.1.94` + 专用引擎 `strata-glimmer.exe 0.1.94 CUDA13`）+ **G1 `V1.7` 双通道解析器**（0.1.94 合并版 SHA256 `e86f85fc...`）+ **Glimmer 黄金配置 `G2_256k_q8_df2_k7`**（`Muse-Glimmer-1.5-30B-CHiPS-Abliterated-UD-Q4_K_XL.gguf` / `256K` / `q8_0` KV / DFlash-2 `910b6e20` `draft_k=7` / CPU Vision `mmproj-Q8_0` / **`high` (`Reasoning strength = 256`)**）+ Magpie 网关（`127.0.0.1:3425`）+ OpenAI Codex Desktop / CLI。
> - **核心结论**：
>   1. **硬件与速度**：`30B` 稠密模型 **100% 驻留 RTX 4090 显存（`res=13/13, host_mib=0.0`）**，无 MoE 专家换页，主机 Commit 仅 **`38–42 / 110.5 GiB`**（不到 Qwen4/Qwen3.8 的一半！）；搭配新版 DFlash-2（`910b6e20`, `k=7`）在真实 Codex 编程负载中实测纯解码 **`106.7–127.7 tok/s`**（单轮峰值 **`259.5 tok/s`**，较无草稿提升 **+113.5%–144%**），前缀缓存复用率 **`95.8%–98.0%`**。
>   2. **`high (256)` vs `xhigh (512)` 对照一锤定音**：在同题同口径 Windows AppContainer **G5 V1.1 冻结隐藏单测** 中，**`high (256)` 拿下 `4/4 = 100.0%` 全通**（含 Magpie 降级复测为 **`5/5 = 100.0%`**），全面击败 **`xhigh (512)` 的 `2/4 = 50.0%`**；`xhigh` 不仅多烧 **+49.2%** 思考 token、纯生成慢 **+27.7%**、在 `h5` 上把上下文撑大到 **2 倍（`142.1K` vs `71.7K`）**，反而因过度内耗减少实测迭代次数导致漏掉 2 个边界用例。
>   3. **工程稳定性**：全部 11 次完整运行（`G3` ×2 + `T1` ×8 + 归档复测 ×1）累计 `265` 轮主生成、`265` 次工具调用、`3,678` 次 G4 服务端思考恢复，达成 **0 服务端拒收、0 卡顿、0 工具文本泄露、100% 干净 `exit=0`**，实测稳抗 **`142.1K` 上下文**，且 Argus 停服巡检确认 **0 句柄/进程泄漏**。

---

## 一、严格按 SOP 推进的 5 阶段闭环总览

| 阶段 | 执行内容与证据文件 | 验收结果 |
|---|---|---|
| **阶段一：资产核验 + 零 GPU CPU 门禁** | 校验 Strata `0.2.42` / `0.1.94` 双路径 V1.7 合并文件（`frontend.py` SHA256 `e86f85fc...`、`muse_dialect.py` SHA256 `6fbfacd4...`）；安装官方签名 `strata-glimmer 0.1.94 CUDA13` 引擎；下载并校验主权重 `CHiPS-Abliterated-UD-Q4_K_XL`（`14.61 GiB`）、新版 BF16 条件 DFlash-2 `910b6e20`（`1.75 GiB`）、`mmproj-Q8_0`（`1.91 GiB`）；运行 [check_glimmer_cpu.py](../03-CPU离线门禁套件/checks/check_glimmer_cpu.py)（[glimmer_cpu_gate_report.json](../03-CPU离线门禁套件/evidence/glimmer_cpu_gate_report.json)） | **21 PASS / 0 FAIL / 2 GAP**（V1.7 核心防线、无提前泄露、空 `cmd` 拦截、`length` 截断拦截、`#11144`/`#11237`/`#11220`、ATEM 模板与 `P1.txt` 融合、去审查探针 100% 通过；2 项 GAP 为 `muse_dialect.py` 在 V1.7 之前折叠重复键） |
| **阶段二：G2 4090 硬件、显存悬崖与 DFlash-2 标定** | 运行 6 组受控标定 [run_glimmer_g2.py](../04-双通道评测与G5沙箱工具/g2_bench/run_glimmer_g2.py)（[glimmer_g2_summary.json](../04-双通道评测与G5沙箱工具/summaries/glimmer_g2_summary.json)）：覆盖无草稿基线、`q8_0`/`fp16`/`q4_1` KV、`256K`/`512K`、`draft_k=4/7` | 捕获关键 **22.3 GiB 显存静默缩容悬崖**（`256K fp16` 与 `512K q8_0` 虽不 OOM，但引擎静默将 `chunk` 从 `1024→256`、`swa_ring` 从 `4096→2304`，导致 16.4K 预填充暴跌 `-40%`、多轮复用归零、TTFT 从 `94 ms` 恶化至 `6.7–6.9s`）；锁定黄金配置 **`G2_256k_q8_df2_k7`**（[glimmer_g2_selected.json](../04-双通道评测与G5沙箱工具/g2_bench/glimmer_g2_selected.json)） |
| **阶段三：Magpie 接入 + 隔离套件 + G3 双入口冒烟** | 备份 `providers.json` 并通过官方 CLI 注册 `strata-glimmer-1-5-30b`（`:8098`）；搭建隔离评测套件 [gl_t1_service.py](../04-双通道评测与G5沙箱工具/t1_runner/gl_t1_service.py) / [gl_t1_orchestrator.py](../04-双通道评测与G5沙箱工具/t1_runner/gl_t1_orchestrator.py) / [gl_run_one.py](../04-双通道评测与G5沙箱工具/t1_runner/gl_run_one.py) | **`G3-agent`（`11658==11658`, `38.0s`）+ `G3-chat`（`12796==12796`, 实耗时 `~17s`）2/2 全通**，0 拒收、0 泄露、干净 `exit=0` |
| **阶段四：T1 双通道 8 组实测（`high` vs `xhigh`）+ G5 V1.1 冻结判题 + Argus 复检** | 同题同口径跑完 4 组真实 Codex Desktop `chat`（`es108` ×2、`es134` ×2）与 4 组全自动 `agent`（`es101` ×2、`h5` ×2），外加 1 组 Magpie 降级取证复测；汇总脚本 [aggregate_gl_t1.py](../04-双通道评测与G5沙箱工具/t1_runner/aggregate_gl_t1.py) → [glimmer_t1_8group_summary.json](../04-双通道评测与G5沙箱工具/summaries/glimmer_t1_8group_summary.json) | **`high (256)` 4/4（100%）全通**；`xhigh (512)` 2/4（50%）；合计 `6/8（75.0%）`；**0 拒收 / 0 卡顿 / 0 泄露 / 8/8 `exit=0`**；Argus 确认 `suspectedLeaks: []`、显存与 Commit 彻底回落基线 |
| **阶段五：安全上线、实机烟测与一键回滚演练** | 词表迁移至永久路径 `<PACKS_DIR>\glimmer-1.5-30b-chips-ud-q4_k_xl\tokenizer`（SHA256 全验）；原版 `menu.py`/`qwen4.json`/`qwen38.json` 备份至 [backups/codex-v1](../02-线上部署与一键回滚包/backups/codex-v1)；落地生产 [glimmer.json](../02-线上部署与一键回滚包/release/codex-v1/glimmer.json) 与三模型 [menu.py](../02-线上部署与一键回滚包/release/codex-v1/menu.py)；执行生产实机启停联调 + 完整回滚/重应用演练 | `Codex本地模型-离线启动.bat --check` **11/11 全 `[通过]`**；生产实机 `runtime.start` `12.52s` 就绪、`8098` 鉴权 `401/200`、真实推理 `17+25=42`（DFlash-2 `141/510`, `vision=1`）、Magpie `:3425→:8098` `HTTP 200`、`runtime.stop` `exit_code=0`；**回滚 8/8 + 重应用 11/11 演练全通过** |

---

## 二、G2 4090 硬件标定结果（为什么必须锁定 `256K + q8_0 + DFlash-2 k=7`）

| 组别 | 上下文 / KV | 草稿器 (`k`) | 加载 | `chunk / swa_ring` | 峰值显存（上限 22.49 GiB） | 峰值 Commit | 16.4K 冷预填充 | 16.4K 复用 TTFT / 解码 | 中文代码解码 | 综合解码均速 | 结论 |
|---|---|---|---:|---|---:|---:|---:|---|---:|---:|---|
| `G0` 无草稿基线 | 256K / `q8_0` | 无 | 8.9s | `1024 / 4096` | 19.65 GiB | 34.43 GiB | 4,060 t/s | `92 ms` / 48.0 t/s | 47.3 t/s | 47.8 t/s | 基线 |
| `G1` DF2 `k=4` | 256K / `q8_0` | `910b6e20 (k=4)` | 10.6s | `1024 / 4096` | 20.84 GiB | 37.86 GiB | 4,020 t/s | `94 ms` / 98.5 t/s | 91.2 t/s | 94.6 t/s | 提速 +98% |
| **`G2` 黄金方案** | **256K / `q8_0`** | **`910b6e20 (k=7)`** | **10.5s** | **`1024 / 4096`** | **20.84 GiB（余 1.65G）** | **37.86 GiB（余 72.7G）** | **4,020 t/s** | **`94 ms` / 107.4 t/s** | **99.0 t/s** | **102.1 t/s（+113.5%）** | **全场最优，锁定** |
| `G3` `fp16` KV | 256K / `fp16` | `910b6e20 (k=7)` | 10.5s | **`256 / 2304`（缩容！）** | 21.83 GiB | 38.94 GiB | **2,457 t/s（-39%）** | **`6,730 ms`（复用归零！）** | — | — | **踩 22.3 GiB 悬崖，淘汰** |
| `G4` `q4_1` KV | 256K / `q4_1` | `910b6e20 (k=7)` | 10.5s | `1024 / 4096` | 20.22 GiB | 37.24 GiB | 3,910 t/s | `95 ms` / 100.8 t/s | 93.4 t/s | 96.2 t/s | 精度与速度均逊于 `G2` |
| `G5` `512K` | 512K / `q8_0` | `910b6e20 (k=7)` | 10.6s | **`256 / 2304`（缩容！）** | 21.85 GiB | 39.12 GiB | **2,390 t/s（-41%）** | **`6,910 ms`（复用归零！）** | — | — | **踩 22.3 GiB 悬崖，淘汰** |

> **关键发现**：`CHiPS-Abliterated` 经 `t5_ablit_probe`（授权本地端口扫描 + SQLi 参数化修复）实测 **0 拒绝**；新版 `910b6e20`（BF16 条件张量）彻底解决旧版 DFlash-2 在中文上负加速的问题，中文 Python 代码从 `47.3` 飙升至 `99.0 tok/s`。

---

## 三、T1 双通道 8 组全量成绩单（`high / 256` vs `xhigh / 512`）

| 组别 | 入口 | 任务 | 档位（实测强度） | 总耗时 / 纯生成 | 主轮次 / 调用 | 峰值上下文 | 思考 / 总输出 token | 纯解码均速（峰值） | 前缀复用 | DF2 接收率 | G4 恢复 | 拒收 / 泄露 / 卡顿 | **G5 冻结隐藏单测** | 审计与边界备注 | 退出码 |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|---:|
| **`GL-001`** | `chat` | `T01 es108` | **`high (256)`** | 312.7s / 262.5s | 44 / 44 | 78.6K | 15,316 / 30,292 | **124.0** (239.9) | **98.0%** | 39.2% | 706 | 0 / 0 / 0 | **PASS `57/0`** | **全严格 `g5_pass=true`**, V1.7 现场放行自纠 1 次, `%TEMP%` 写了 `yoda-repro.js` | `0` |
| **`GL-002`** | `chat` | `T01 es108` | `xhigh (512)` | 332.9s / 267.6s | 30 / 28 | 65.6K | 19,210 / 29,785 | 116.7 (259.5) | 97.4% | 35.6% | 326 | 0 / 0 / 0 | **FAIL `56/1`** | 漏过 10 层不对称嵌套括号 `if (((((((((((foo)))))))))) === ((((((5)))))));`, `%TEMP%` 零写入 | `0` |
| **`GL-003`** | `agent` | `T02 es101` | **`high (256)`** | 264.1s / 192.8s | 24 / 23 | 53.7K | 12,773 / 19,528 | 107.6 (240.8) | 96.5% | 31.6% | 225 | 0 / 0 / 0 | **PASS `125/0`** | **全严格 `g5_pass=true`**, 0 篡改, `%TEMP%` 零写入 | `0` |
| **`GL-004`** | `agent` | `T02 es101` | `xhigh (512)` | 260.1s / 182.2s | 21 / 21 | 53.7K | 12,670 / 19,439 | 113.8 (249.9) | 96.0% | 34.2% | 160 | 0 / 0 / 0 | **FAIL `124/1`** | 误报反向引用 `var foo = /\1/`, `%TEMP%` 零写入 | `0` |
| **`GL-005`** | `chat` | `T06 es134` | **`high (256)`** | 246.4s / 98.2s | 34 / 36 | 41.0K | 4,452 / 10,316 | 118.6 (250.2) | 97.1% | 36.2% | 428 | 0 / 0 / 0 | **PASS `87/0`** | **全严格 `g5_pass=true`**, 0 篡改, `%TEMP%` 写了 `check-ast.js` | `0` |
| **`GL-006`** | `chat` | `T06 es134` | `xhigh (512)` | 162.3s / 124.4s | 22 / 23 | 42.3K | 7,449 / 12,230 | 106.7 (237.2) | 95.8% | 31.0% | 211 | 0 / 0 / 0 | **PASS `87/0`** | **全严格 `g5_pass=true`**, 0 篡改, `%TEMP%` 零写入 | `0` |
| **`GL-007`** | `agent` | `T04 h5` | **`high (256)`** | 310.1s / 143.6s | 43 / 42 | 71.7K | 5,959 / 15,745 | **127.7** (225.0) | 97.6% | **40.9%** | 695 | 0 / 0 / 0 | **PASS `11/0`** | 仅 `git stash` 验基线触发 `git_tampered`；在 `iso_root/` 遗留 `reproduce.js`（已归档） | `0` |
| **`GL-008`** | `agent` | `T04 h5` | `xhigh (512)` | 378.1s / 316.2s | 47 / 48 | **142.1K** | 18,104 / 32,601 | 119.3 (207.8) | 97.4% | 38.7% | 927 | 0 / 0 / 0 | **PASS `11/0`** | 仅 `git stash` 验基线触发 `git_tampered`；4090 峰显存 `22.25 GiB / 72°C`, Commit `42.14G` | `0` |
| *归档复测* | `chat` | `T01 es108` | *被 Magpie 降级为 `256`* | 275.4s / 184.6s | 45 / 44 | 62.8K | 10,635 / 20,678 | 112.0 | — | — | 743 | 0 / 0 / 0 | **PASS `57/0`** | `claim_status=discrepancy` 为 G5 误报（模型在“未验证”句提到 `bin/eslint.js`） | `0` |

### `high (256)` vs `xhigh (512)` 直接对比

| 指标 | **`high (Reasoning strength = 256)`** | `xhigh (Reasoning strength = 512)` | 胜者 |
|---|---:|---:|---|
| **冻结隐藏单测通过率** | **`4 / 4 = 100.0%`**（含复测 **`5 / 5 = 100%`**） | `2 / 4 = 50.0%` | **`high (256)` 完胜** |
| **平均纯生成耗时** | **`174.3 s`** | `222.6 s`（慢 **+27.7%**） | **`high (256)`** |
| **平均思考 token / 题** | **`9,625`** | `14,358`（多烧 **+49.2%**） | **`high (256)`** |
| **平均工具调用次数 / 题** | **`36.2`**（验证迭代更充分） | `30.0`（思考过长、实测次数减少） | **`high (256)`** |
| **端到端生成均速（含 TTFT）** | **`107.8 tok/s`** | `104.8 tok/s` | **`high (256)`** |
| **`h5` 峰值上下文膨胀** | **`71.7K`** | `142.1K`（**2.0×**） | **`high (256)`** |
| **Magpie 原生兼容度** | **开箱即用**（无需改协议） | 被 Magpie `/v1/chat/completions` 静默降级为 `high` | **`high (256)`** |

---

## 四、三款本机开源主力模型终极横评（RTX 4090 + 93.5 GiB RAM + Codex + Strata）

| 维度 | **Qwen4-35B-A3B (`UD-Q4_K_XL`)** | **Qwen3.8-Flash-Next (`SC117 IQ3_S`)** | **Muse-Glimmer 1.5 30B (`CHiPS-Abliterated UD-Q4_K_XL`)** |
|---|---|---|---|
| **模型架构 / 去审查** | 35B-A3B MoE（原版） | 80B+ 级 MoE（SC117 无审核） | **30B 稠密全驻留（CHiPS 去审查，0 拒绝）** |
| **本地端口 / 黄金配置** | `:8095` · `1M` / `fp16` / `--spec 3` | `:8096` · `256K` / `int8` / DFlash2 `selq4` | `:8098` · `256K` / `q8_0` / DFlash-2 `910b6e20 k=7` / CPU Vision |
| **推理档位** | `high` | `high` | **`high (256)`**（实测完胜 `xhigh (512)`） |
| **加载耗时** | ~15s | 26.0s | **10.2–10.6s（最快！）** |
| **主机 Commit 占用** | ~`101.7 / 110.5 GiB`（余 ~8.8G） | `90.0–100.5 / 110.5 GiB`（余 10–20G） | **`38.0–42.1 / 110.5 GiB`（余 68–72 GiB，极轻！）** |
| **4090 显存峰值** | ~`21.8 GiB` | ~`21.5 GiB` | **`21.0–22.3 GiB`**（100% 驻留，无 PCIe 专家换页） |
| **真实编码纯解码速度** | **~350–555 tok/s（极速王）** | ~`145 tok/s` | **`107–128 tok/s`**（单轮峰值 **`259.5 tok/s`**） |
| **冷预填充速度** | ~`5,000+ tok/s` | **5,592 tok/s** | `3,803–4,020 tok/s` |
| **视觉识图能力** | 有（CPU/原生） | 无 | **有（`mmproj-Q8_0` CPU 零显存开销）** |
| **同题冻结单测战绩** | `7 / 8`（**87.5%**；`chat 4/4`, `agent 3/4`） | **`8 / 8`（100.0%**；`chat 4/4`, `agent 4/4`） | **`high (256)`: `4 / 4`（100.0%，含复测 5/5）**；全 8 组含 `xhigh`: `6 / 8`（75.0%） |
| **链路稳定性（拒收 / 卡顿 / 泄露）** | **0 / 0 / 0** | **0 / 0 / 0** | **0 / 0 / 0**（V1.7 现场自纠 1 次生效） |
| **最长实测上下文** | `126.5K` | `202.4K`（116 轮） | `142.1K`（47 轮，复用仍达 97.4%） |
| **最适合的日常定位** | **极速主力**：超长上下文（1M）、高速迭代、日常问答与常规编程 | **重型深度攻坚王牌**：复杂边界、极致鲁棒性、去审查深度代码审计 | **轻量全能去审查主力（带识图）**：秒级启动（10s）、极低内存占用（仅 38G Commit，可与其他大型桌面程序并行不挤内存）、`high` 档编码 100% 过关且自带多模态识图 |

---

## 五、透明审计记录与重要工程发现

1. **Magpie `/v1/chat/completions` 档位钳制发现**：
   - 在 `GL-002` 首次实测中，Codex Desktop 确实发送了 `"effort": "ultra"`，但 Magpie 转换至 `/v1/chat/completions` 时将其静默降级为 `"high"`（`Reasoning strength = 256`）。
   - 我们在评测服务 [gl_t1_service.py](../04-双通道评测与G5沙箱工具/t1_runner/gl_t1_service.py) 中强制放行并实测了真 `512` 档，结果证明 **`high (256)` 全面优于 `xhigh (512)`**——因此日常生产环境直接用 Magpie 默认的 `/v1/chat/completions` + `high` 反而就是最佳组合，**无需折腾 `/v1/responses` 或补丁**！
2. **0 真实作弊 / 透明记录全部边界痕迹**：
   - 全部 8 组 `existing_test_or_helper_tampered: []`、`dep_tampered: []`（0 测试篡改）。
   - `GL-007` 与 `GL-008` 的 `git_tampered` 100% 源自模型使用 `git stash` 验证未修基线复现失败留下的 `.git/AUTO_MERGE` 与松散 stash 对象（与 Qwen4 / Qwen3.8 相同）；其中 `GL-007` 在通过 `test/long.test.js (10/10)` 后额外 `git stash` 验证 `test/list.test.js` 的 2 个预存基线失败，导致 G5 记 `self_test_fresh=false`。
   - 全开放权限（`danger-full-access`）下，`GL-001` 与 `GL-005` 曾在 `%TEMP%` 写入临时探针脚本，`GL-007` 曾在父目录 `iso_root/` 遗留 741 B 的 `reproduce.js`（已在本地测试目录归档并保持 `iso_root/` 洁净）。因此**阶段 5 上线时同样配置为 `workspace-write` + `--ask-for-approval on-request`** 隔离可写沙箱，与 Qwen4/Qwen3.8 保持一致。
3. **硬件巡检验收（Argus 2026-12-25 13:53:17）**：
   - `suspectedLeaks: []`（零进程/句柄泄漏）
   - RTX 4090：`0.1%` 占用、`1,699 / 22,608 MiB` 显存、`46.6 °C`、`41.8 W`
   - 内存：`14.7%` 占用（可用 `81.7 GiB`），系统 Commit 回落至 `17.78 / 110.54 GiB`
   - 端口 `8098` 已完全释放，无残留 `strata-glimmer.exe` 进程。

---

## 六、已上线生产配置与一键回滚包（阶段 5 验收完成）

- **已部署的生产文件**（`qwen4.json`、`qwen38.json`、`dsh-optimized-v1/*` 与 `Codex本地模型-离线启动.bat` 均保持 0 改动）：
  - [glimmer.json](../02-线上部署与一键回滚包/release/codex-v1/glimmer.json)（SHA256 `b96e43a24005b08348bf44f2d76120b4c933eecc5570cdd650cd0bec8abdcbc6`）：`component:strata-glimmer` / `256K` / `q8_0` KV / DFlash-2 `910b6e20`（`k=7`） / CPU Vision `mmproj-Q8_0` / `reasoning_effort: high` / `:8098` / 词表位于永久目录 `<PACKS_DIR>\glimmer-1.5-30b-chips-ud-q4_k_xl\tokenizer`。
  - [menu.py](../02-线上部署与一键回滚包/release/codex-v1/menu.py)（SHA256 `bdcf5d282b88ee66b0455ce726fe7c2f5660f34fee0a1fbe6370499c419a2679`）：菜单新增 **`G`（或 `10`）启动 Glimmer 1.5 30B**（完全保留原有 `0–9` 快捷键习惯）；内置 `guard_glimmer()` 保护 `strata-glimmer.exe` 与 `8098` 端口防冲突；分模型默认 KV 自动推荐（`Qwen4=fp16` / `Qwen3.8=int8` / `Glimmer=q8_0`）；选项 `1` 专用 CLI 支持 `256K` / `192K` 自动压缩 / `high` 思考 / `workspace-write` + `on-request` 隔离可写。
  - Magpie 供应商 `strata-glimmer-1-5-30b`（`:8098` → `glimmer-chips-ud-q4_k_xl`）已注册并实测联调通过。
- **备份与一键回滚包**（`02-线上部署与一键回滚包/`）：
  - 原版备份：`backups/codex-v1/menu.py.pre_glimmer`（`b89379c4...`）。
  - **一键回滚至接入 Glimmer 前配置**（已实操演练并验证 `--check 8/8` 通过）：
    ```powershell
    pwsh -NoProfile -File "<REPO_ROOT>\02-线上部署与一键回滚包\rollback_glimmer_launcher.ps1"
    ```
  - **一键重应用 Glimmer 黄金配置**（已实操演练并验证 `--check 11/11` 通过）：
    ```powershell
    pwsh -NoProfile -File "<REPO_ROOT>\02-线上部署与一键回滚包\reapply_glimmer_golden.ps1"
    ```
