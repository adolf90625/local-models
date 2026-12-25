"""G2 4090 Hardware, DFlash2, KV, Context (128K vs 256K), and Commit Calibration for Qwen3.8 IQ3_S.
Runs each arm in an isolated Strata 0.1.93 + G1 V1.7 server process on port 8096 with real coding prompts."""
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
import tempfile
import threading
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.modules["_wmi"] = None

STRATA = Path(os.environ["LOCALAPPDATA"]) / "Strata"
TERM = STRATA / "terminal" / "0.1.93"
ENGINE_DIR = STRATA / "components" / "engine" / "0.1.93-windows-x86_64-cuda-cuda13"
ENGINE_EXE = ENGINE_DIR / "strata.exe"
VISION_EXE = ENGINE_DIR / "strata-vision.exe"
PYTHON_EXE = TERM / "python" / "python.exe"
EXPERT_PROFILE = TERM / "data" / "expert-profile.bin"

ADAPT_ROOT = Path(os.environ.get("ADAPT_ROOT", str(Path(__file__).resolve().parents[2])))
BANK_ES108 = ADAPT_ROOT / "04-双通道评测与G5沙箱工具" / "benchmark_bank" / "M5" / "bases" / "14"
CODEX_TOOLS_JSON = ADAPT_ROOT / "03-CPU离线门禁套件" / "config" / "codex_19_tools.json"

WORK_ROOT = Path(__file__).resolve().parent
RUNS_DIR = WORK_ROOT / "runs"
MODEL_NAME = "qwen3.8-flash-next-iq3_s"
PORT = 8096

MODELS_DIR = Path(os.environ.get("STRATA_MODELS_DIR", str(Path.home() / "models")))
PACKS_DIR = Path(os.environ.get("STRATA_PACKS_DIR", str(Path.home() / "packs")))
DFLASH2_DIR = Path(os.environ.get("STRATA_DFLASH2_DIR", str(Path.home() / "dflash2")))
PACK_DIR = str(PACKS_DIR / "iq3_s")
SHARD1 = str(MODELS_DIR / "IQ3_S_sc117" / "IQ3_S" / "Qwen3.8-Flash-Next-GSQ-RCO-abliterated-IQ3_S-00001-of-00002.gguf")
SHARD2 = str(MODELS_DIR / "IQ3_S_sc117" / "IQ3_S" / "Qwen3.8-Flash-Next-GSQ-RCO-abliterated-IQ3_S-00002-of-00002.gguf")
MMPROJ = str(MODELS_DIR / "mmproj-Qwen3.8-Flash-Next-BF16.gguf")
DFLASH2_SELQ4 = str(DFLASH2_DIR / "qwen3.8-flash-next-dflash2.q4_0-selq4.pack")
DFLASH2_VOCAB = str(DFLASH2_DIR / "draft_vocab.bin")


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


def win_mem():
    pi = PERFORMANCE_INFORMATION()
    pi.cb = ctypes.sizeof(pi)
    ok = ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb)
    assert ok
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


def gpu_stat():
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
    """Gather ~22K tokens (~72K chars) of real JS code from benchmark_bank/M5/bases/14 (ESLint)."""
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
        "--pack", PACK_DIR,
        "--native", SHARD1,
        "--ple-gguf", SHARD2,
        "--expert-profile", str(EXPERT_PROFILE),
        "--expert-cache", "auto",
        "--prefill", "auto",
        "--max-context", str(arm["max_context"]),
        "--kv", arm["kv"],
        "--kv-resident", str(arm["kv_resident"]),
        "--vision",
        "--prompt-cache-spread",
    ]
    if arm["conv_cache_mib"] is not None:
        eng_args.extend(["--conversation-cache-mib", str(arm["conv_cache_mib"])])
    if arm["draft"] == "dflash2_selq4":
        eng_args.extend([
            "--draft", "dflash2",
            "--draft-model", DFLASH2_SELQ4,
            "--draft-fallback", "none",
            "--mtp-draft-vocab", DFLASH2_VOCAB,
            "--spec", str(arm["spec"]),
            "--draft-conf", str(arm["draft_conf"]),
        ])
    else:
        eng_args.extend(["--spec", str(arm["spec"])])

    cfg = {
        "exe": str(ENGINE_EXE),
        "args": eng_args,
        "cwd": str(TERM),
        "tokenizer": PACK_DIR + r"\tokenizer",
        "model_name": MODEL_NAME,
        "lib_dirs": [],
        "port": PORT,
        "log": str(arm_dir / "engine.log"),
        "vision": {
            "exe": str(VISION_EXE),
            "mmproj": MMPROJ,
            "model": SHARD1,
            "gpu": False,
            "max_tokens": 300,
            "threads": 8,
        },
        "gpu": 0,
        "gpus_asked": True,
        "host": "127.0.0.1",
        "mtp": False,
        "drafting": "off" if arm["draft"] == "off" else "dflash2",
        "engine_ready_s": 600,
        "open_browser": False,
        "offline": True,
        "reasoning_effort": "high",
        "parallel": 1,
        "tool_call_recovery": True,
    }
    cfg_path = arm_dir / "run.json"
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cfg_path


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
    if not payload.get("stream"):
        raw = resp.read().decode("utf-8", "replace")
        conn.close()
        return {"status": status, "elapsed_s": round(time.monotonic() - t0, 3), "data": json.loads(raw) if status == 200 else raw}

    content_parts = []
    reasoning_parts = []
    tool_calls = {}
    usage = None
    finish_reason = None
    chunks = 0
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
            chunks += 1
        if delta.get("content"):
            if first_tok_t is None:
                first_tok_t = time.monotonic()
            content_parts.append(delta["content"])
            chunks += 1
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


def parse_engine_log(log_path: Path) -> dict:
    txt = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    out = {"prompt_lines": [], "hit_rates": [], "kv_stream": [], "draft_accept": [], "conv_cache_lines": []}
    m = re.search(r"expert cache (\d+) slots, ([0-9.]+) GiB of VRAM", txt)
    if m:
        out["expert_slots"] = int(m.group(1))
        out["expert_vram_gib"] = float(m.group(2))
    m = re.search(r"KV streaming: (\d+) of (\d+) cells per QSA layer in VRAM, the K/V in ([0-9.]+) GiB of pinned RAM", txt)
    if m:
        out["kv_vram_cells"] = int(m.group(1))
        out["kv_total_cells"] = int(m.group(2))
        out["kv_pinned_ram_gib"] = float(m.group(3))
    m = re.search(r"Windows commit: ([0-9.]+) GiB left of a ([0-9.]+) GiB limit", txt)
    if m:
        out["engine_commit_left_gib"] = float(m.group(1))
        out["engine_commit_limit_gib"] = float(m.group(2))
    m = re.search(r"(\d+) MiB of VRAM free with everything loaded", txt)
    if m:
        out["vram_free_loaded_mib"] = int(m.group(1))
    m = re.search(r"DFlash2 drafter on \(([^)]+)\)", txt)
    if m:
        out["dflash2_on"] = m.group(1)
    m = re.search(r"loaded ([0-9.]+) GiB at ([0-9.]+) GiB/s", txt)
    if m:
        out["arena_gib"] = float(m.group(1))
        out["arena_load_gibs"] = float(m.group(2))
    for ln in txt.splitlines():
        if "strata serve: prompt " in ln:
            out["prompt_lines"].append(ln.split("strata serve: ", 1)[1])
        elif "decode expert cache hit rate:" in ln:
            out["hit_rates"].append(ln.split("strata serve: ", 1)[1])
        elif "KV streaming:" in ln and "block reads hit VRAM" in ln:
            out["kv_stream"].append(ln.split("strata serve: ", 1)[1])
        elif "conversation cache:" in ln:
            out["conv_cache_lines"].append(ln.split("strata serve: ", 1)[1])
    return out


def run_arm(arm: dict, code_ctx: str, tools: list) -> dict:
    name = arm["name"]
    arm_dir = RUNS_DIR / name
    if arm_dir.exists():
        shutil.rmtree(arm_dir)
    arm_dir.mkdir(parents=True, exist_ok=True)
    assert not port_open(PORT), f"Port {PORT} busy before {name}"

    api_key = "g2-" + secrets.token_hex(12)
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
    print(f"\n[G2] === Starting {name} | RAM avail={mem_before['ram_avail_gib']}G Commit={mem_before['commit_used_gib']}/{mem_before['commit_limit_gib']}G VRAM={gpu_before['vram_used_mib']}MiB ===", flush=True)

    boot_code = (
        "import sys; sys.modules['_wmi']=None; "
        f"sys.path[:0]=[{str(TERM)!r}, {str(TERM / 'tools')!r}]; "
        "from serve import server; "
        "sys.argv=['serve.server', '--engine', 'strata', "
        f"'--config', {str(cfg_path)!r}, "
        f"'--tokenizer', {str(PACK_DIR + r'\\tokenizer')!r}, "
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
        while not stop_mon.wait(1.0):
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

    res = {"arm": arm, "mem_before": mem_before, "gpu_before": gpu_before, "turns": {}}
    try:
        while not ready_file.exists():
            if proc.poll() is not None:
                raise RuntimeError(f"Server exited early rc={proc.returncode}")
            if time.monotonic() - t_start > 240:
                raise TimeoutError("Server load > 240s")
            time.sleep(0.5)
        load_s = round(time.monotonic() - t_start, 2)
        mem_loaded = win_mem()
        gpu_loaded = gpu_stat()
        res["load_s"] = load_s
        res["mem_loaded"] = mem_loaded
        res["gpu_loaded"] = gpu_loaded
        print(f"[G2] {name} READY in {load_s}s | Commit={mem_loaded['commit_used_gib']}/{mem_loaded['commit_limit_gib']}G (free {mem_loaded['commit_free_gib']}G) | VRAM={gpu_loaded['vram_used_mib']}MiB", flush=True)

        # Turn 1: Warmup + Tool Call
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
        print(f"[G2]   T1 tool warmup: status={t1['status']} ttft={t1.get('ttft_ms')}ms decode={t1.get('decode_tok_s')} tok/s calls={t1.get('tool_calls')}", flush=True)

        # Turn 2: ~16K-20K real ESLint code prefill + deep bug analysis (greedy)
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
        res["turns"]["t2_long_cold"]["reasoning_head"] = t2.get("reasoning", "")[:240]
        res["turns"]["t2_long_cold"]["content_head"] = t2.get("content", "")[:240]
        print(f"[G2]   T2 long cold: prompt={(t2.get('usage') or {}).get('prompt_tokens')} comp={(t2.get('usage') or {}).get('completion_tokens')} ttft={t2.get('ttft_ms')}ms decode={t2.get('decode_tok_s')} tok/s", flush=True)

        # Turn 3: Multi-turn prefix reuse (append assistant reply + follow-up)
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
            "max_tokens": 384,
            "reasoning_effort": "medium",
        })
        res["turns"]["t3_prefix_reuse"] = {k: v for k, v in t3.items() if k not in ("reasoning", "content")}
        res["turns"]["t3_prefix_reuse"]["content_head"] = t3.get("content", "")[:240]
        print(f"[G2]   T3 reuse:     prompt={(t3.get('usage') or {}).get('prompt_tokens')} comp={(t3.get('usage') or {}).get('completion_tokens')} ttft={t3.get('ttft_ms')}ms decode={t3.get('decode_tok_s')} tok/s", flush=True)

    except Exception as exc:
        res["error"] = repr(exc)
        print(f"[G2] ERROR in {name}: {exc!r}", flush=True)
    finally:
        stop_mon.set()
        mon_t.join(timeout=3)
        # Clean shutdown via CTRL_BREAK_EVENT first
        try:
            if proc.poll() is None:
                proc.send_signal(subprocess.signal.CTRL_BREAK_EVENT)
                try:
                    proc.wait(timeout=25)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    proc.wait(timeout=10)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        log_fp.close()
        time.sleep(2.0)
        res["exit_code"] = proc.returncode
        res["peak"] = peak
        res["mem_after"] = win_mem()
        res["gpu_after"] = gpu_stat()
        res["engine_log"] = parse_engine_log(arm_dir / "engine.log")
        res["port_freed"] = not port_open(PORT)
        (arm_dir / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            f"[G2] STOPPED {name} rc={res['exit_code']} port_freed={res['port_freed']} | "
            f"PeakCommit={peak['commit_used_gib']}G PeakVRAM={peak['vram_used_mib']}MiB "
            f"Slots={res['engine_log'].get('expert_slots')} AfterCommit={res['mem_after']['commit_used_gib']}G",
            flush=True,
        )
    return res


def main():
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    code_ctx = build_coding_context()
    print(f"[G2] Coding context length: {len(code_ctx)} chars", flush=True)
    codex_raw = json.loads(CODEX_TOOLS_JSON.read_text(encoding="utf-8-sig"))["tools"]
    tools = [t for t in codex_raw if (t.get("function") or {}).get("name") in ("exec_command", "apply_patch")]

    arms = [
        {"name": "A0_cur_128k_fp16_r32k_off_defcache", "max_context": 131072, "kv": "fp16", "kv_resident": 32768, "conv_cache_mib": None, "draft": "off", "spec": 4, "draft_conf": None},
        {"name": "A1_256k_fp16_r20k_off_c0",           "max_context": 262144, "kv": "fp16", "kv_resident": 20480, "conv_cache_mib": 0,    "draft": "off", "spec": 4, "draft_conf": None},
        {"name": "A2_256k_fp16_r20k_df2selq4_c07",     "max_context": 262144, "kv": "fp16", "kv_resident": 20480, "conv_cache_mib": 0,    "draft": "dflash2_selq4", "spec": 6, "draft_conf": 0.7},
        {"name": "A3_256k_fp16_r20k_df2selq4_c05",     "max_context": 262144, "kv": "fp16", "kv_resident": 20480, "conv_cache_mib": 0,    "draft": "dflash2_selq4", "spec": 6, "draft_conf": 0.5},
        {"name": "A4_256k_int8_r20k_df2selq4_c07",     "max_context": 262144, "kv": "int8", "kv_resident": 20480, "conv_cache_mib": 0,    "draft": "dflash2_selq4", "spec": 6, "draft_conf": 0.7},
        {"name": "A5_256k_k8v4_r20k_df2selq4_c07",     "max_context": 262144, "kv": "k8v4", "kv_resident": 20480, "conv_cache_mib": 0,    "draft": "dflash2_selq4", "spec": 6, "draft_conf": 0.7},
    ]

    summary = {"started_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "arms": []}
    for arm in arms:
        r = run_arm(arm, code_ctx, tools)
        summary["arms"].append(r)
        (WORK_ROOT / "g2_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    summary["finished_at"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    (WORK_ROOT / "g2_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("\n=== G2 CALIBRATION SUMMARY ===", flush=True)
    for r in summary["arms"]:
        nm = r["arm"]["name"]
        el = r.get("engine_log") or {}
        t2 = r.get("turns", {}).get("t2_long_cold", {})
        t3 = r.get("turns", {}).get("t3_prefix_reuse", {})
        pk = r.get("peak", {})
        print(
            f"{nm:36} | load={r.get('load_s')}s | slots={el.get('expert_slots')} | kvRAM={el.get('kv_pinned_ram_gib')}G | "
            f"PeakCommit={pk.get('commit_used_gib')}G | PeakVRAM={pk.get('vram_used_mib')}M | "
            f"T2_ttft={t2.get('ttft_ms')}ms T2_dec={t2.get('decode_tok_s')}t/s | "
            f"T3_ttft={t3.get('ttft_ms')}ms T3_dec={t3.get('decode_tok_s')}t/s | err={r.get('error')}",
            flush=True,
        )


if __name__ == "__main__":
    main()
