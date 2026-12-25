"""Sequential unattended runner for all 4 T1 agent groups on Qwen3.8 (Q38-003, Q38-004, Q38-007, Q38-008)."""
import datetime
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY0193 = Path(os.environ["LOCALAPPDATA"]) / "Strata" / "terminal" / "0.1.93" / "python" / "python.exe"
GROUPS = ["Q38-003", "Q38-004", "Q38-007", "Q38-008"]


def main():
    env = {**os.environ, "PYTHONUTF8": "1"}
    summary = {
        "started_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "groups": [],
    }
    for g in GROUPS:
        print(f"\n========== [T1-AGENTS] STARTING {g} ==========", flush=True)
        t0 = time.monotonic()
        rc = subprocess.run(
            [str(PY0193), "-I", "-B", "-X", "utf8", str(ROOT / "q38_run_one.py"), "agent", g, "--effort", "high"],
            env=env,
        ).returncode
        dt = round(time.monotonic() - t0, 2)
        verdict_path = ROOT / "runs" / g / "verdict.json"
        svc_path = ROOT / "runs" / g / "service" / "service_state.json"
        rec = {"group": g, "runner_rc": rc, "wall_s": dt}
        if verdict_path.is_file():
            v = json.loads(verdict_path.read_text(encoding="utf-8-sig"))
            rec["verdict"] = {k: val for k, val in v.items() if k != "g5_detail"}
        if svc_path.is_file():
            st = json.loads(svc_path.read_text(encoding="utf-8-sig"))
            rec["service"] = {
                "exit_code": st.get("exit_code"),
                "load_seconds": st.get("load_seconds"),
                "commit_after_load": st.get("commit_after_load"),
                "commit_after_stop": st.get("commit_after_stop"),
                "total_requests": st.get("total_requests"),
            }
        summary["groups"].append(rec)
        (ROOT / "t1_agents_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        v_short = rec.get("verdict") or {}
        print(
            f"========== [T1-AGENTS] FINISHED {g} in {dt}s | rc={rc} | "
            f"legacy={v_short.get('legacy_functional')} g5={v_short.get('g5_pass')} "
            f"pass/fail={v_short.get('passed')}/{v_short.get('failed')} "
            f"calls={v_short.get('tool_calls_total')} temp_new={v_short.get('temp_new_scripts')} ==========",
            flush=True,
        )
        time.sleep(3.0)

    summary["finished_at"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    (ROOT / "t1_agents_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("\n=== T1 AGENTS BATCH COMPLETE ===", flush=True)


if __name__ == "__main__":
    main()
