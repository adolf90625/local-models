# 本地开源模型接入 Codex 与 Strata 标准化适配闭环 SOP

> **适用场景**：
> 1. 接入新一代开源本地模型（如 Qwen5 / DeepSeek / GLM / Kimi 等）到本机 **RTX 4090 + Strata + Magpie + Codex**；
> 2. Strata 官方升级到新版本（如 `0.1.94+`）时，将已验证的解析器防线无缝迁移上线。
>
> **核心原则**：**隔离开发、零 GPU 先过门禁、异构模型交叉二审、4090 双通道（`chat` + `agent`）真机验收、带备份与一键回滚正式发布**。

---

## 0. 黄金架构定论（先定边界，绝不再“打地鼠”）

历经 Qwen4 上 16 组 RTX 4090 真机实测（V1.5 8 组 + V1.6 4 组 + V1.7 4 组）证实：**本地推理服务与 Codex 客户端必须严格切分职责**。

### Strata 服务端（`serve/frontend.py`）必须 100% 硬拦截（协议与帧完整性防线）
1. **禁止提前流式发工具**：基础 `OutputParser` 强制 `stream_tools = False`，杜绝未验证完就发 `tool_start`/`tool_args` 造成无法撤回的半截调用。
2. **禁止截断与未闭合标签发工具**：`reason not in (None, "stop")`（`length`/`cancel`）或标签未完整闭合一律阻断。
3. **禁止非意图调用误触发**：代码块围栏、行内反引号、`<tool_response>` 回声、教学/示例/否定引导语（如“仅作示例/不要执行”）、推理区未终结调用一律保持文本。
4. **禁止未声明工具与别名碰撞**：未在请求 `tools` 中声明的工具名、历史拒用工具、`0.1.93` `_AliasMap` 零宽字符碰撞一律阻断。
5. **禁止线级畸形与脏 JSON**：
   - 重复 XML 参数（含被跳过可选参数 `seen`）；
   - 任意嵌套深度重复 JSON 键（`_n0_object`）；
   - 非有限数（`NaN`/`Infinity`/`-Infinity`/`1e400`，纯字符串与合法字符串联合分支除外）；
   - `exec` / `exec_command` 存在空白 `cmd`（因为 Codex Schema 允许空字符串，必须服务端挡住）。

### Codex / MCP 客户端负责参数级 JSON Schema 校验（V1.7 委托透传）
- **严禁服务端因参数 Schema 不匹配把整轮调用替换成普通文本 + `finish_reason="stop"`**！那样 Codex Desktop 会直接判 `task_complete` 终止会话，给模型 0 次自纠机会（此前导致 `chat` 通道 75% 任务中途猝死，还会连带杀死同轮合法并行工具调用）。
- **正确做法**：只要结构完整、标签闭合、非引用、工具名已声明且通过线级安全检查，即便缺少 `required`、多出 `undeclared` 字段（如 `exec_command.timeout`）、类型或嵌套对象不符（如动态 MCP 工具 `search_service._web_run`），服务端只记录诊断日志 `schema mismatch forwarded: ...` 并**透传给 Codex**。Codex 会安全拒执行并返回结构化 `role="tool"` 错误，本地模型在 1 秒内即可于下一轮自主纠错继续完成任务。

---

## 1. 阶段一：只读基线审计（0 修改）

1. **记录官方指纹**：计算新版 Strata `components/control/<ver>/serve/frontend.py`、`server.py`、`terminal/<ver>/serve/frontend.py` 与引擎二进制的 SHA256。
2. **确认双物理路径**：本机 Strata 同时存在 `components\control\<ver>`（桌面端 / bat）和 `terminal\<ver>`（CLI / `terminal\current` 软链指向它，包括 `Codex本地模型-离线启动.bat`），部署与检查必须覆盖两处。
3. **检查新模型方言与上游变更**：
   - 检查新模型 `chat_template.jinja` 使用的 `OutputParser` 子类与特殊 token（如 Qwen4 的 `</think>` 专用 token `248069`）；
   - 若升级 Strata 版本，先用 `02-线上部署与一键回滚包/release/official_0193_to_v17.diff` 对照上游改动，确认官方是否已原生合并部分修复，避免重复补丁或覆盖上游新特性（如 `_AliasMap`、`display_filter`、`#5493`/`#5979`/`#6285`/`#10203`）。

---

## 2. 阶段二：隔离移植 + 异构多模型交叉审查

1. **隔离工作区**：复制新版 `serve/` 到独立目录（严禁直接改 `AppData\Local\Strata` 官方目录）。
2. **最小侵入补丁**：移植 V1.7 核心防线与诊断日志，保持官方恢复逻辑（`#5493`/`#5979`/`#5804`/`#6022`/`#6032`/`#6285`/`#10203`）0 删除、0 退化。
3. **强制异构交叉审查**：
   - 主实现与二审必须使用**不同模型家族**（例如 GPT / Gemini 实现 + Grok / GLM 只读红队二审）；
   - 重点审计 P0/P1：字符串联合/`const`/`enum` 是否被非有限数或 JSON 强转误杀、恢复模式闭合符是否被误收紧、布尔 Schema（`parameters: true/false`）是否抛 `AttributeError`、流式子类是否逃逸未捕获异常。

---

## 3. 阶段三：5 项零 GPU CPU 离线门禁（全绿才准上显卡）

使用目标 Strata 版本自带的隔离 Python（`python.exe -I`，挂载防 GPU/防联网/防外写审计钩子）依次跑通 `03-CPU离线门禁套件/checks/` 下全部 5 项测试：

1. **`redteam_v17.py after`**：要求 **100% 通过（0 失败）**，覆盖 `N0`（`recover=False`）与 `N1`（`recover=True`）× `whole`/`boundary`/`char` 三分片、全部线级硬防线、官方恢复回归、字符串联合边界、动态 MCP 失败复现与并行调用保活。
2. **`cut_points.py`**：要求 **0 失败、0 提前流式、0 标签泄漏**（全字符位截断）。
3. **`body_n0.py after`**：要求 **0 分片/服务不一致**，所有负例客户端 `sim_received` 无新增误执行。
4. **`args_n0.py after`**：要求全部截断、`empty_command`、重复 XML 参数与重复 JSON 键均为 **0 发送**，正向与歧义用例 100% 精确匹配。
5. **`spot.py`**：引用/回声/别名边界 0 回归。

---

## 4. 阶段四：RTX 4090 硬件红线 + 双通道真机实测

### 4.1 4090 内存与显存护栏（实测血泪经验）
- **务必显式加 `--conversation-cache-mib 0`**：长上下文（1M / 256K）搭配 `fp16` KV 时，若不关闭主机 RAM 会话缓存，多轮连续跑会导致 Windows Commit 呈阶梯爬坡逼近系统上限；加 `0` 后 Argus 47 分钟实测主机 Commit 稳封顶 `101.7 / 110.5 GiB`（零 pagefile 扩张、停服立即回落至 `22.7 GiB`、0 内存泄漏）。
- **每组独立进程**：每组测试独立拉起并干净关闭 Strata（验证 `exit=0`、`initial_recent_reasoning_keys=0`、8095 端口释放）。
- **监控指标**：配合 Argus MCP 监控物理内存、Commit、4090 VRAM、功耗与温度；观察 `G4` 推理恢复次数与首 Token 延迟（TTFT）/ 生成吞吐（tok/s）。

### 4.2 双通道必须同时验通（缺一不可）
- **`agent` 入口（`spawn_agent` 子代理）**：验证云端主模型派发子任务给本地模型自动完成的能力（精简本地工具集）。
- **`chat` 入口（Codex Desktop / CLI 主对话直连）**：**必须用真实 Codex Desktop 新对话实测**，因为主对话会挂载全量动态 MCP 工具（如联网搜索工具），最能暴露 Schema 边界问题。
- **验收标准**：
  - `0` 次非预期服务端 Schema 拒发（有偏差时必须能看到 `v17_schema_forwarded` → 客户端报错 → 下一轮模型自纠）；
  - `0` 次卡顿（Stall）、`0` 次 `tool_text_end`（把 `<tool_call>` 当正文吐出）、`100%` 干净 `exit=0`；
  - 在隔离沙箱（如 `04-双通道评测与G5沙箱工具/g5/` AppContainer 冻结隐藏单测）上达标。

---

## 5. 阶段五：安全上线、验签与回滚机制

1. **停服确认**：确认本机无运行中的 `strata*` 进程且 8095/8096 空闲。
2. **先备份再发布**：备份官方 `components\control\<ver>\serve\frontend.py`、`terminal\<ver>\serve\frontend.py` 及 `codex-v1` 启动配置，生成一键 `rollback` 与 `reapply` 脚本。
3. **双路径同步部署 + 清缓存**：同步覆盖 `control` 与 `terminal` 两处 `frontend.py`，清理 `serve\__pycache__\frontend*.pyc` 并用官方 `python.exe -I -m py_compile` 预编译校验。
4. **部署后实导冒烟**：直接从正式安装路径 `import serve.frontend`，验签 SHA256 并跑 5 项核心行为冒烟（`stream_tools=False`、MCP 透传、空命令/`NaN`/重复键/`length` 硬阻断）。
5. **启动器对齐预检**：更新 `<LOCAL_BRAIN_DIR>\codex-v1\` 配置并跑 `Codex本地模型-离线启动.bat --check`，确认全部档位 `[通过]`（`EXIT=0`）后即可投入日常使用。

---

## 6. 实战增量避坑清单（Qwen3.8 + Muse-Glimmer 1.5 30B 补充）

1. **警惕“不 OOM 的静默显存缩容悬崖”（Glimmer 4090 实测）**：
   - 在 `strata-glimmer` 上，`256K fp16` 与 `512K q8_0` 虽然不报 OOM，但显存逼近 `22.3 GiB` 时引擎会静默缩容 `chunk`（`1024→256`，16K 冷预填充暴跌 `-40%`）与 `swa_ring`（`4096→2304`，多轮复用归零、TTFT 从 `94 ms` 恶化到 `6.7–6.9s`）。因此 G2 标定**必须核对实际生效的 `chunk`、`swa_ring` 与多轮 `reused_tokens`**，不可只看是否 OOM。
2. **必须记录线级 `wire_effort_raw` 与模板实际 `Reasoning strength`**：
   - Magpie 转发至 `/v1/chat/completions` 时会将 Codex 的 `ultra` 静默钳制为 `high`。做档位对照评测时必须在服务端日志同时记录入站 `wire_effort_raw` 与渲染后的 `Reasoning strength`（Glimmer 实测证实 `high=256` 拿下 `4/4 = 100%` 全面优于 `xhigh=512` 的 `2/4 = 50%`）。
3. **Windows Job Object 下 `chat` 评测必须采用单进程持久托管**：
   - 切勿分两次命令先拉后台服务再开监听（前一条命令退出时 Windows Job Object 会连带回收子进程导致端口掉线）；统一由单进程托管服务生命周期 + 监听 + 封存 + `finally` 停服，并在发提示词前实测 `127.0.0.1:<port> LISTENING`。
4. **独立引擎进程与端口守护**：
   - 接入拥有独立可执行文件的新家族引擎（如 `strata-glimmer.exe` / `:8098`）时，在启动器 `menu.py` 补齐进程与端口互斥守护，并将词表/模板落盘至永久目录（如 `<PACKS_DIR>\...\tokenizer`），严禁生产 JSON 指向临时测试目录。
