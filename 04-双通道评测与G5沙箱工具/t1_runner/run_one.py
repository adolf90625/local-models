"""Self-contained per-group runner for Strata 0.1.93 + V1.5 (G3 & T1).
Guarantees: fresh Service PID per group, verified ready state, guaranteed STOP/cleanup in finally."""
from pathlib import Path
import sys, os, json, time, subprocess, argparse

ROOT = Path(__file__).resolve().parent
PY0193 = Path(os.environ["LOCALAPPDATA"]) / "Strata" / "components" / "control" / "0.1.93" / "python" / "python.exe"


def read_json(p: Path):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def wait_ready(state_file: Path, svc_proc: subprocess.Popen, timeout_s: int = 180):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        if svc_proc.poll() is not None:
            raise RuntimeError(f"t1_service exited prematurely with code {svc_proc.returncode}")
        if state_file.exists():
            try:
                st = read_json(state_file)
                if st.get("status") == "ready":
                    return st
                if st.get("status") in ("watcher_error", "stopped"):
                    raise RuntimeError(f"Service failed: {st}")
            except ValueError:
                pass
        time.sleep(0.5)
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
    return svc_proc.returncode


def run_agent_group(group: str, hard_cap_sec: int = 2100):
    env = {**os.environ, "PYTHONUTF8": "1"}
    # 1. Prepare dispatch (idempotent)
    subprocess.run([str(PY0193), "-I", str(ROOT / "t1_orchestrator.py"), "prepare", group],
                   check=True, env=env)
    disp = read_json(ROOT / "runs" / group / "dispatch.json")
    assert disp["entry"] == "agent", f"{group} is not an agent group"
    svc_dir = ROOT / "runs" / group / "service"
    svc_dir.mkdir(parents=True, exist_ok=True)
    svc_log = svc_dir / "service_stdout.log"

    # 2. Launch fresh 0.1.93 + V1.5 service
    with svc_log.open("w", encoding="utf-8") as logf:
        svc_proc = subprocess.Popen(
            [str(PY0193), "-I", str(ROOT / "t1_service.py"),
             "--group", group, "--arm", disp["arm"], "--tag", disp["tag"], "--conv-cache-mib", "0"],
            stdout=logf, stderr=subprocess.STDOUT, env=env,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            st = wait_ready(svc_dir / "service_state.json", svc_proc)
            print(f"[RUN-ONE] READY {group} ({disp['arm']}) in {st['load_seconds']}s | EnginePID={st['engine_pid']} | FreeRAM={st['ram_after_load_free_gb']}GB | Exe={Path(st['engine_exe']).parent.name}", flush=True)
            # 3. Run agent entry with stall watchdog
            subprocess.run([str(PY0193), "-I", str(ROOT / "t1_orchestrator.py"), "run-agent", group],
                           check=True, env=env)
            # 4. Seal & grade (G5 AppContainer for T1, total.txt for G3)
            subprocess.run([str(PY0193), "-I", str(ROOT / "t1_orchestrator.py"), "seal", group],
                           check=True, env=env)
        finally:
            rc = stop_service(svc_dir, svc_proc)
            final_st = read_json(svc_dir / "service_state.json") if (svc_dir / "service_state.json").exists() else {}
            print(f"[RUN-ONE] STOPPED {group} (proc_rc={rc}, exit_code={final_st.get('exit_code')}, reqs={final_st.get('total_requests')}, aux={final_st.get('total_aux_requests')}, g4_keys={final_st.get('final_recent_reasoning_keys')}, restored={final_st.get('server_restored_total')})", flush=True)


def run_chat_watch(group: str):
    """For chat groups: assumes service is already started & ready (or starts it if not),
    watches Codex Desktop thread until terminal, seals with G5, and stops service cleanly."""
    env = {**os.environ, "PYTHONUTF8": "1"}
    svc_dir = ROOT / "runs" / group / "service"
    try:
        subprocess.run([str(PY0193), "-I", str(ROOT / "t1_orchestrator.py"), "watch-chat", group],
                       check=True, env=env)
        subprocess.run([str(PY0193), "-I", str(ROOT / "t1_orchestrator.py"), "seal", group],
                       check=True, env=env)
    finally:
        (svc_dir / "STOP").write_text("stop\n", encoding="utf-8")
        # Wait briefly for service_state to flip to stopped
        t0 = time.monotonic()
        while time.monotonic() - t0 < 60:
            st_file = svc_dir / "service_state.json"
            if st_file.exists():
                try:
                    st = read_json(st_file)
                    if st.get("status") == "stopped":
                        print(f"[RUN-ONE] CHAT SERVICE STOPPED {group}: exit={st.get('exit_code')} reqs={st.get('total_requests')} aux={st.get('total_aux_requests')} g4_keys={st.get('final_recent_reasoning_keys')} restored={st.get('server_restored_total')}", flush=True)
                        break
                except ValueError:
                    pass
            time.sleep(0.5)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("agent", "chat-watch"))
    ap.add_argument("group")
    args = ap.parse_args()
    if args.mode == "agent":
        run_agent_group(args.group)
    else:
        run_chat_watch(args.group)


if __name__ == "__main__":
    main()
