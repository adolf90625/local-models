"""Self-contained per-group runner for Muse-Glimmer-1.5-30B on Strata 0.1.94 + G1 V1.7 (G3 & T1).
Guarantees: fresh Service PID per group on port 8098, verified ready state, guaranteed STOP/cleanup in finally."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY0194 = Path(os.environ["LOCALAPPDATA"]) / "Strata" / "terminal" / "0.1.94" / "python" / "python.exe"


def read_json(p: Path):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def wait_ready(state_file: Path, svc_proc: subprocess.Popen, timeout_s: int = 180):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        if svc_proc.poll() is not None:
            raise RuntimeError(f"gl_t1_service exited prematurely with code {svc_proc.returncode}")
        if state_file.exists():
            try:
                st = read_json(state_file)
                if st.get("status") == "ready":
                    return st
                if st.get("status") in ("watcher_error", "stopped"):
                    raise RuntimeError(f"Service failed: {st}")
            except ValueError:
                pass
        time.sleep(0.4)
    raise TimeoutError(f"Service not ready within {timeout_s}s")


def stop_service(svc_dir: Path, svc_proc: subprocess.Popen, timeout_s: int = 75):
    if svc_proc.poll() is None:
        (svc_dir / "STOP").write_text("stop\n", encoding="utf-8")
        try:
            svc_proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            svc_proc.terminate()
            try:
                svc_proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                svc_proc.kill()
                svc_proc.wait(timeout=10)
    subprocess.run(["taskkill", "/IM", "strata-glimmer.exe", "/F"], capture_output=True)
    return svc_proc.returncode


def run_agent_group(group: str):
    env = {**os.environ, "PYTHONUTF8": "1"}
    subprocess.run([str(PY0194), "-I", str(ROOT / "gl_t1_orchestrator.py"), "prepare", group],
                   check=True, env=env)
    disp = read_json(ROOT / "runs" / group / "dispatch.json")
    assert disp["entry"] == "agent", f"{group} is not an agent group"
    svc_dir = ROOT / "runs" / group / "service"
    svc_dir.mkdir(parents=True, exist_ok=True)
    for stale in ("service_state.json", "ready.json", "STOP"):
        p = svc_dir / stale
        if p.exists():
            p.unlink()
    svc_log = svc_dir / "service_stdout.log"

    with svc_log.open("w", encoding="utf-8") as logf:
        svc_proc = subprocess.Popen(
            [str(PY0194), "-I", str(ROOT / "gl_t1_service.py"),
             "--group", group, "--arm", disp["arm"], "--tag", disp["tag"]],
            stdout=logf, stderr=subprocess.STDOUT, env=env,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            st = wait_ready(svc_dir / "service_state.json", svc_proc)
            print(f"[GL-RUN] READY {group} ({disp['arm']}) in {st['load_seconds']}s | EnginePID={st['engine_pid']} | FreeRAM={st['ram_after_load_free_gb']}GB | Commit={st.get('commit_after_load')}", flush=True)
            subprocess.run([str(PY0194), "-I", str(ROOT / "gl_t1_orchestrator.py"), "run-agent", group],
                           check=True, env=env)
            subprocess.run([str(PY0194), "-I", str(ROOT / "gl_t1_orchestrator.py"), "seal", group],
                           check=True, env=env)
        finally:
            rc = stop_service(svc_dir, svc_proc)
            final_st = read_json(svc_dir / "service_state.json") if (svc_dir / "service_state.json").exists() else {}
            print(f"[GL-RUN] STOPPED {group} (proc_rc={rc}, exit_code={final_st.get('exit_code')}, reqs={final_st.get('total_requests')}, aux={final_st.get('total_aux_requests')}, g4_keys={final_st.get('final_recent_reasoning_keys')}, restored={final_st.get('server_restored_total')})", flush=True)


def launch_chat_service(group: str):
    env = {**os.environ, "PYTHONUTF8": "1"}
    subprocess.run([str(PY0194), "-I", str(ROOT / "gl_t1_orchestrator.py"), "prepare", group],
                   check=True, env=env)
    disp = read_json(ROOT / "runs" / group / "dispatch.json")
    assert disp["entry"] == "chat", f"{group} is not a chat group"
    svc_dir = ROOT / "runs" / group / "service"
    svc_dir.mkdir(parents=True, exist_ok=True)
    for stale in ("service_state.json", "ready.json", "STOP"):
        p = svc_dir / stale
        if p.exists():
            p.unlink()
    svc_log = svc_dir / "service_stdout.log"
    state_file = svc_dir / "service_state.json"

    logf = svc_log.open("w", encoding="utf-8")
    svc_proc = subprocess.Popen(
        [str(PY0194), "-I", str(ROOT / "gl_t1_service.py"),
         "--group", group, "--arm", disp["arm"], "--tag", disp["tag"]],
        stdout=logf, stderr=subprocess.STDOUT, env=env,
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS,
        close_fds=True,
    )
    st = wait_ready(state_file, svc_proc)
    print(f"[GL-CHAT-READY] {group} ({disp['arm']}) READY in {st['load_seconds']}s | ServerPID={st['server_pid']} | EnginePID={st['engine_pid']} | Commit={st.get('commit_after_load')}", flush=True)
    print(f"[GL-CHAT-TAG] {disp['tag']}", flush=True)
    print(f"[GL-CHAT-REPO] {disp['repo']}", flush=True)
    print(f"[GL-CHAT-PROMPT] {disp['prompt']}", flush=True)


def watch_chat_and_stop(group: str):
    env = {**os.environ, "PYTHONUTF8": "1"}
    svc_dir = ROOT / "runs" / group / "service"
    try:
        subprocess.run([str(PY0194), "-I", str(ROOT / "gl_t1_orchestrator.py"), "watch-chat", group],
                       check=True, env=env)
        subprocess.run([str(PY0194), "-I", str(ROOT / "gl_t1_orchestrator.py"), "seal", group],
                       check=True, env=env)
    finally:
        (svc_dir / "STOP").write_text("stop\n", encoding="utf-8")
        t0 = time.monotonic()
        while time.monotonic() - t0 < 75:
            st_file = svc_dir / "service_state.json"
            if st_file.exists():
                try:
                    st = read_json(st_file)
                    if st.get("status") == "stopped":
                        print(f"[GL-CHAT-STOP] {group}: exit={st.get('exit_code')} reqs={st.get('total_requests')} aux={st.get('total_aux_requests')} g4_keys={st.get('final_recent_reasoning_keys')} restored={st.get('server_restored_total')} commit_after={st.get('commit_after_stop')}", flush=True)
                        break
                except ValueError:
                    pass
            time.sleep(0.5)
        subprocess.run(["taskkill", "/IM", "strata-glimmer.exe", "/F"], capture_output=True)


def start_chat_and_watch(group: str):
    """Single-process owner: keeps gl_t1_service alive while watching Codex Desktop, sealing, and stopping cleanly."""
    env = {**os.environ, "PYTHONUTF8": "1"}
    subprocess.run([str(PY0194), "-I", str(ROOT / "gl_t1_orchestrator.py"), "prepare", group],
                   check=True, env=env)
    disp = read_json(ROOT / "runs" / group / "dispatch.json")
    assert disp["entry"] == "chat", f"{group} is not a chat group"
    svc_dir = ROOT / "runs" / group / "service"
    svc_dir.mkdir(parents=True, exist_ok=True)
    for stale in ("service_state.json", "ready.json", "STOP"):
        p = svc_dir / stale
        if p.exists():
            p.unlink()
    svc_log = svc_dir / "service_stdout.log"

    with svc_log.open("w", encoding="utf-8") as logf:
        svc_proc = subprocess.Popen(
            [str(PY0194), "-I", str(ROOT / "gl_t1_service.py"),
             "--group", group, "--arm", disp["arm"], "--tag", disp["tag"]],
            stdout=logf, stderr=subprocess.STDOUT, env=env,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            st = wait_ready(svc_dir / "service_state.json", svc_proc)
            print(f"[GL-CHAT-READY] {group} ({disp['arm']}) READY in {st['load_seconds']}s | ServerPID={st['server_pid']} | EnginePID={st['engine_pid']} | Commit={st.get('commit_after_load')}", flush=True)
            print(f"[GL-CHAT-TAG] {disp['tag']}", flush=True)
            print(f"[GL-CHAT-PROMPT] {disp['prompt']}", flush=True)
            subprocess.run([str(PY0194), "-I", str(ROOT / "gl_t1_orchestrator.py"), "watch-chat", group],
                           check=True, env=env)
            subprocess.run([str(PY0194), "-I", str(ROOT / "gl_t1_orchestrator.py"), "seal", group],
                           check=True, env=env)
        finally:
            rc = stop_service(svc_dir, svc_proc)
            final_st = read_json(svc_dir / "service_state.json") if (svc_dir / "service_state.json").exists() else {}
            print(f"[GL-CHAT-STOP] {group} (proc_rc={rc}, exit_code={final_st.get('exit_code')}, reqs={final_st.get('total_requests')}, aux={final_st.get('total_aux_requests')}, g4_keys={final_st.get('final_recent_reasoning_keys')}, restored={final_st.get('server_restored_total')})", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("agent", "chat", "chat-launch", "chat-watch"))
    ap.add_argument("group")
    args = ap.parse_args()
    if args.mode == "agent":
        run_agent_group(args.group)
    elif args.mode == "chat":
        start_chat_and_watch(args.group)
    elif args.mode == "chat-launch":
        launch_chat_service(args.group)
    elif args.mode == "chat-watch":
        watch_chat_and_stop(args.group)


if __name__ == "__main__":
    main()
