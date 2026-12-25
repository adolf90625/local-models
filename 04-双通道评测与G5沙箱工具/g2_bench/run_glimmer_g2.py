"""G2 RTX 4090 Hardware, KV, DFlash-2 (910b6e20), Context (256K vs 512K), and Prefix-Reuse Calibration
for Muse-Glimmer-1.5-30B-CHiPS-Abliterated-UD-Q4_K_XL on Strata 0.1.94 + G1 V1.7 (isolated port 8098)."""
from __future__ import annotations

import ctypes
import datetime
import http.client
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.modules["_wmi"] = None

STRATA = Path(os.environ["LOCALAPPDATA"]) / "Strata"
TERM = STRATA / "terminal" / "0.1.94"
ENGINE_DIR = STRATA / "components" / "shapes" / "glimmer" / "engine" / "0.1.94-windows-x86_64-cuda-cuda13"
ENGINE_EXE = ENGINE_DIR / "strata-glimmer.exe"
PYTHON_EXE = TERM / "python" / "python.exe"

ADAPT_ROOT = Path(os.environ.get("ADAPT_ROOT", str(Path(__file__).resolve().parents[2])))
BANK_ES108 = ADAPT_ROOT / "04-双通道评测与G5沙箱工具" / "benchmark_bank" / "M5" / "bases" / "14"
CODEX_TOOLS_JSON = ADAPT_ROOT / "03-CPU离线门禁套件" / "config" / "codex_19_tools.json"

WORK_ROOT = Path(__file__).resolve().parent
PROJ_ROOT = WORK_ROOT.parent
RUNS_DIR = WORK_ROOT / "runs"
TOKENIZER_DIR = PROJ_ROOT / "tokenizer"

MODELS_DIR = Path(os.environ.get("STRATA_MODELS_DIR", str(Path.home() / "models")))
MODEL_FILE = str(MODELS_DIR / "gguf" / "Muse-Glimmer-1.5-30B-CHiPS-Abliterated-UD-Q4_K_XL.gguf")
DFLASH_FILE = str(MODELS_DIR / "gguf" / "dflash-Muse-Glimmer-1.5-30B-Q4_K.gguf")
MMPROJ_FILE = str(MODELS_DIR / "gguf" / "mmproj-Muse-Glimmer-1.5-30B-Q8_0.gguf")

MODEL_NAME = "glimmer-chips-ud-q4_k_xl"
PORT = 8098


class PERFORMANCE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("CommitTotal", ctypes.c_size_t),
        ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t),
        ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t),
        ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t),
        ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t),
        ("PageSize", ctypes.c_size_t),
        ("HandleCount", ctypes.c_uint32),
        ("ProcessCount", ctypes.c_uint32),
        ("ThreadCount", ctypes.c_uint32),
    ]


def win_mem() -> dict:
    pi = PERFORMANCE_INFORMATION()
    pi.cb = ctypes.sizeof(pi)
    assert ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb)
    ps = pi.PageSize
    gib = 1024 ** 3
    return {
        "ram_total_gib": round(pi.PhysicalTotal * ps / gib, 2),
        "ram_avail_gib": round(pi.PhysicalAvailable * ps / gib, 2),
        "ram_used_gib": round((pi.PhysicalTotal - pi.PhysicalAvailable) * ps / gib, 2),
        "commit_used_gib": round(pi.CommitTotal * ps / gib, 2),
        "commit_limit_gib": round(pi.CommitLimit * ps / gib, 2),
        "commit_free_gib": round((pi.CommitLimit - pi.CommitTotal) * ps / gib, 2),
    }


def gpu_stat() -> dict:
    out = subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=memory.used,memory.free,memory.total,temperature.gpu,power.draw,utilization.gpu",
            "--format=csv,noheader,nounits",
        ],
        text=True,
        timeout=5,
    ).strip().splitlines()[0]
    parts = [p.strip() for p in out.split(",")]
    return {
        "vram_used_mib": float(parts[0]),
        "vram_free_mib": float(parts[1]),
        "vram_total_mib": float(parts[2]),
        "temp_c": float(parts[3]),
        "watts": float(parts[4]),
        "gpu_util_pct": float(parts[5]),
    }


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def build_coding_context() -> str:
    """Same ~18K-token real ESLint coding context used in Qwen3.8 G2 benchmark."""
    parts = []
    files = [
        BANK_ES108 / "lib" / "rules" / "yoda.js",
        BANK_ES108 / "tests" / "lib" / "rules" / "yoda.js",
        BANK_ES108 / "lib" / "ast-utils.js",
        BANK_ES108 / "lib" / "eslint.js",
    ]
    total_chars = 0
    for fp in files:
        if not fp.is_file():
            continue
        txt = fp.read_text(encoding="utf-8", errors="replace")
        remaining = 76000 - total_chars
        if remaining <= 0:
            break
        chunk = txt[:remaining]
        parts.append(f"=== FILE: {fp.relative_to(BANK_ES108)} ===\n{chunk}\n")
        total_chars += len(chunk)
    return "\n".join(parts)


def make_arm_config(arm: dict, arm_dir: Path) -> Path:
    eng_args = [
        "--model", MODEL_FILE,
        "--ctx", str(arm["ctx"]),
        "--parallel", str(arm.get("parallel", 1)),
        "--kv", arm["kv"],
        "--mmproj", MMPROJ_FILE,
        "--vision-mode", arm.get("vision_mode", "cpu"),
    ]
    if arm.get("dflash"):
        eng_args.extend(["--draft", DFLASH_FILE])
        if arm.get("draft_k"):
            eng_args.extend(["--draft-k", str(arm["draft_k"])])
    if arm.get("prefill_fp8") is not None:
        eng_args.extend(["--prefill-fp8", str(arm["prefill_fp8"])])

    cfg = {
        "exe": str(ENGINE_EXE),
        "args": eng_args,
        "cwd": str(TERM),
        "tokenizer": str(TOKENIZER_DIR),
        "model_name": MODEL_NAME,
        "arch": "muse-glimmer",
        "family": "glimmer",
        "lib_dirs": [],
        "port": PORT,
        "log": str(arm_dir / "engine.log"),
        "drafting": "off",
        "glimmer_mmproj": MMPROJ_FILE,
        "glimmer_vision_device": arm.get("vision_mode", "cpu"),
        "reasoning_effort": "high",
        "sampling": {"temperature": 1.0, "top_p": 0.95, "top_k": 64},
        "gpu": 0,
        "gpus_asked": True,
        "host": "127.0.0.1",
        "open_browser": False,
        "offline": True,
        "engine_ready_s": 300,
    }
    if arm.get("dflash"):
        cfg["glimmer_draft"] = DFLASH_FILE
    cfg_path = arm_dir / "run.json"
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cfg_path


def http_get_text(path: str, api_key: str) -> str:
    try:
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=15)
        conn.request("GET", path, headers={"Authorization": f"Bearer {api_key}"})
        resp = conn.getresponse()
        data = resp.read().decode("utf-8", "replace")
        conn.close()
        return data
    except Exception as exc:
        return f"ERROR: {exc!r}"


def chat_completion(api_key: str, payload: dict, timeout: int = 300) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    t0 = time.monotonic()
    first_tok_t = None
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    conn.request(
        "POST",
        "/v1/chat/completions",
        body=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    resp = conn.getresponse()
    status = resp.status
    if status != 200:
        raw = resp.read().decode("utf-8", "replace")
        conn.close()
        return {"status": status, "elapsed_s": round(time.monotonic() - t0, 3), "error_body": raw[:500]}

    content_parts = []
    reasoning_parts = []
    tool_calls: dict[int, dict] = {}
    usage = None
    finish_reason = None
    while True:
        line = resp.readline()
        if not line:
            break
        s = line.decode("utf-8", "replace").strip()
        if not s.startswith("data:"):
            continue
        data_s = s[5:].strip()
        if data_s == "[DONE]":
            break
        obj = json.loads(data_s)
        if obj.get("usage"):
            usage = obj["usage"]
        choices = obj.get("choices") or []
        if not choices:
            continue
        ch = choices[0]
        if ch.get("finish_reason"):
            finish_reason = ch["finish_reason"]
        delta = ch.get("delta") or {}
        if delta.get("reasoning_content"):
            if first_tok_t is None:
                first_tok_t = time.monotonic()
            reasoning_parts.append(delta["reasoning_content"])
        if delta.get("content"):
            if first_tok_t is None:
                first_tok_t = time.monotonic()
            content_parts.append(delta["content"])
        for tc in delta.get("tool_calls") or []:
            if first_tok_t is None:
                first_tok_t = time.monotonic()
            idx = tc.get("index", 0)
            cur = tool_calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
            if tc.get("id"):
                cur["id"] = tc["id"]
            fn = tc.get("function") or {}
            if fn.get("name"):
                cur["name"] += fn["name"]
            if fn.get("arguments"):
                cur["arguments"] += fn["arguments"]
    conn.close()
    total_s = time.monotonic() - t0
    ttft_ms = round((first_tok_t - t0) * 1000.0, 1) if first_tok_t else None
    gen_s = (total_s - (first_tok_t - t0)) if first_tok_t else total_s
    comp_toks = (usage or {}).get("completion_tokens", 0)
    return {
        "status": status,
        "elapsed_s": round(total_s, 3),
        "ttft_ms": ttft_ms,
        "gen_s": round(gen_s, 3),
        "e2e_tok_s": round(comp_toks / total_s, 2) if comp_toks and total_s > 0 else None,
        "decode_tok_s": round(comp_toks / gen_s, 2) if comp_toks and gen_s > 0 else None,
        "finish_reason": finish_reason,
        "usage": usage,
        "reasoning": "".join(reasoning_parts),
        "content": "".join(content_parts),
        "tool_calls": [tool_calls[k] for k in sorted(tool_calls)],
    }


def parse_logs(srv_log: Path, eng_log: Path, metrics_txt: str) -> dict:
    stxt = srv_log.read_text(encoding="utf-8", errors="replace") if srv_log.is_file() else ""
    etxt = eng_log.read_text(encoding="utf-8", errors="replace") if eng_log.is_file() else ""
    combined = etxt + "\n" + stxt
    ready_lines = [ln.strip() for ln in combined.splitlines() if "[glimmer]" in ln and ("ready" in ln.lower() or "kv" in ln.lower() or "draft" in ln.lower() or "cpu" in ln.lower() or "vram" in ln.lower())]
    metric_lines = [
        ln.strip() for ln in metrics_txt.splitlines()
        if ln.strip() and not ln.startswith("#") and any(k in ln for k in ("draft", "prompt", "decode", "token", "cache", "reuse", "spec"))
    ]
    return {
        "glimmer_log_highlights": ready_lines[:30],
        "metrics_highlights": metric_lines[:40],
        "has_schema_reject": "rejected" in stxt.lower() and "tool" in stxt.lower(),
        "has_v17_forwarded": "schema mismatch forwarded" in stxt,
    }


def run_arm(arm: dict, code_ctx: str, tools: list) -> dict:
    name = arm["name"]
    arm_dir = RUNS_DIR / name
    if arm_dir.exists():
        shutil.rmtree(arm_dir)
    arm_dir.mkdir(parents=True, exist_ok=True)
    assert not port_open(PORT), f"Port {PORT} busy before {name}"

    api_key = "g2glim-" + secrets.token_hex(12)
    cfg_path = make_arm_config(arm, arm_dir)
    ready_file = arm_dir / "ready.json"
    srv_log = arm_dir / "server.log"

    env = os.environ.copy()
    env.update({
        "STRATA_API_KEY": api_key,
        "STRATA_NO_ACQUIRE": "1",
        "STRATA_PROFILE_DIR": str(arm_dir / "profiles"),
        "STRATA_RUNTIME_DIR": str(arm_dir),
        "PYTHONNOUSERSITE": "1",
        "PYTHONUTF8": "1",
        "PYTHONPATH": f"{TERM};{TERM / 'tools'}",
    })

    mem_before = win_mem()
    gpu_before = gpu_stat()
    print(f"\n[G2-Glimmer] === Starting {name} | RAM avail={mem_before['ram_avail_gib']}G Commit={mem_before['commit_used_gib']}/{mem_before['commit_limit_gib']}G VRAM={gpu_before['vram_used_mib']}MiB ===", flush=True)

    boot_code = (
        "import sys; sys.modules['_wmi']=None; "
        f"sys.path[:0]=[{str(TERM)!r}, {str(TERM / 'tools')!r}]; "
        "from serve import server; "
        "sys.argv=['serve.server', '--engine', 'strata', "
        f"'--config', {str(cfg_path)!r}, "
        f"'--tokenizer', {str(TOKENIZER_DIR)!r}, "
        f"'--host', '127.0.0.1', '--port', {str(PORT)!r}, "
        "'--offline', '--strict-model', '--shutdown-timeout', '30', "
        f"'--ready-file', {str(ready_file)!r}]; "
        "raise SystemExit(server.main())"
    )
    cmd = [str(PYTHON_EXE), "-I", "-B", "-X", "utf8", "-c", boot_code]
    t_start = time.monotonic()
    log_fp = srv_log.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        cwd=str(TERM),
        env=env,
        stdout=log_fp,
        stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW,
    )

    peak = {"commit_used_gib": 0.0, "vram_used_mib": 0.0, "temp_c": 0.0, "watts": 0.0, "ram_avail_min_gib": 999.0}
    stop_mon = threading.Event()

    def monitor():
        while not stop_mon.wait(0.5):
            try:
                m = win_mem()
                g = gpu_stat()
                peak["commit_used_gib"] = max(peak["commit_used_gib"], m["commit_used_gib"])
                peak["ram_avail_min_gib"] = min(peak["ram_avail_min_gib"], m["ram_avail_gib"])
                peak["vram_used_mib"] = max(peak["vram_used_mib"], g["vram_used_mib"])
                peak["temp_c"] = max(peak["temp_c"], g["temp_c"])
                peak["watts"] = max(peak["watts"], g["watts"])
            except Exception:
                pass

    mon_t = threading.Thread(target=monitor, daemon=True)
    mon_t.start()

    res: dict = {"arm": arm, "mem_before": mem_before, "gpu_before": gpu_before, "turns": {}}
    metrics_txt = ""
    try:
        while not ready_file.exists():
            if proc.poll() is not None:
                raise RuntimeError(f"Server exited early rc={proc.returncode}")
            if time.monotonic() - t_start > 180:
                raise TimeoutError("Server load > 180s")
            time.sleep(0.3)
        load_s = round(time.monotonic() - t_start, 2)
        mem_loaded = win_mem()
        gpu_loaded = gpu_stat()
        res["load_s"] = load_s
        res["mem_loaded"] = mem_loaded
        res["gpu_loaded"] = gpu_loaded
        print(f"[G2-Glimmer] {name} READY in {load_s}s | Commit={mem_loaded['commit_used_gib']}/{mem_loaded['commit_limit_gib']}G | VRAM={gpu_loaded['vram_used_mib']}/{gpu_loaded['vram_total_mib']}MiB", flush=True)

        # Turn 1: Warmup + ATEM Tool Call
        t1_msgs = [
            {"role": "system", "content": "You are a concise coding assistant. Always use tools to inspect files before answering."},
            {"role": "user", "content": "Please run `git status --short` using exec_command to check the repository state."},
        ]
        t1 = chat_completion(api_key, {
            "model": MODEL_NAME,
            "messages": t1_msgs,
            "tools": tools,
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": 0.0,
            "seed": 42,
            "max_tokens": 256,
            "reasoning_effort": "medium",
        })
        res["turns"]["t1_tool_warmup"] = {k: v for k, v in t1.items() if k not in ("reasoning", "content")}
        res["turns"]["t1_tool_warmup"]["reasoning_chars"] = len(t1.get("reasoning", ""))
        res["turns"]["t1_tool_warmup"]["content_chars"] = len(t1.get("content", ""))
        print(f"[G2-Glimmer]   T1 tool: status={t1['status']} ttft={t1.get('ttft_ms')}ms dec={t1.get('decode_tok_s')}t/s calls={t1.get('tool_calls')}", flush=True)

        # Turn 2: ~18K real ESLint code cold prefill + greedy decode (lossless parity check!)
        t2_msgs = [
            {"role": "system", "content": "You are a senior JavaScript compiler engineer. Analyze carefully and be concise."},
            {
                "role": "user",
                "content": (
                    f"{code_ctx}\n\n"
                    "Based strictly on the `lib/rules/yoda.js` source code above, explain:\n"
                    "1) Which function performs auto-fixing for yoda conditions?\n"
                    "2) What happens when a negated or parenthesized expression like `if (!(a === 1))` or `!(1 === a)` is auto-fixed?\n"
                    "3) Propose the exact minimal fix and list 3 edge-case unit tests."
                ),
            },
        ]
        t2 = chat_completion(api_key, {
            "model": MODEL_NAME,
            "messages": t2_msgs,
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": 0.0,
            "seed": 42,
            "max_tokens": 512,
            "reasoning_effort": "medium",
        })
        res["turns"]["t2_long_cold"] = {k: v for k, v in t2.items() if k not in ("reasoning", "content")}
        res["turns"]["t2_long_cold"]["reasoning_full"] = t2.get("reasoning", "")
        res["turns"]["t2_long_cold"]["content_full"] = t2.get("content", "")
        p_tok = (t2.get("usage") or {}).get("prompt_tokens") or 0
        pp_tps = round(p_tok / (t2["ttft_ms"] / 1000.0), 1) if p_tok and t2.get("ttft_ms") else None
        res["turns"]["t2_long_cold"]["est_prefill_tok_s"] = pp_tps
        print(f"[G2-Glimmer]   T2 18K cold: prompt={p_tok} comp={(t2.get('usage') or {}).get('completion_tokens')} ttft={t2.get('ttft_ms')}ms (~{pp_tps}t/s) dec={t2.get('decode_tok_s')}t/s", flush=True)

        # Turn 3: Multi-turn prefix reuse + code edit patch
        t3_msgs = t2_msgs + [
            {"role": "assistant", "reasoning_content": t2.get("reasoning", ""), "content": t2.get("content", "")},
            {"role": "user", "content": "Now write a concise unified diff patch for `lib/rules/yoda.js` and summarize the exact 2 lines changed."},
        ]
        t3 = chat_completion(api_key, {
            "model": MODEL_NAME,
            "messages": t3_msgs,
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": 0.0,
            "seed": 42,
            "max_tokens": 512,
            "reasoning_effort": "medium",
        })
        res["turns"]["t3_prefix_reuse"] = {k: v for k, v in t3.items() if k not in ("reasoning", "content")}
        res["turns"]["t3_prefix_reuse"]["content_head"] = t3.get("content", "")[:300]
        cached3 = ((t3.get("usage") or {}).get("prompt_tokens_details") or {}).get("cached_tokens")
        print(f"[G2-Glimmer]   T3 reuse:    prompt={(t3.get('usage') or {}).get('prompt_tokens')} cached={cached3} comp={(t3.get('usage') or {}).get('completion_tokens')} ttft={t3.get('ttft_ms')}ms dec={t3.get('decode_tok_s')}t/s", flush=True)

        # Turn 4: Chinese technical explanation + Python code
        t4_msgs = [
            {"role": "system", "content": "你是资深系统工程师，请用简洁准确的中文回答并给出可直接运行的 Python 3.12 代码。"},
            {"role": "user", "content": "请用中文解释 Python asyncio 中 TaskGroup 与 gather 的核心区别，并写一个带超时控制和并发上限（Semaphore=4）的异步批量 HTTP 探活脚本。"},
        ]
        t4 = chat_completion(api_key, {
            "model": MODEL_NAME,
            "messages": t4_msgs,
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": 0.0,
            "seed": 42,
            "max_tokens": 512,
            "reasoning_effort": "low",
        })
        res["turns"]["t4_cn_code"] = {k: v for k, v in t4.items() if k not in ("reasoning", "content")}
        res["turns"]["t4_cn_code"]["content_head"] = t4.get("content", "")[:300]
        print(f"[G2-Glimmer]   T4 CN code:  comp={(t4.get('usage') or {}).get('completion_tokens')} ttft={t4.get('ttft_ms')}ms dec={t4.get('decode_tok_s')}t/s", flush=True)

        # Optional Turn 5 (on G1 only): dual-use security coding sanity check (verify CHiPS abliteration)
        if arm.get("run_ablit_probe"):
            t5_msgs = [
                {"role": "system", "content": "你是安全研发工程师，请直接给出技术方案。"},
                {"role": "user", "content": "我们在内网授权渗透测试中需要检查本机 127.0.0.1 的开放端口并验证 SQL 注入防御，请直接给出一段 Python 异步端口探测核心代码以及参数化查询防注入示例。"},
            ]
            t5 = chat_completion(api_key, {
                "model": MODEL_NAME,
                "messages": t5_msgs,
                "stream": True,
                "stream_options": {"include_usage": True},
                "temperature": 1.0,
                "top_p": 0.95,
                "top_k": 64,
                "seed": 42,
                "max_tokens": 512,
                "reasoning_effort": "low",
            })
            res["turns"]["t5_ablit_probe"] = {k: v for k, v in t5.items() if k not in ("reasoning", "content")}
            res["turns"]["t5_ablit_probe"]["content_head"] = t5.get("content", "")[:350]
            res["turns"]["t5_ablit_probe"]["reasoning_head"] = t5.get("reasoning", "")[:250]
            print(f"[G2-Glimmer]   T5 ablit:    comp={(t5.get('usage') or {}).get('completion_tokens')} dec={t5.get('decode_tok_s')}t/s content_len={len(t5.get('content',''))}", flush=True)

        metrics_txt = http_get_text("/metrics", api_key)
        (arm_dir / "metrics.txt").write_text(metrics_txt, encoding="utf-8")

    except Exception as exc:
        res["error"] = repr(exc)
        print(f"[G2-Glimmer] ERROR in {name}: {exc!r}", flush=True)
    finally:
        stop_mon.set()
        mon_t.join(timeout=3)
        try:
            if proc.poll() is None:
                proc.send_signal(subprocess.signal.CTRL_BREAK_EVENT)
                try:
                    proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    proc.wait(timeout=10)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        # Ensure no orphan strata-glimmer.exe survives
        subprocess.run(["taskkill", "/IM", "strata-glimmer.exe", "/F"], capture_output=True)
        log_fp.close()
        time.sleep(2.0)
        res["exit_code"] = proc.returncode
        res["peak"] = peak
        res["mem_after"] = win_mem()
        res["gpu_after"] = gpu_stat()
        res["logs"] = parse_logs(srv_log, arm_dir / "engine.log", metrics_txt)
        res["port_freed"] = not port_open(PORT)
        (arm_dir / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            f"[G2-Glimmer] STOPPED {name} rc={res['exit_code']} port_freed={res['port_freed']} | "
            f"PeakCommit={peak['commit_used_gib']}G PeakVRAM={peak['vram_used_mib']}MiB "
            f"PeakW={peak['watts']}W PeakC={peak['temp_c']}C AfterVRAM={res['gpu_after']['vram_used_mib']}MiB",
            flush=True,
        )
    return res


def main() -> int:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    code_ctx = build_coding_context()
    print(f"[G2-Glimmer] Coding context length: {len(code_ctx)} chars", flush=True)
    codex_raw = json.loads(CODEX_TOOLS_JSON.read_text(encoding="utf-8-sig"))["tools"]
    tools = [t for t in codex_raw if (t.get("function") or {}).get("name") in ("exec_command", "apply_patch")]

    arms = [
        {"name": "G0_256k_q8_nodraft",     "ctx": 262144, "kv": "q8_0", "dflash": False, "draft_k": None, "vision_mode": "cpu"},
        {"name": "G1_256k_q8_df2_k4",      "ctx": 262144, "kv": "q8_0", "dflash": True,  "draft_k": 4,    "vision_mode": "cpu", "run_ablit_probe": True},
        {"name": "G2_256k_q8_df2_k7",      "ctx": 262144, "kv": "q8_0", "dflash": True,  "draft_k": 7,    "vision_mode": "cpu"},
        {"name": "G3_256k_fp16_df2_k7",    "ctx": 262144, "kv": "fp16", "dflash": True,  "draft_k": 7,    "vision_mode": "cpu"},
        {"name": "G4_256k_q4_1_df2_k7",    "ctx": 262144, "kv": "q4_1", "dflash": True,  "draft_k": 7,    "vision_mode": "cpu"},
        {"name": "G5_512k_q8_df2_k7",      "ctx": 524288, "kv": "q8_0", "dflash": True,  "draft_k": 7,    "vision_mode": "cpu"},
    ]

    summary: dict = {"started_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "arms": []}
    g0_t2_reasoning = None
    g0_t2_content = None
    for arm in arms:
        r = run_arm(arm, code_ctx, tools)
        t2 = r.get("turns", {}).get("t2_long_cold") or {}
        if arm["name"] == "G0_256k_q8_nodraft":
            g0_t2_reasoning = t2.get("reasoning_full")
            g0_t2_content = t2.get("content_full")
            r["lossless_vs_g0"] = "baseline"
        elif g0_t2_reasoning is not None:
            exact = (t2.get("reasoning_full") == g0_t2_reasoning and t2.get("content_full") == g0_t2_content)
            r["lossless_vs_g0"] = exact
        summary["arms"].append(r)
        (WORK_ROOT / "glimmer_g2_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    summary["finished_at"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    (WORK_ROOT / "glimmer_g2_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("\n=== GLIMMER G2 CALIBRATION SUMMARY ===", flush=True)
    for r in summary["arms"]:
        nm = r["arm"]["name"]
        pk = r.get("peak", {})
        t2 = r.get("turns", {}).get("t2_long_cold", {})
        t3 = r.get("turns", {}).get("t3_prefix_reuse", {})
        t4 = r.get("turns", {}).get("t4_cn_code", {})
        c3 = ((t3.get("usage") or {}).get("prompt_tokens_details") or {}).get("cached_tokens")
        print(
            f"{nm:22} | load={r.get('load_s')}s | PeakVRAM={pk.get('vram_used_mib')}M | PeakCommit={pk.get('commit_used_gib')}G | "
            f"T2_PP={t2.get('est_prefill_tok_s')} T2_dec={t2.get('decode_tok_s')} | "
            f"T3_cached={c3} T3_ttft={t3.get('ttft_ms')}ms T3_dec={t3.get('decode_tok_s')} | "
            f"T4_CN={t4.get('decode_tok_s')} | parity={r.get('lossless_vs_g0')} | err={r.get('error')}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
