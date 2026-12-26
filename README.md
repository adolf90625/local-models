# 本地模型适配流程（Strata + Codex 双通道闭环资产库）

[![License: MITNC-1.1](https://img.shields.io/badge/License-MITNC--1.1-red.svg)](https://github.com/the-shop/mitnc/blob/v1.1/LICENSE)

本仓库沉淀了 **RTX 4090 + Strata + Magpie + OpenAI Codex（Desktop `chat` 主对话 + `spawn_agent` 子代理）** 本地开源模型适配与验收的完整闭环资产，现已完成 **3 款本地主力模型** 的双通道实测验收与日常生产落地：

- **Qwen4-35B-A3B (`UD-Q4_K_XL`)**（`:8095` · `1M` / `fp16` / `--spec 3` / CPU Vision `max_tokens=1024`）：极速长窗全能主力（`250–370 tok/s`，`450K` 零标签仍 `100.0`，`750K–900K` 策略检索 `100.0`），双通道冻结单测 **`7/8 = 87.5%`**，V1 `94.33` / V2 `59.84` / **V3 Apex `59.52`（D3 公共区 `96.25` 冠军；`max_tokens=1024` 消融高密视觉 6/6 = `100.0`！）**
- **Qwen3.8-Flash-Next (`SC117 IQ3_S`)**（`:8096` · `256K` / `int8` / DFlash2 `selq4` / CPU Vision `max_tokens=1024`）：纯文本深度攻坚战神（`~138–194 tok/s`），双通道冻结单测 **`8/8 = 100.0%`**，V1 `97.33` / V2 `82.33` / **V3 Apex `84.04`（纯文本五维 `87.34` 本地第一，D2/D5 满分 `100.0`；`max_tokens=1024` 消融高密视觉 6/6 = `100.0`，推演综合 `89.46`！）**
- **Meta Muse-Glimmer 1.5 30B (`CHiPS-Abliterated UD-Q4_K_XL`)**（`:8098` · `256K` / `q8_0` / DFlash-2 `910b6e20 k=7` / CPU Vision）：低内存多任务全能王（`19s` 冷启、峰值提交内存仅 **`37.8–42.0 GB`**，比前两者省近 `56–58 GB`），`high (256)` 冻结单测 **`4/4 = 100.0%`**，V1 `92.93` / V2 `84.45` / **V3 Apex `86.29`（生产默认配置蝉联本地六维总冠军：D2 `100 @ 281s` 超越云端耗时 · D4 `90.0` · D5 `100.0` · D6 `100.0` 零红牌）**

> **2026-12-26 运行栈**：Strata Desktop `0.2.42` / Control & Terminal & 三引擎 `0.1.94` + G1 `V1.7`（合并版 SHA256 `e86f85fc...`）+ **`qwen4.json` / `qwen38.json` 默认启用 `vision.max_tokens = 1024`**（`11/11` 离线预检通过）。详见 [05-Strata-0.2.42升级](./05-Strata-0.2.42升级/README.md)。

## 三模型终极定位与日常选型指南（V3 Apex + `1024` 满血视觉）

经过 **V1（常规）→ V2（地狱）→ V3 Apex（极限）** 三代同卷压测及 **`vision.max_tokens = 300 → 1024`** 视觉消融升级后，RTX 4090（24G）+ 96G 内存平台上三款本地模型分工明确、各具不可替代的绝对主场：

| 维度 | 🥇 **Glimmer 1.5 30B** *(日常全能工作马)* | 🥈 **Qwen3.8-Flash-Next** *(纯文本/硬核/高密识图战神)* | 🥉 **Qwen4-35B-A3B** *(极速百万长窗特种兵)* |
| :--- | :--- | :--- | :--- |
| **内存峰值 / 冷启** | **`37.8 GB`** / `19s`（比另两者省近 `57 GB`！） | `94.0 GB` / `29s` | `95.5 GB` / `31s` |
| **生成速度** | `100–200 tok/s` | `135–195 tok/s` | **`180–370 tok/s`（断层最快）** |
| **V3 极限六维** *(升级1024推演)* | **`86.29`** *(生产默认第 1)* | `84.04` → **`89.46`** *(满血视觉反超第 1)* | `59.52` → **`64.66`** |
| **核心王座** | **D2 24 文件工程 (`100 @ 281s`，快过云端) · D5 安全 (`100`) · D6 中文极难约束与 6 对抗陷阱 (`100`, 0 红牌)** | **纯文本综合 (`87.34` 本地第 1) · D2 (`100`) · D5 (`100`) · 230K 满窗 (`100`) · `1024` 高密视觉 (`100 @ 7.5s`)** | **D3 零标签超长文 (`64K–450K 100` / `882K` 策略检索 `100`) · `1024` 极速高密视觉 (`100 @ 7.1s`)** |
| **明确禁区 / 软肋** | 长文动态图更新衰减（D3 `72.8`）；视觉编码较慢（单图 `15s` / 3 图 `43s`）；极限编译器/SMT（D1 `54.9`） | 占用 `94 GB` 内存；超大仓多步 Codex 耗时较长（D2 `660s`）；极限编译器/SMT（D1 `56.1`） | **避免用于 Codex 多文件大仓重构**（V2 `27.5` / V3 `0.0` 存在早停短板）；复杂算法内核弱（D1 `25.7`）；`750K+` 多跳状态链开始衰减 |

### 启动器快速选型口诀（`Codex本地模型-离线启动.bat`）

- **日常默认 / 多任务常驻（同时开 IDE、浏览器、数据库）/ 多文件代码工程 / 周期性数据统计与自动化同步脚本** 👉 选 **`Glimmer 1.5 30B`**（按键 `G`）
- **空载深度攻坚 / 复杂代码重构审校 / 高密度截图+长 Diff+扫描账表核对 / `150K–230K` 精细推理** 👉 选 **`Qwen3.8-Flash-Next`**（按键 `3`，已默认启用 `vision.max_tokens = 1024`）
- **整库源码、超长日志、整本财报合同（`250K–900K`）/ 追求极速问答与极速批量高密识图** 👉 选 **`Qwen4-35B-A3B`**（按键 `2`，已默认启用 `vision.max_tokens = 1024`）
- **从零手写别名感知编译器优化器 / 形式化 SMT 求解器 / 极难竞赛算法**（V3 唯一拉开本地 `44` 分代差的区间） 👉 直接切换 **云端前沿模型（如 `GPT-6.3-Astra`）**

## 目录结构速查

| 目录 / 文件 | 用途 |
|---|---|
| `01-流程与总报告/本地开源模型接入Codex与Strata标准化适配闭环SOP.md` | **接入新模型 / 升级 Strata 的标准作业手册（SOP）**，含 5 阶段闭环、服务端/客户端职责边界与实战避坑清单 |
| `01-流程与总报告/Codex本地Qwen4与Qwen3.8部署优化-项目结项总报告-2026-12-24.md` | **Qwen4 + G1 V1.7 项目结项总报告**（三代演进、4090 遥测与双通道 `7/8` 成绩单） |
| `01-流程与总报告/Qwen3.8部署优化与双通道全开放评测-结项总报告-2026-12-25.md` | **Qwen3.8 黄金方案（256K + `int8` + DFlash2）项目结项总报告**（G2 6 组标定、+67% 提速、双通道 **`8/8 = 100%`** 与 202.4K 压测） |
| `01-流程与总报告/Glimmer-1.5-30B-部署优化与双通道全开放评测-结项总报告-2026-12-25.md` | **Muse-Glimmer 1.5 30B（CHiPS 去审查）项目结项总报告**（22.3 GiB 显存缩容悬崖标定、`high 256` vs `xhigh 512` 双通道 8 组实测与三模型终极横评） |
| `01-流程与总报告/三模型能力边界压测总报告-2026-12-25.md` | **三模型六维能力边界压测总报告 V1（D1–D6）**（常规梯度算法 / 6 文件 Codex Agent / 25K–971K 长窗曲线 / 常规视觉 / 安全与工具自纠） |
| `01-流程与总报告/三模型vs云端锚点-V2地狱压测总报告-2026-12-25.md` | **三模型 vs 云端锚点 `GPT-6.3-Astra` V2 Nightmare 地狱压测总报告**（Link-Cut Tree / 16 文件崩溃恢复 / 零捞针长窗 / 高密视觉 `max_tokens=300` 悬崖反杀实证 / 客观不可解诚实闸门与代差总表） |
| `01-流程与总报告/三代梯度能力地图与V3极限压测总报告-2026-12-26.md` | **三代梯度能力地图（V1→V2→V3 Apex）与 `vision.max_tokens=1024` 消融总报告**（SSA 编译器+增量 SMT+MVCC / 24 文件五层分布式引擎 / 零标签均匀长文 900K 拐点 / 6 大对抗红牌陷阱 / 双 Qwen 高密视觉 `0→100` 消融铁证） |
| `01-流程与总报告/里程碑存档/` | V1.5 / V1.6 / V1.7、Qwen3.8 阶段进度与前期汇报原件 |
| `02-线上部署与一键回滚包/` | **线上生产核心包**：含 `G1 V1.7` 补丁与 diff、`codex-v1` 三模型启动器模板与备份（支持 `%LOCALAPPDATA%` / `%STRATA_MODELS_DIR%` 等环境变量自动展开），以及 Qwen3.8 / Glimmer / Strata 一键回滚与重应用脚本 |
| `03-CPU离线门禁套件/` | 零 GPU 离线门禁脚本（`redteam_v17` 1,227 用例 / `cut_points` 1,209 切分位 / `body_n0` / `args_n0` / `spot` / `check_qwen38_cpu` 24 用例 / `check_glimmer_cpu` 21 PASS + 2 GAP）与全绿证据 |
| `04-双通道评测与G5沙箱工具/` | Windows AppContainer 隔离判题器（G5 V1.1）、Qwen4 / Qwen3.8 / Glimmer 双入口编排脚本、G2 4090 标定脚本、**D1–D6 三代能力边界压测套件 V1 (`boundary_bench/`)、V2 Nightmare (`boundary_bench_v2/`) 与 V3 Apex (`boundary_bench_v3/`)**、不可变 BugsJS `-test` 冻结单测缓存 `frozen_tests/` 与实测汇总 JSON |
| `05-Strata-0.2.42升级/` | Strata `0.2.42` / `0.1.94` 升级验证、G1 V1.7 三方合并发布件（`official_0194_to_v17.diff`）与解析器一键切换脚本 `switch-parser.ps1` |
| `LICENSE` | **MIT + No Capture License (MITNC-1.1)**（源自 [the-shop/mitnc](https://github.com/the-shop/mitnc)） |

## 新电脑迁移与环境变量配置

所有脚本与启动器模板均已去硬编码，换新机克隆本仓库后按需设置以下环境变量即可直接复用（Strata 路径默认自动读取 `%LOCALAPPDATA%\Strata`）：

| 环境变量 | 说明 | 示例值 |
|---|---|---|
| `STRATA_MODELS_DIR` | 本地 GGUF / mmproj 权重根目录 | `<MODELS_DIR>` |
| `STRATA_PACKS_DIR` | 本地 pack 与词表目录 | `<PACKS_DIR>` |
| `STRATA_DFLASH2_DIR` | Qwen3.8 DFlash2 草稿器目录 | `<DFLASH2_DIR>` |
| `CODEX_LOCAL_V1_DIR` | `codex-v1` 日常启动器所在目录 | `D:\local-brain\codex-v1` |
| `ADAPT_ROOT`（可选） | 本仓库根目录，默认按脚本相对路径自动定位 | `<REPO_ROOT>` |

## 日常运维常用操作

在仓库根目录 `<REPO_ROOT>` 下执行 PowerShell：

- **日常启动本地模型**：运行 `Codex本地模型-离线启动.bat`（或 `python menu.py`）
  - 选 `2` 启动 **Qwen4**（极速主力）：默认 **`fp16` KV + `1M` + `high` + `--conversation-cache-mib 0` + `G1 V1.7`**（`:8095`）
  - 选 `3` 启动 **Qwen3.8**（重型深度攻坚）：默认 **`int8` KV + `256K` + DFlash2 `q4_0-selq4` + `high` + `--conversation-cache-mib 0` + `G1 V1.7`**（`:8096`）
  - 选 `G`（或 `10`）启动 **Glimmer 1.5 30B**（轻量去审查识图）：默认 **`q8_0` KV + `256K` + DFlash-2 `910b6e20 (k=7)` + CPU 视觉 + `high` + `G1 V1.7`**（`:8098`）
  - 选 `9`（或命令行加 `--check`）：零加载离线预检全部 **11 组**启动计划（Qwen4 ×4 + Qwen3.8 ×4 + Glimmer ×3）
- **0.1.94 解析器维护**（先停 Strata，还原官方用 `Official`，重应用 G1 V1.7 用 `V17`）：
  ```powershell
  pwsh -NoProfile -File ".\05-Strata-0.2.42升级\switch-parser.ps1" -Mode Official
  pwsh -NoProfile -File ".\05-Strata-0.2.42升级\switch-parser.ps1" -Mode V17
  ```
- **一键回滚 / 重应用 Glimmer 启动器配置**（需先设置 `$env:CODEX_LOCAL_V1_DIR` 或传 `-CodexV1Dir`）：
  ```powershell
  pwsh -NoProfile -File ".\02-线上部署与一键回滚包\rollback_glimmer_launcher.ps1" -CodexV1Dir "$env:CODEX_LOCAL_V1_DIR"
  pwsh -NoProfile -File ".\02-线上部署与一键回滚包\reapply_glimmer_golden.ps1" -CodexV1Dir "$env:CODEX_LOCAL_V1_DIR"
  ```
- **一键回滚 / 重应用 Qwen3.8 黄金启动器配置**：
  ```powershell
  pwsh -NoProfile -File ".\02-线上部署与一键回滚包\rollback_qwen38_launcher.ps1" -CodexV1Dir "$env:CODEX_LOCAL_V1_DIR"
  pwsh -NoProfile -File ".\02-线上部署与一键回滚包\reapply_qwen38_golden.ps1" -CodexV1Dir "$env:CODEX_LOCAL_V1_DIR"
  ```

## 获取仓库与完整离线评测题库

Git `main` 分支保存全部文档、SOP、脚本、补丁 diff、原版备份、冻结单测缓存与评测汇总数据；含 25 个嵌套 `.git` 仓库与 `node_modules` 的完整离线基准题库保存在 Release `v1.7-2026-12-24` 附件 `benchmark_bank_v1.7.zip`（已同步脱敏与更新校验和）：

```powershell
git clone https://github.com/adolf90625/local-models.git
gh release download v1.7-2026-12-24 -R adolf90625/local-models -p "benchmark_bank_v1.7.zip" -p "SHA256SUMS.txt"
Expand-Archive .\benchmark_bank_v1.7.zip -DestinationPath .\local-models\04-双通道评测与G5沙箱工具\ -Force
```

## 许可协议（License）

- 本仓库原创的文档、SOP、评测编排与标定脚本、G5 沙箱判题器、启动器配置及实测报告均采用 **[MIT + No Capture License (MITNC-1.1)](./LICENSE)**（`SPDX-License-Identifier: LicenseRef-MITNC-1.1`，协议上游：[the-shop/mitnc](https://github.com/the-shop/mitnc)）。
- 仓库中包含的第三方上游基准文件与冻结测试用例（如 Strata 官方参考/补丁基线文件、BugsJS / ESLint / hessian.js 冻结单测文件等）各自保留其原始上游许可协议与版权声明。
- **Strata 原版及衍生文件**：适用的上游 MIT 许可与版权声明原文见 [THIRD_PARTY_NOTICES/Strata-MIT.txt](./THIRD_PARTY_NOTICES/Strata-MIT.txt)（上游 [v0.2.41](https://github.com/Niko1221/Strata/blob/v0.2.41/LICENSE) 与 [v0.2.42](https://github.com/Niko1221/Strata/blob/v0.2.42/LICENSE) 的 `LICENSE` 内容相同）。该声明适用于 `02-线上部署与一键回滚包/` 和 `05-Strata-0.2.42升级/` 中的 Strata 原版备份、修改版 `frontend` 文件及相关补丁中包含的 Strata 代码。
