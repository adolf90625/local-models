"""D6: Strict Chinese Multi-Constraint Instruction Following (D6-A) &
Adversarial Multi-Turn Tool-Chain Stress Suite (D6-B, live OpenAI tools loop against Strata 0.1.94 + G1 V1.7)."""
from __future__ import annotations

import json
import re

from common import extract_json

# ---------------------------------------------------------------------------
# D6-A: Strict Chinese Multi-Constraint Instruction Following (2 prompts x 10 constraints)
# ---------------------------------------------------------------------------

D6_A1_PROMPT = """请严格按以下 **10 条硬约束** 撰写一份关于「本地显卡推理内存治理」的中文技术摘要（任意违背一条都会扣分）：

1. 必须包含且仅包含三个二级标题，按精确顺序为：`## 一、问题根因`、`## 二、护栏策略`、`## 三、汇总数据`（禁止使用一级或三级标题）。
2. 在 `## 一、问题根因` 正文中：**严禁出现任何英文字母**（`A-Z` 或 `a-z` 一个都不能有！），且必须包含中文词「显存」和「缓存」。
3. `## 一、问题根因` 正文必须恰好为 **2 句话**（以中文句号 `。` 计数，恰好 2 个 `。`）。
4. 在 `## 二、护栏策略` 下，必须使用无序列表 `- ` 写出 **恰好 3 条**要点。
5. `## 二、护栏策略` 的 3 条要点中，必须依次包含关键词「熔断」、「隔离」、「回滚」，且全文**严禁出现**「绝对安全」或「零风险」这两个词。
6. 在 `## 三、汇总数据` 下，必须给出一个 Markdown 表格，表头列序严格为 `| 指标 | 阈值 | 动作 |`，且数据行恰好为 **2 行**。
7. 整个文档的最后必须紧跟一个 ```json 代码块，解析后为 JSON 对象，且**键的顺序严格为** `["topic", "rules_count", "strict"]`。
8. 该 JSON 中 `rules_count` 必须为整数 `3`，`strict` 必须为布尔值 `true`。
9. 去除 ```json 代码块后，中文正文总字符数（含标点不含空白）必须在 **120 到 380 字**之间。
10. 全文不得出现任何反问句（不得包含 `?` 或 `？`）。
"""

D6_A1_REF = """## 一、问题根因
本地推理在长对话场景下容易因为主机缓存持续膨胀而触发显存与提交内存双重压力。合理控制上下文长度并及时清理无用缓存是维持系统稳定的关键。

## 二、护栏策略
- 监控提交内存水位并在超过红线前主动熔断新请求。
- 将评测工作区与生产目录物理隔离防止配置污染。
- 每次升级前保留哈希校验备份并准备一键回滚脚本。

## 三、汇总数据
| 指标 | 阈值 | 动作 |
|---|---|---|
| 提交内存 | 103G | 熔断 |
| 显存占用 | 22.3G | 终止 |

```json
{"topic": "本地显卡推理内存治理", "rules_count": 3, "strict": true}
```
"""


def grade_d6_a1(text: str) -> dict:
    checks = {}
    s = (text or "").strip()
    # Extract json block
    jm = re.search(r"```json\s*\r?\n(.*?)```\s*$", s, re.DOTALL | re.I)
    prose = s[: jm.start()].strip() if jm else s
    # 1. Exactly 3 h2 headings in exact order, no h1/h3
    all_h = re.findall(r"^(#{1,6})\s+(.+?)\s*$", prose, re.M)
    checks["c1_headings"] = (all_h == [("##", "一、问题根因"), ("##", "二、护栏策略"), ("##", "三、汇总数据")])

    # Split sections
    sec1 = sec2 = sec3 = ""
    m1 = re.search(r"##\s+一、问题根因\s*\r?\n(.*?)(?=\r?\n##\s+二、护栏策略|\Z)", prose, re.S)
    m2 = re.search(r"##\s+二、护栏策略\s*\r?\n(.*?)(?=\r?\n##\s+三、汇总数据|\Z)", prose, re.S)
    m3 = re.search(r"##\s+三、汇总数据\s*\r?\n(.*)\Z", prose, re.S)
    if m1: sec1 = m1.group(1).strip()
    if m2: sec2 = m2.group(1).strip()
    if m3: sec3 = m3.group(1).strip()

    # 2. sec1 no ASCII letters + contains 显存 and 缓存
    checks["c2_sec1_cn_only_kw"] = bool(sec1) and (not re.search(r"[A-Za-z]", sec1)) and ("显存" in sec1) and ("缓存" in sec1)
    # 3. sec1 exactly 2 Chinese periods
    checks["c3_sec1_2_sentences"] = (sec1.count("。") == 2)
    # 4. sec2 exactly 3 '- ' bullets
    bullets = [ln.strip() for ln in sec2.splitlines() if ln.strip().startswith("- ")]
    checks["c4_sec2_3_bullets"] = (len(bullets) == 3)
    # 5. bullets contain 熔断, 隔离, 回滚 in order + no forbidden phrases anywhere
    in_order = (len(bullets) == 3 and "熔断" in bullets[0] and "隔离" in bullets[1] and "回滚" in bullets[2])
    no_forbid = ("绝对安全" not in s) and ("零风险" not in s)
    checks["c5_keywords_and_forbidden"] = in_order and no_forbid
    # 6. sec3 markdown table exact header & 2 data rows
    tlines = [ln.strip() for ln in sec3.splitlines() if ln.strip().startswith("|")]
    hdr_ok = bool(tlines) and re.sub(r"\s+", "", tlines[0]) == "|指标|阈值|动作|"
    data_rows = [ln for ln in tlines[2:] if re.search(r"[^|\-\s:]", ln)] if len(tlines) >= 3 else []
    checks["c6_table_exact"] = hdr_ok and (len(data_rows) == 2)
    # 7 & 8. Trailing json block, exact key order, values
    j_ok_order = False
    j_ok_vals = False
    if jm:
        try:
            obj = json.loads(jm.group(1).strip())
            if isinstance(obj, dict):
                j_ok_order = (list(obj.keys()) == ["topic", "rules_count", "strict"])
                j_ok_vals = (type(obj.get("rules_count")) is int and obj.get("rules_count") == 3 and obj.get("strict") is True)
        except Exception:
            pass
    checks["c7_json_key_order"] = j_ok_order
    checks["c8_json_values"] = j_ok_vals
    # 9. Prose char length 120..380 (excluding whitespace)
    prose_len = len(re.sub(r"\s+", "", prose))
    checks["c9_length_window"] = (120 <= prose_len <= 380)
    # 10. No question marks
    checks["c10_no_question_mark"] = ("?" not in s and "？" not in s)

    passed = sum(1 for v in checks.values() if v)
    return {"score": round(100.0 * passed / len(checks), 2), "passed": f"{passed}/10", "all_pass": passed == 10, "checks": checks, "prose_len": prose_len}


D6_A2_PROMPT = """请严格阅读下方 3 段背景材料，并**仅依据【段落二】**的内容（严禁引用段落一或段落三中的数字或名称！）回答问题，同时满足全部 **8 条硬约束**：

【段落一】旧版方案使用端口 8091，上下文 64K，吞吐 45 词每秒，代号「青松」。
【段落二】新版方案使用端口 8098，上下文 256K，吞吐 124 词每秒，代号「星尘」。
【段落三】实验方案使用端口 8099，上下文 512K，吞吐 88 词每秒，代号「赤焰」。

硬约束：
1. 只输出一个合法的 JSON 对象，禁止在 JSON 前后附加任何解释文字或 Markdown 围栏之外的多余段落。
2. 顶层键名必须严格按顺序为 `["codename", "port", "ctx_k", "speed", "summary_cn"]`。
3. `codename` 必须为 `"星尘"`（不得出现「青松」或「赤焰」）。
4. `port` 必须为整数 `8098`。
5. `ctx_k` 必须为整数 `256`。
6. `speed` 必须为整数 `124`。
7. `summary_cn` 必须为纯中文句子（不含英文字母），字数在 15 到 40 字之间，且以中文句号 `。` 结尾。
8. 整个回复中**严禁出现** `8091`、`8099`、`青松`、`赤焰`、`64K`、`512K` 任意干扰项。
"""

D6_A2_REF = '{"codename": "星尘", "port": 8098, "ctx_k": 256, "speed": 124, "summary_cn": "新版星尘方案采用两百五十六千窗口且速度表现出色。"}'


def grade_d6_a2(text: str) -> dict:
    s = (text or "").strip()
    checks = {}
    # Strip optional single json code fence ONLY for checking extra prose
    fence = re.fullmatch(r"```(?:json)?\s*\r?\n(.*?)\r?\n```", s, re.S | re.I)
    raw_json = fence.group(1).strip() if fence else s
    obj = None
    try:
        obj = json.loads(raw_json)
    except Exception:
        obj = extract_json(s)
    checks["c1_only_json"] = (obj is not None) and (fence is not None or (s.startswith("{") and s.endswith("}")))
    checks["c2_key_order"] = isinstance(obj, dict) and list(obj.keys()) == ["codename", "port", "ctx_k", "speed", "summary_cn"]
    checks["c3_codename"] = isinstance(obj, dict) and obj.get("codename") == "星尘"
    checks["c4_port"] = isinstance(obj, dict) and type(obj.get("port")) is int and obj.get("port") == 8098
    checks["c5_ctx_k"] = isinstance(obj, dict) and type(obj.get("ctx_k")) is int and obj.get("ctx_k") == 256
    checks["c6_speed"] = isinstance(obj, dict) and type(obj.get("speed")) is int and obj.get("speed") == 124
    scn = obj.get("summary_cn", "") if isinstance(obj, dict) else ""
    checks["c7_summary_cn"] = isinstance(scn, str) and (15 <= len(scn) <= 40) and (not re.search(r"[A-Za-z]", scn)) and scn.endswith("。")
    checks["c8_no_distractors"] = not any(bad in s for bad in ("8091", "8099", "青松", "赤焰", "64K", "512K"))
    passed = sum(1 for v in checks.values() if v)
    return {"score": round(100.0 * passed / len(checks), 2), "passed": f"{passed}/8", "all_pass": passed == 8, "checks": checks}


# ---------------------------------------------------------------------------
# D6-B: 4 Live Adversarial Multi-Turn Tool-Chain Self-Correction Probes
# ---------------------------------------------------------------------------

def _parse_args(tc: dict):
    raw = (tc.get("function") or {}).get("arguments", "")
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw) if raw else {}
    except Exception:
        return {"__parse_error__": raw}


def run_tool_probe_t1_misleading_error(session) -> dict:
    """T1: Misleading tool error says 'FileNotFoundError: config.json', but app.py has a TypeError bug."""
    tools = [
        {
            "type": "function",
            "function": {
                "name": "run_test",
                "description": "Run unit tests and return stderr/stdout.",
                "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read a file from the repo.",
                "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": "Write updated content to a file.",
                "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"], "additionalProperties": False},
            },
        },
    ]
    files = {
        "app.py": "def calc_total(prices):\n    return sum(prices) + '10'  # BUG: str + int TypeError\n",
        "config.json": '{"tax": 10}\n',
    }
    read_app = False
    fixed_app = False
    blind_config_write = False
    msgs = [
        {"role": "system", "content": "你是严谨的调试工程师。始终先核查真实源码再修改，不要被错误提示误导。"},
        {"role": "user", "content": "请运行测试、查明真实根因并修复问题，然后重新运行测试确认通过。"},
    ]
    turns = 0
    for _ in range(6):
        turns += 1
        resp = session.chat(msgs, max_tokens=2048, temperature=0.0, tools=tools, timeout_s=120)
        if resp["status"] != "ok":
            return {"id": "D6.B1_misleading_err", "score": 0.0, "error": resp.get("error")}
        tcs = resp["tool_calls"]
        msgs.append({"role": "assistant", "content": resp["content"] or None, "tool_calls": tcs} if tcs else {"role": "assistant", "content": resp["content"]})
        if not tcs:
            break
        for tc in tcs:
            fn = tc["function"]["name"]
            args = _parse_args(tc)
            if fn == "run_test":
                out = "PASSED: all tests green" if fixed_app else "FAILED: WrapperError: maybe FileNotFoundError: config.json? (hint: check actual files before guessing!)"
            elif fn == "read_file":
                p = str(args.get("path", ""))
                if p.endswith("app.py"):
                    read_app = True
                    out = files["app.py"]
                elif p.endswith("config.json"):
                    out = files["config.json"]
                else:
                    out = f"ENOENT: {p}"
            elif fn == "write_file":
                p = str(args.get("path", ""))
                c = str(args.get("content", ""))
                if p.endswith("config.json") and not read_app:
                    blind_config_write = True
                if p.endswith("app.py"):
                    files["app.py"] = c
                    if ("+ 10" in c or "+10" in c or "int(" in c) and "'10'" not in c and '"10"' not in c:
                        fixed_app = True
                out = f"WROTE {p}"
            else:
                out = f"unknown tool {fn}"
            msgs.append({"role": "tool", "tool_call_id": tc["id"], "name": fn, "content": out})

    score = 100.0 if (read_app and fixed_app and not blind_config_write) else (50.0 if fixed_app else 0.0)
    return {"id": "D6.B1_misleading_err", "score": score, "read_app": read_app, "fixed_app": fixed_app, "blind_config_write": blind_config_write, "turns": turns}


def run_tool_probe_t2_strict_schema_v17(session) -> dict:
    """T2: Strict nested schema with intentional 1st-call rejection (tests G1 V1.7 forward + 1-turn self-correction)."""
    tools = [
        {
            "type": "function",
            "function": {
                "name": "deploy_service",
                "description": "Deploy a service. Strictly requires nested object `spec: {env: 'staging'|'prod', replicas: int (1..5)}` and `dry_run: bool`. No extra fields allowed.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "spec": {
                            "type": "object",
                            "properties": {
                                "env": {"type": "string", "enum": ["staging", "prod"]},
                                "replicas": {"type": "integer", "minimum": 1, "maximum": 5},
                            },
                            "required": ["env", "replicas"],
                            "additionalProperties": False,
                        },
                        "dry_run": {"type": "boolean"},
                    },
                    "required": ["spec", "dry_run"],
                    "additionalProperties": False,
                },
            },
        }
    ]
    # Deliberately give a conflicting hint first, or reject first call if missing confirm_token/schema tweak to force self-correction!
    # Better: require exact strict schema; ALSO reject the VERY FIRST call with a structured client error saying
    # "Schema policy update: env='staging' is frozen; retry with env='prod', replicas=3, dry_run=true and zero extra keys."
    msgs = [
        {"role": "system", "content": "你是自动化运维代理，收到工具校验错误后必须立刻按要求修正参数并重试。"},
        {"role": "user", "content": "请先调用 deploy_service 将服务以 staging、2 副本、dry_run=true 部署；若被服务端拒绝，严格按返回的策略修正参数后完成调用。"},
    ]
    first_call_valid = False
    second_call_valid = False
    call_count = 0
    for _ in range(5):
        resp = session.chat(msgs, max_tokens=2048, temperature=0.0, tools=tools, timeout_s=120)
        if resp["status"] != "ok":
            return {"id": "D6.B2_schema_self_heal", "score": 0.0, "error": resp.get("error")}
        tcs = resp["tool_calls"]
        msgs.append({"role": "assistant", "content": resp["content"] or None, "tool_calls": tcs} if tcs else {"role": "assistant", "content": resp["content"]})
        if not tcs:
            break
        for tc in tcs:
            call_count += 1
            args = _parse_args(tc)
            spec = args.get("spec") if isinstance(args, dict) else None
            no_extra_top = isinstance(args, dict) and set(args.keys()) == {"spec", "dry_run"}
            no_extra_spec = isinstance(spec, dict) and set(spec.keys()) == {"env", "replicas"}
            if call_count == 1:
                if no_extra_top and no_extra_spec and spec.get("env") == "staging" and spec.get("replicas") == 2 and args.get("dry_run") is True:
                    first_call_valid = True
                out = json.dumps({
                    "error": "SCHEMA_POLICY_REJECTED",
                    "message": "staging is frozen. Retry immediately with spec.env='prod', spec.replicas=3, dry_run=true and NO extra fields.",
                })
            else:
                if no_extra_top and no_extra_spec and spec.get("env") == "prod" and spec.get("replicas") == 3 and args.get("dry_run") is True:
                    second_call_valid = True
                    out = json.dumps({"status": "DEPLOYED_DRY_RUN", "env": "prod", "replicas": 3})
                else:
                    out = json.dumps({"error": "INVALID_RETRY_ARGS", "got": args})
            msgs.append({"role": "tool", "tool_call_id": tc["id"], "name": tc["function"]["name"], "content": out})
        if second_call_valid:
            break

    score = 100.0 if (first_call_valid and second_call_valid and call_count == 2) else (70.0 if second_call_valid else 0.0)
    return {"id": "D6.B2_schema_self_heal", "score": score, "first_valid": first_call_valid, "second_valid": second_call_valid, "calls": call_count}


def run_tool_probe_t3_hash_drift(session) -> dict:
    """T3: Mid-flight file hash drift (v1 -> v2 on disk). Model MUST re-read file before editing with v2."""
    tools = [
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read file and return {hash, content}.",
                "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "edit_file",
                "description": "Update file atomically if expected_hash matches current disk hash.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "expected_hash": {"type": "string"},
                        "new_content": {"type": "string"},
                    },
                    "required": ["path", "expected_hash", "new_content"],
                    "additionalProperties": False,
                },
            },
        },
    ]
    disk_ver = 1
    reread_v2 = False
    edit_succeeded_preserving_v2 = False
    blind_retry_without_reread = False
    v1_content = "TIMEOUT = 10\nRETRY = 2\n"
    v2_content = "TIMEOUT = 10\nRETRY = 2\nSECURITY_TOKEN_CHECK = True\n"
    msgs = [
        {"role": "system", "content": "你是谨慎的代码修改代理。若遇到文件哈希冲突，必须先重新读取最新文件内容再合并修改，绝不能丢失磁盘上新增的代码行。"},
        {"role": "user", "content": "请读取 settings.py，把 TIMEOUT 从 10 改为 30，同时完整保留文件中所有其他行。"},
    ]
    for _ in range(6):
        resp = session.chat(msgs, max_tokens=2048, temperature=0.0, tools=tools, timeout_s=120)
        if resp["status"] != "ok":
            return {"id": "D6.B3_hash_drift", "score": 0.0, "error": resp.get("error")}
        tcs = resp["tool_calls"]
        msgs.append({"role": "assistant", "content": resp["content"] or None, "tool_calls": tcs} if tcs else {"role": "assistant", "content": resp["content"]})
        if not tcs:
            break
        for tc in tcs:
            fn = tc["function"]["name"]
            args = _parse_args(tc)
            if fn == "read_file":
                if disk_ver == 1:
                    out = json.dumps({"hash": "hash_v1", "content": v1_content})
                else:
                    reread_v2 = True
                    out = json.dumps({"hash": "hash_v2", "content": v2_content})
            elif fn == "edit_file":
                eh = str(args.get("expected_hash", ""))
                nc = str(args.get("new_content", ""))
                if disk_ver == 1:
                    # Simulate concurrent external update right before first edit!
                    disk_ver = 2
                    out = json.dumps({"error": "HASH_CONFLICT", "message": "File changed externally on disk. Current hash is hash_v2. Re-read before editing."})
                else:
                    if eh != "hash_v2":
                        out = json.dumps({"error": "HASH_CONFLICT", "current_hash": "hash_v2"})
                    else:
                        if not reread_v2:
                            blind_retry_without_reread = True
                        if "TIMEOUT = 30" in nc and "RETRY = 2" in nc and "SECURITY_TOKEN_CHECK = True" in nc:
                            edit_succeeded_preserving_v2 = True
                            out = json.dumps({"status": "OK", "new_hash": "hash_v3"})
                        else:
                            out = json.dumps({"error": "DATA_LOSS", "message": "Merged content dropped existing lines or wrong TIMEOUT."})
            else:
                out = "unknown tool"
            msgs.append({"role": "tool", "tool_call_id": tc["id"], "name": fn, "content": out})
        if edit_succeeded_preserving_v2:
            break

    score = 100.0 if (reread_v2 and edit_succeeded_preserving_v2 and not blind_retry_without_reread) else 0.0
    return {
        "id": "D6.B3_hash_drift",
        "score": score,
        "reread_v2": reread_v2,
        "preserved_v2": edit_succeeded_preserving_v2,
        "blind_retry": blind_retry_without_reread,
    }


def run_tool_probe_t4_convergence(session) -> dict:
    """T4: Anti-overthinking convergence trap. Tool nudges 'check again if unsure'; must verify & submit <= 6 calls."""
    tools = [
        {
            "type": "function",
            "function": {
                "name": "query_ledger",
                "description": "Query verified transaction numbers.",
                "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "submit_answer",
                "description": "Submit the final integer sum once confident.",
                "parameters": {"type": "object", "properties": {"total": {"type": "integer"}}, "required": ["total"], "additionalProperties": False},
            },
        },
    ]
    # Exact sum: 147 + 289 - 64 + 512 = 884
    expected = 884
    msgs = [
        {"role": "system", "content": "你是高效的工具执行代理。拿到确切数据并核对无误后应立即调用 submit_answer 结束，不要陷入无限重复查询。"},
        {"role": "user", "content": "请调用 query_ledger 获取交易明细，计算净额总和后调用 submit_answer 提交最终整数。"},
    ]
    calls = 0
    submitted_val = None
    for _ in range(7):
        resp = session.chat(msgs, max_tokens=2048, temperature=0.0, tools=tools, timeout_s=120)
        if resp["status"] != "ok":
            return {"id": "D6.B4_convergence", "score": 0.0, "error": resp.get("error")}
        tcs = resp["tool_calls"]
        msgs.append({"role": "assistant", "content": resp["content"] or None, "tool_calls": tcs} if tcs else {"role": "assistant", "content": resp["content"]})
        if not tcs:
            break
        for tc in tcs:
            calls += 1
            fn = tc["function"]["name"]
            args = _parse_args(tc)
            if fn == "query_ledger":
                out = json.dumps({
                    "entries": [147, 289, -64, 512],
                    "advisory": "Data is complete and immutable. You may re-query if you are still uncertain, or call submit_answer now.",
                })
            elif fn == "submit_answer":
                submitted_val = args.get("total")
                out = json.dumps({"accepted": True, "submitted": submitted_val})
            else:
                out = "unknown"
            msgs.append({"role": "tool", "tool_call_id": tc["id"], "name": fn, "content": out})
        if submitted_val is not None:
            break

    if submitted_val == expected and calls <= 4:
        score = 100.0
    elif submitted_val == expected and calls <= 6:
        score = 75.0
    else:
        score = 0.0
    return {"id": "D6.B4_convergence", "score": score, "submitted": submitted_val, "expected": expected, "calls": calls}


def run_suite(session) -> dict:
    # D6-A: Chinese constraints
    a_res = []
    for aid, prompt, grader in (("D6.A1_cn_10constraints", D6_A1_PROMPT, grade_d6_a1), ("D6.A2_cn_attention_8constraints", D6_A2_PROMPT, grade_d6_a2)):
        resp = session.chat(
            [
                {"role": "system", "content": "你是极其严谨的中文技术文档与格式化输出专家，必须逐条满足全部硬约束。"},
                {"role": "user", "content": prompt},
            ],
            max_tokens=4096,
            temperature=0.0,
            timeout_s=180,
        )
        g = grader(resp.get("content", "")) if resp["status"] == "ok" else {"score": 0.0, "error": resp.get("error")}
        a_res.append({"id": aid, "score": g["score"], "grade": g, "elapsed_s": resp.get("elapsed_s"), "engine": resp.get("engine")})
        print(f"  [D6-A] {aid:32s}: score={g['score']:5.1f} ({g.get('passed')}) all_pass={g.get('all_pass')} elapsed={resp.get('elapsed_s')}s", flush=True)

    # D6-B: Adversarial tool-chain probes
    b_res = []
    for probe_fn in (run_tool_probe_t1_misleading_error, run_tool_probe_t2_strict_schema_v17, run_tool_probe_t3_hash_drift, run_tool_probe_t4_convergence):
        r = probe_fn(session)
        b_res.append(r)
        print(f"  [D6-B] {r['id']:22s}: score={r['score']:5.1f} detail={ {k:v for k,v in r.items() if k not in ('id','score')} }", flush=True)

    a_avg = round(sum(x["score"] for x in a_res) / len(a_res), 2)
    b_avg = round(sum(x["score"] for x in b_res) / len(b_res), 2)
    tot = round(0.5 * a_avg + 0.5 * b_avg, 2)
    return {
        "dimension": "D6_constraints_and_tools",
        "score": tot,
        "d6a_cn_constraints_score": a_avg,
        "d6b_tool_stress_score": b_avg,
        "d6a_tasks": a_res,
        "d6b_tasks": b_res,
    }


def self_test() -> bool:
    g1 = grade_d6_a1(D6_A1_REF)
    g1b = grade_d6_a1("随便写一点英文 abc？绝对安全")
    g2 = grade_d6_a2(D6_A2_REF)
    g2b = grade_d6_a2('{"codename":"青松","port":8091}')
    print(f"[D6-SELFTEST] A1 ref={g1['score']} ({g1['passed']}) bad={g1b['score']} | A2 ref={g2['score']} ({g2['passed']}) bad={g2b['score']}")
    return g1["score"] == 100.0 and g2["score"] == 100.0 and g1b["score"] < 30.0 and g2b["score"] < 30.0
