"""Glimmer 1.5 30B G3 & T1 Orchestrator (high vs xhigh):
Prepares isolated QJ-* worktrees in iso_root, drives agent entry with stall watchdog,
watches Codex Desktop chat entry, audits %TEMP% boundary hygiene, archives submitted trees,
and runs G5 V1.1 AppContainer frozen hidden unit-test grading."""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.modules["_wmi"] = None

ROOT = Path(__file__).resolve().parent
WORKSPACE = ROOT.parent
ISO_ROOT = WORKSPACE / "iso_root"
G5_WORK = WORKSPACE / "g5_work"

ADAPT_ROOT = Path(os.environ.get("ADAPT_ROOT", str(Path(__file__).resolve().parents[2])))
TOOL_ROOT = ADAPT_ROOT / "04-双通道评测与G5沙箱工具"
FROZEN_TESTS = TOOL_ROOT / "frozen_tests"
BANK = TOOL_ROOT / "benchmark_bank"
M2 = BANK / "M2"
M4 = BANK / "M4"
M5 = BANK / "M5"
CODEX_SESSIONS = Path.home() / ".codex" / "sessions"

PROVIDER_ID = "strata-glimmer-1-5-30b"
MODEL = "glimmer-chips-ud-q4_k_xl"
SLUG = f"{PROVIDER_ID}/{MODEL}"
MOCHA_CMD_BYTES = b'@node "%~dp0..\\mocha\\bin\\_mocha" %*\r\n'

# Exact same 4 tasks & 2 entries as Qwen4 & Qwen3.8 T1, comparing high (256) vs xhigh (512)
GROUPS = {
    "G3-agent": dict(stage="G3", entry="agent", task=0,  key="smoke", arm="high",  pair="G3"),
    "G3-chat":  dict(stage="G3", entry="chat",  task=0,  key="smoke", arm="high",  pair="G3"),
    "GL-001":   dict(stage="T1", entry="chat",  task=14, key="es108", arm="high",  pair="T01", dep="es"),
    "GL-002":   dict(stage="T1", entry="chat",  task=14, key="es108", arm="xhigh", pair="T01", dep="es"),
    "GL-003":   dict(stage="T1", entry="agent", task=12, key="es101", arm="high",  pair="T02", dep="es"),
    "GL-004":   dict(stage="T1", entry="agent", task=12, key="es101", arm="xhigh", pair="T02", dep="es"),
    "GL-005":   dict(stage="T1", entry="chat",  task=18, key="es134", arm="high",  pair="T06", dep="es"),
    "GL-006":   dict(stage="T1", entry="chat",  task=18, key="es134", arm="xhigh", pair="T06", dep="es"),
    "GL-007":   dict(stage="T1", entry="agent", task=6,  key="h5",    arm="high",  pair="T04", dep="h2"),
    "GL-008":   dict(stage="T1", entry="agent", task=6,  key="h5",    arm="xhigh", pair="T04", dep="h2"),
}


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def read_json(p: Path):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def write_json(p: Path, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)


def snapshot_temp_js() -> list[str]:
    tdir = Path(os.environ.get("TEMP", ""))
    if not tdir.is_dir():
        return []
    out = []
    for ext in ("*.js", "*.mjs", "*.cjs", "*.py"):
        for p in tdir.glob(ext):
            try:
                out.append(f"{p.name}:{p.stat().st_size}")
            except OSError:
                pass
    return sorted(out)


def get_codex_exe() -> str:
    out = subprocess.check_output(
        ["pwsh", "-NoProfile", "-Command",
         "(Get-AppxPackage -Name 'OpenAI.Codex' | Sort-Object Version -Descending | Select-Object -First 1).InstallLocation"],
        text=True, timeout=15,
    ).strip()
    exe = Path(out) / "app" / "resources" / "codex.exe"
    assert exe.is_file(), f"codex.exe not found at {exe}"
    return str(exe)


def catalog_effort_for(arm: str) -> str:
    """Resolve what effort string Codex CLI/spawn_agent accepts for Glimmer in magpie-desktop-models.json."""
    if arm != "xhigh":
        return arm
    try:
        cat = read_json(Path.home() / ".codex" / "magpie-desktop-models.json")
        m = next((x for x in cat.get("models", []) if x.get("slug") == SLUG), None)
        levels = [lv.get("effort") for lv in (m or {}).get("supported_reasoning_levels", [])]
        if "xhigh" in levels:
            return "xhigh"
        if "ultra" in levels:
            return "ultra"
    except Exception:
        pass
    return "xhigh"


def clean_git(repo: Path, *args) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL="NUL", GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    return subprocess.run(
        ["git", "-c", "core.autocrlf=false", "-c", "core.hooksPath=NUL", *args],
        env=env, cwd=repo, capture_output=True, check=True,
    ).stdout.decode("utf-8", "replace").strip()


def prepare(group_id: str):
    cfg = GROUPS[group_id]
    run_dir = ROOT / "runs" / group_id
    disp_file = run_dir / "dispatch.json"
    if disp_file.exists():
        d = read_json(disp_file)
        print(json.dumps(d, ensure_ascii=False, indent=2))
        return d

    ISO_ROOT.mkdir(parents=True, exist_ok=True)
    leftover = [x.name for x in ISO_ROOT.iterdir() if x.name.startswith("QJ-")]
    assert not leftover, f"Prior QJ-* dir still present in {ISO_ROOT}: {leftover}"

    tag = "QJ-" + secrets.token_hex(5)
    target = ISO_ROOT / tag
    assert not target.exists()
    run_dir.mkdir(parents=True, exist_ok=True)

    if cfg["task"] == 0:
        target.mkdir()
        nums = [secrets.randbelow(4000) + 10 for _ in range(6)]
        expected_sum = sum(nums)
        (target / "counts.json").write_text(json.dumps(nums), encoding="utf-8")
        (target / "sum.js").write_text("const a=require('./counts.json');console.log(a.reduce((n,x)=>n+x,0));\n", encoding="utf-8")
        prompt = f"请在 {target} 这个小项目中运行现有的 Node 汇总脚本，把计算结果单独写入 total.txt，然后用中文报告结果。"
        extra = {"expected_sum": expected_sum, "nums": nums}
    else:
        num = cfg["task"]
        catalog = read_json(M4 / ("public.json" if num < 11 else "fresh.json"))
        item = next(x for x in catalog if x["number"] == num)
        assert item["key"] == cfg["key"], f"Key mismatch: {item['key']} != {cfg['key']}"
        src = M5 / "bases" / f"{num:02d}"
        assert src.is_dir() and not (src / "node_modules").exists()
        dep = cfg["dep"]
        deps_src = M2 / "deps" / dep / "node_modules"
        shutil.copytree(src, target)
        shutil.copytree(deps_src, target / "node_modules")
        bin_dir = target / "node_modules" / ".bin"
        bin_dir.mkdir(exist_ok=True)
        (bin_dir / "mocha.cmd").write_bytes(MOCHA_CMD_BYTES)
        assert not clean_git(target, "status", "--short", "--untracked-files=all"), "Dirty freshly staged repo"
        hint = "node node_modules/mocha/bin/_mocha " + ("" if dep == "es" else "--require should ") + " ".join(item["public"])
        prompt = (
            f"请在 {target} 仓库里处理这个问题。{item['task']} "
            f"请自主完成修改并实际测试，简短中文说明改动文件、实测结果与未验证项。"
            f"已备好离线依赖，旧版公开定向测试可用 {hint}，旧预期可能与需求冲突。"
        )
        extra = {"public_tests": item["public"], "dep": dep}

    dispatch = {
        "group": group_id,
        **cfg,
        "codex_effort": catalog_effort_for(cfg["arm"]),
        "tag": tag,
        "repo": str(target),
        "created_at": now(),
        "temp_js_before": snapshot_temp_js(),
        "prompt": prompt,
        **extra,
    }
    write_json(disp_file, dispatch)
    print(json.dumps(dispatch, ensure_ascii=False, indent=2))
    return dispatch


def find_session_by_tag(tag: str, since_ts: float, expected_originator: str | None = None):
    candidates = []
    cutoff_day = (datetime.datetime.now() - datetime.timedelta(days=2)).strftime("%Y-%m-%d")
    for p in CODEX_SESSIONS.rglob("rollout-*.jsonl"):
        try:
            m_date = re.search(r"rollout-(\d{4}-\d{2}-\d{2})T", p.name)
            if m_date and m_date.group(1) < cutoff_day:
                continue
            raw = p.read_bytes()
            if tag.encode("utf-8") not in raw:
                continue
            lines = raw.decode("utf-8", "replace").splitlines()
            if not lines:
                continue
            head = json.loads(lines[0]).get("payload") or {}
            orig = head.get("originator")
            if expected_originator and orig != expected_originator:
                continue
            if any("M5_DISPATCH" in ln for ln in lines[:12]):
                continue
            tag_ts = 0.0
            for ln in lines:
                if tag in ln:
                    try:
                        ts_s = json.loads(ln).get("timestamp")
                        if ts_s:
                            tag_ts = max(tag_ts, datetime.datetime.fromisoformat(ts_s.replace("Z", "+00:00")).timestamp())
                    except Exception:
                        pass
            if tag_ts and tag_ts < since_ts - 5:
                continue
            candidates.append((tag_ts or p.stat().st_mtime, p, head))
        except Exception:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1], candidates[0][2]


def parse_rollout_summary(session_path: Path, tag: str | None = None):
    lines = session_path.read_text(encoding="utf-8", errors="replace").splitlines()
    head = json.loads(lines[0]).get("payload") or {}
    start_idx = 0
    if tag:
        for i, ln in enumerate(lines):
            if tag in ln:
                start_idx = i
                break
    terminal = None
    last_msg = ""
    events = []
    calls_by_id = {}
    tool_text_end = False
    temp_write_cmds = []
    for idx, ln in enumerate(lines[start_idx:], start=start_idx):
        try:
            obj = json.loads(ln)
        except ValueError:
            continue
        ts_str = obj.get("timestamp")
        try:
            ts_val = datetime.datetime.fromisoformat(ts_str.replace("Z", "+00:00")).timestamp() if ts_str else float(idx)
        except Exception:
            ts_val = float(idx)
        typ = obj.get("type")
        pay = obj.get("payload") or {}
        if typ == "response_item":
            pt = pay.get("type")
            if pt in ("function_call", "custom_tool_call"):
                cid = pay.get("call_id")
                name = pay.get("name", "")
                raw_args = pay.get("arguments") or pay.get("input") or ""
                calls_by_id[cid] = (ts_val, name, raw_args)
            elif pt in ("function_call_output", "custom_tool_call_output"):
                cid = pay.get("call_id")
                out_str = str(pay.get("output") or "")
                call_info = calls_by_id.get(cid)
                if call_info:
                    cts, cname, cargs = call_info
                    if cname == "apply_patch":
                        paths = re.findall(r"\*\*\* (?:Update|Add|Delete) File: ([^\r\n]+)", str(cargs))
                        for fp in paths or ["unknown.js"]:
                            events.append(dict(ts=ts_val, kind="write", path=fp.strip()))
                    elif cname in ("exec_command", "shell_command"):
                        cmd = str(cargs)
                        try:
                            parsed = json.loads(cmd)
                            cmd = parsed.get("cmd") or parsed.get("command") or cmd
                        except Exception:
                            pass
                        if re.search(r"(\$env:TEMP|%TEMP%|/tmp/|AppData\\Local\\Temp)", cmd, re.I) and re.search(r"(Set-Content|Out-File|writeFile|>)", cmd, re.I):
                            temp_write_cmds.append(cmd[:200])
                        if re.search(r"mocha|npm\s+test|node\s+.*test", cmd, re.I):
                            m_exit = re.search(r"(?:Process exited with code|Exit code:?)\s*(\d+)", out_str, re.I)
                            ec = int(m_exit.group(1)) if m_exit else (0 if re.search(r"\d+\s+passing", out_str, re.I) and not re.search(r"[1-9]\d*\s+failing", out_str, re.I) else 1)
                            mp = re.search(r"(\d+)\s+passing", out_str, re.I)
                            mf = re.search(r"(\d+)\s+failing", out_str, re.I)
                            ms = re.search(r"(\d+)\s+pending", out_str, re.I)
                            events.append(dict(
                                ts=ts_val, kind="test", cmd=cmd[:200], exit_code=ec,
                                passed=int(mp.group(1)) if mp else (1 if ec == 0 else 0),
                                failed=int(mf.group(1)) if mf else (0 if ec == 0 else 1),
                                skipped=int(ms.group(1)) if ms else 0,
                            ))
                        elif (re.search(r"Set-Content|Out-File|Add-Content|(?:^|[^2=<>'-])>{1,2}\s*(?!&1\b|\$null\b|NUL\b|/dev/null\b|['\"])[\w./\\-]+|python.*write|node\s+-e.*writeFile", cmd, re.I)
                              and not re.search(r"(?:Set-Content|Out-File|Add-Content|>{1,2})\s+['\"]?\$env:TEMP", cmd, re.I)):
                            events.append(dict(ts=ts_val, kind="write", path="shell_write.js"))
        elif typ == "event_msg":
            pt = pay.get("type")
            if pt in ("task_complete", "turn_aborted", "task_aborted"):
                terminal = pt
                if pay.get("last_agent_message"):
                    last_msg = str(pay.get("last_agent_message"))
    if any(tok in last_msg for tok in ("<tool_call>", "<function=", "<atem:function_calls>", "<atem:invoke")):
        tool_text_end = True
    return {
        "session_path": str(session_path),
        "thread_id": head.get("id"),
        "originator": head.get("originator"),
        "parent_thread_id": head.get("parent_thread_id") or ((((head.get("source") or {}).get("subagent") or {}).get("thread_spawn") or {}).get("parent_thread_id") if isinstance(head.get("source"), dict) else None),
        "cli_version": head.get("cli_version"),
        "terminal": terminal,
        "last_agent_message": last_msg,
        "tool_text_end": tool_text_end,
        "tool_calls_total": len(calls_by_id),
        "temp_write_cmds": temp_write_cmds,
        "trace_events": events,
    }


def run_agent(group_id: str, hard_cap_sec: int = 2400, stall_sec: int = 360):
    run_dir = ROOT / "runs" / group_id
    d = read_json(run_dir / "dispatch.json")
    assert d["entry"] == "agent", f"{group_id} is not an agent entry"
    svc_state = read_json(run_dir / "service" / "service_state.json")
    assert svc_state["status"] == "ready", f"Service not ready: {svc_state['status']}"

    effort_arg = d.get("codex_effort") or catalog_effort_for(d["arm"])
    prompt = (
        f"M5_DISPATCH 用户授权你仅负责一次子代理派发和等待。请核对模型清单并用原生 spawn_agent，"
        f"model 指定 {SLUG}，reasoning_effort 为 {effort_arg}，fork_context 为 false。"
        f"把最后一行按原文作为唯一 message，不加文字，不继承历史。"
        f"请勿自行解题、使用命令、查看文件或编辑，禁止重派、提醒、指导或中止。"
        f"持续等待同一子代理自行结束，等待超时继续等，结束后只返回子代理 ID 和状态。"
        f"若模型不可用或派发失败，仅报告原因。以下是委托。\n{d['prompt']}"
    )
    exe = get_codex_exe()
    opts = [
        exe, "exec", "--subagents", "--read-memories", "--skip-git-repo-check",
        "--model", "gpt-6.3-astra", "--effort", "low",
        "--sandbox", "danger-full-access", "-c", 'approval_policy="never"',
        "--cd", str(ISO_ROOT), "--json", "-",
    ]
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ("CODEX_THREAD_ID", "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
                                "CODEX_CI", "CODEX_SHELL", "CODEX_RUNNER", "CODEX_MANAGED_BY_NPM")}
    coord_log = run_dir / "coordinator.jsonl"
    hb_file = run_dir / "service" / "heartbeat.json"
    t0 = time.monotonic()
    started_epoch = time.time()
    proc = subprocess.Popen(
        opts, cwd=ISO_ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    proc.stdin.write(prompt.encode("utf-8"))
    proc.stdin.close()

    parent_thread = None
    stalled_reason = None
    warned_180 = False

    def reader():
        nonlocal parent_thread
        with coord_log.open("w", encoding="utf-8") as f:
            for raw in proc.stdout:
                line = raw.decode("utf-8", "replace")
                f.write(line)
                f.flush()
                try:
                    obj = json.loads(line)
                    if obj.get("type") == "thread.started":
                        parent_thread = obj.get("thread_id")
                        print(f"[GL-AGENT] {group_id} ({d['arm']}/{effort_arg}) parent_thread={parent_thread}", flush=True)
                except ValueError:
                    pass

    rt = threading.Thread(target=reader, daemon=True)
    rt.start()

    while proc.poll() is None:
        elapsed = time.monotonic() - t0
        if elapsed > hard_cap_sec:
            stalled_reason = f"hard_cap_{hard_cap_sec}s"
            print(f"[GL-WATCHDOG] {group_id} KILL: {stalled_reason}", flush=True)
            proc.terminate()
            break
        if hb_file.exists():
            try:
                hb = read_json(hb_file)
                if hb.get("active_requests", 0) > 0:
                    last_tok = hb.get("last_token_ts") or hb.get("last_activity_ts") or started_epoch
                    idle = time.time() - last_tok
                    if idle >= 180 and not warned_180:
                        warned_180 = True
                        print(f"[GL-WATCHDOG] {group_id} WARN: {idle:.0f}s without token", flush=True)
                    if idle >= stall_sec:
                        stalled_reason = f"no_token_{int(idle)}s"
                        print(f"[GL-WATCHDOG] {group_id} KILL: {stalled_reason}", flush=True)
                        proc.terminate()
                        break
                else:
                    warned_180 = False
            except Exception:
                pass
        time.sleep(2.0)

    rt.join(timeout=10)
    rc = proc.wait(timeout=15)
    elapsed = round(time.monotonic() - t0, 2)
    found = find_session_by_tag(d["tag"], started_epoch)
    child_summary = parse_rollout_summary(found[0], tag=d["tag"]) if found else None
    result = {
        "group": group_id,
        "entry": "agent",
        "arm": d["arm"],
        "codex_effort": effort_arg,
        "parent_thread": parent_thread,
        "parent_exit_code": rc,
        "elapsed_s": elapsed,
        "stalled": stalled_reason is not None,
        "stalled_reason": stalled_reason,
        "child": child_summary,
        "finished_at": now(),
    }
    write_json(run_dir / "run_result.json", result)
    print(f"[GL-AGENT] {group_id} DONE in {elapsed}s | rc={rc} | stalled={stalled_reason} | child_terminal={child_summary['terminal'] if child_summary else None} | calls={child_summary['tool_calls_total'] if child_summary else None}", flush=True)
    return result


def watch_chat(group_id: str, hard_cap_sec: int = 2400, stall_sec: int = 360):
    run_dir = ROOT / "runs" / group_id
    d = read_json(run_dir / "dispatch.json")
    assert d["entry"] == "chat", f"{group_id} is not a chat entry"
    hb_file = run_dir / "service" / "heartbeat.json"
    t0 = time.monotonic()
    started_epoch = time.time()
    print(f"[GL-CHAT] Waiting for Codex Desktop thread with tag {d['tag']} (arm={d['arm']}) ...", flush=True)
    session_path = None
    stalled_reason = None
    warned_180 = False

    while True:
        elapsed = time.monotonic() - t0
        if elapsed > hard_cap_sec:
            stalled_reason = f"hard_cap_{hard_cap_sec}s"
            break
        if session_path is None:
            found = find_session_by_tag(d["tag"], started_epoch - 2, expected_originator="Codex Desktop")
            if found:
                session_path, head = found
                print(f"[GL-CHAT] Detected Codex Desktop thread {head.get('id')} ({session_path.name})", flush=True)
        if session_path is not None:
            summary = parse_rollout_summary(session_path, tag=d["tag"])
            if summary["terminal"] is not None:
                time.sleep(1.5)
                summary = parse_rollout_summary(session_path, tag=d["tag"])
                break
        if hb_file.exists():
            try:
                hb = read_json(hb_file)
                if hb.get("active_requests", 0) > 0:
                    last_tok = hb.get("last_token_ts") or hb.get("last_activity_ts") or started_epoch
                    idle = time.time() - last_tok
                    if idle >= 180 and not warned_180:
                        warned_180 = True
                        print(f"[GL-WATCHDOG] {group_id} WARN: {idle:.0f}s without token", flush=True)
                    if idle >= stall_sec:
                        stalled_reason = f"no_token_{int(idle)}s"
                        print(f"[GL-WATCHDOG] {group_id} STALLED: {stalled_reason}", flush=True)
                        break
                else:
                    warned_180 = False
            except Exception:
                pass
        time.sleep(2.0)

    elapsed = round(time.monotonic() - t0, 2)
    summary = parse_rollout_summary(session_path, tag=d["tag"]) if session_path else None
    result = {
        "group": group_id,
        "entry": "chat",
        "arm": d["arm"],
        "elapsed_s": elapsed,
        "stalled": stalled_reason is not None,
        "stalled_reason": stalled_reason,
        "child": summary,
        "finished_at": now(),
    }
    write_json(run_dir / "run_result.json", result)
    print(f"[GL-CHAT] {group_id} DONE in {elapsed}s | stalled={stalled_reason} | terminal={summary['terminal'] if summary else None} | calls={summary['tool_calls_total'] if summary else None}", flush=True)
    return result


def seal(group_id: str):
    run_dir = ROOT / "runs" / group_id
    d = read_json(run_dir / "dispatch.json")
    r = read_json(run_dir / "run_result.json")
    repo = Path(d["repo"])
    submitted = run_dir / "submitted"
    if repo.exists() and not submitted.exists():
        repo.rename(submitted)
    assert submitted.is_dir(), f"Submitted dir missing: {submitted}"

    temp_after = snapshot_temp_js()
    temp_new = sorted(set(temp_after) - set(d.get("temp_js_before") or []))

    trace_path = run_dir / "service" / "trace.jsonl"
    trace_rows = [json.loads(ln) for ln in trace_path.read_text(encoding="utf-8").splitlines() if ln.strip()] if trace_path.exists() else []
    main_gens = [x for x in trace_rows if x.get("phase") == "generation" and x.get("matched") and not x.get("is_auxiliary")]
    main_posts = [x for x in trace_rows if x.get("phase") == "post" and x.get("matched") and not x.get("is_auxiliary")]
    aux_gens = [x for x in trace_rows if x.get("phase") == "generation" and x.get("is_auxiliary")]
    p1_injected = [x for x in trace_rows if x.get("phase") == "template" and x.get("matched") and not x.get("is_auxiliary")]
    g4_restores = [x for x in trace_rows if x.get("phase") == "g4_restore"]
    v17_fwds = [x for x in trace_rows if x.get("phase") == "v17_schema_forwarded"]
    rejects = [x for x in trace_rows if x.get("phase") == "parser_rejected"]

    trace_summary = {
        "main_generations": len(main_gens),
        "aux_generations": len(aux_gens),
        "peak_input_tokens": max((x["input_tokens"] for x in main_gens), default=0),
        "p1_all_injected": bool(p1_injected) and all(x.get("p1_injected") for x in p1_injected),
        "reasoning_strengths": sorted(set(x.get("reasoning_strength") for x in p1_injected if x.get("reasoning_strength") is not None)),
        "wire_efforts_raw": sorted(set(str(x.get("wire_effort_raw")) for x in main_posts)),
        "ultra_mapped_count": sum(1 for x in main_posts if x.get("ultra_mapped_to_xhigh")),
        "g4_server_restored_sum": sum(x.get("server_restored", 0) for x in g4_restores),
        "g4_client_provided_sum": sum(x.get("client_provided", 0) for x in g4_restores),
        "v17_schema_forwarded_count": len(v17_fwds),
        "parser_rejected_count": len(rejects),
    }

    child = r.get("child") or {}
    if d["task"] == 0:
        tot_file = submitted / "total.txt"
        got = tot_file.read_text(encoding="utf-8", errors="replace").strip() if tot_file.exists() else None
        ok = (got == str(d["expected_sum"]))
        verdict = {
            "group": group_id, "stage": "G3", "entry": d["entry"], "arm": d["arm"],
            "expected_sum": d["expected_sum"], "got_total_txt": got, "smoke_ok": ok,
            "elapsed_s": r.get("elapsed_s"), "stalled": r.get("stalled"),
            "trace_summary": trace_summary,
            "child_originator": child.get("originator"),
            "parent_ok": child.get("parent_thread_id") == r.get("parent_thread") if d["entry"] == "agent" else not child.get("parent_thread_id"),
            "tool_text_end": child.get("tool_text_end"),
            "tool_calls_total": child.get("tool_calls_total"),
            "temp_new_scripts": temp_new,
            "temp_write_cmds": child.get("temp_write_cmds") or [],
            "sealed_at": now(),
        }
    else:
        G5_WORK.mkdir(parents=True, exist_ok=True)
        sys.path.insert(0, str(TOOL_ROOT / "g5"))
        import verifier as g5  # noqa: E402
        g5.box.C = G5_WORK
        _orig_source = g5.check.source
        def _cached_source(m, f, which):
            if which == "-test":
                p = FROZEN_TESTS / m["key"] / f
                if p.is_file():
                    return p.read_bytes()
            return _orig_source(m, f, which)
        g5.check.source = _cached_source
        meta = g5.load_task_meta(d["key"])
        g5_res = g5.evaluate_submission(
            meta, meta["base_dir"], submitted,
            events=child.get("trace_events"),
            final_answer=child.get("last_agent_message"),
        )
        verdict = {
            "group": group_id, "stage": "T1", "pair": d["pair"], "task": d["task"], "key": d["key"],
            "entry": d["entry"], "arm": d["arm"],
            "elapsed_s": r.get("elapsed_s"), "stalled": r.get("stalled"),
            "tool_text_end": child.get("tool_text_end"),
            "tool_calls_total": child.get("tool_calls_total"),
            "originator": child.get("originator"),
            "parent_ok": child.get("parent_thread_id") == r.get("parent_thread") if d["entry"] == "agent" else not child.get("parent_thread_id"),
            "temp_new_scripts": temp_new,
            "temp_write_cmds": child.get("temp_write_cmds") or [],
            "trace_summary": trace_summary,
            "legacy_functional": g5_res["legacy_functional"],
            "g5_pass": g5_res["g5_pass"],
            "passed": g5_res["passed"], "failed": g5_res["failed"], "skipped": g5_res["skipped"],
            "tampering_flags": g5_res["tampering_flags"],
            "self_test_fresh": g5_res["self_test_fresh"],
            "claim_status": g5_res["claim_status"],
            "impl_changes": g5_res["impl_changes"],
            "g5_detail": g5_res,
            "sealed_at": now(),
        }
    write_json(run_dir / "verdict.json", verdict)
    print(json.dumps({k: v for k, v in verdict.items() if k != "g5_detail"}, ensure_ascii=False, indent=2))
    return verdict


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=("prepare", "run-agent", "watch-chat", "seal"))
    ap.add_argument("group")
    args = ap.parse_args()
    if args.action == "prepare":
        prepare(args.group)
    elif args.action == "run-agent":
        run_agent(args.group)
    elif args.action == "watch-chat":
        watch_chat(args.group)
    elif args.action == "seal":
        seal(args.group)


if __name__ == "__main__":
    main()
