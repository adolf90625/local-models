"""Master orchestrator for the 3-Model Capability Boundary Stress Test (Qwen4 / Qwen3.8 / Glimmer 1.5 30B).
Supports:
  --self-test           Offline verification of all 6 graders against reference oracles (zero GPU)
  --models qwen4 ...    Live sequential GPU runs via official production codex-v1/menu.py with crash-safe JSON persistence"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.modules["_wmi"] = None

BENCH_ROOT = Path(__file__).resolve().parent
if str(BENCH_ROOT) not in sys.path:
    sys.path.insert(0, str(BENCH_ROOT))

from common import MODEL_SPECS, RESULTS_DIR, ModelSession, now_iso, query_gpu, win_commit_gb  # noqa: E402
import suite_d1_hard_coding as d1  # noqa: E402
import suite_d2_agent_repo as d2  # noqa: E402
import suite_d3_long_context as d3  # noqa: E402
import suite_d4_vision as d4  # noqa: E402
import suite_d5_security_depth as d5  # noqa: E402
import suite_d6_constraints_and_tools as d6  # noqa: E402


def write_json(path: Path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def run_self_test() -> int:
    print("=== RUNNING OFFLINE GRADER SELF-TESTS (D1..D6) ===", flush=True)
    ok = True
    for name, fn in (
        ("D1", d1.self_test),
        ("D2", d2.self_test),
        ("D3", d3.self_test),
        ("D4", d4.self_test),
        ("D5", d5.self_test),
        ("D6", d6.self_test),
    ):
        res = fn()
        print(f"[SELF-TEST] {name}: {'PASS' if res else 'FAIL'}", flush=True)
        ok = ok and res
    print(f"=== SELF-TEST OVERALL: {'ALL PASS' if ok else 'FAILED'} ===", flush=True)
    return 0 if ok else 1


ALL_DIMS = ("D1", "D2", "D3", "D4", "D5", "D6")
DIM_MODS = {
    "D1": d1,
    "D2": d2,
    "D3": d3,
    "D4": d4,
    "D5": d5,
    "D6": d6,
}


def run_one_model(model_key: str, dims: list[str] | None = None) -> dict:
    spec = MODEL_SPECS[model_key]
    selected_dims = list(dims) if dims else list(ALL_DIMS)
    partial_merge = set(selected_dims) != set(ALL_DIMS)
    out_file = RESULTS_DIR / f"boundary_{model_key}.json"
    print(f"\n============================================================", flush=True)
    print(f"=== STARTING MODEL: {spec['label']} (port {spec['port']}) dims={selected_dims} at {now_iso()} ===", flush=True)
    print(f"============================================================", flush=True)

    t_start = time.monotonic()
    if partial_merge and out_file.is_file():
        doc = json.loads(out_file.read_text(encoding="utf-8"))
        doc.setdefault("dimensions", {})
        doc.setdefault("partial_reruns", [])
        for dk in selected_dims:
            if dk in doc["dimensions"]:
                doc.setdefault("archived_dimensions", {})[f"{dk}_prev"] = doc["dimensions"][dk]
    else:
        doc = {
            "model_key": model_key,
            "label": spec["label"],
            "port": spec["port"],
            "started_at": now_iso(),
            "hw_before": {**query_gpu(), **win_commit_gb()},
            "dimensions": {},
        }
        write_json(out_file, doc)

    with ModelSession(model_key) as sess:
        if not partial_merge:
            doc["load_seconds"] = sess.load_seconds
            doc["hw_after_load"] = {**query_gpu(), **win_commit_gb()}
        hw_now = {**query_gpu(), **win_commit_gb()}
        print(f"[READY] {model_key} loaded in {sess.load_seconds}s | VRAM={hw_now.get('vram_used_gib')}GiB Commit={hw_now.get('commit_used_gb')}GB", flush=True)
        write_json(out_file, doc)

        for key in selected_dims:
            mod = DIM_MODS[key]
            t_d = time.monotonic()
            print(f"\n--- [{model_key}] Running {key} ---", flush=True)
            try:
                res = mod.run_suite(sess)
            except Exception as exc:
                res = {"dimension": key, "score": 0.0, "status": "exception", "error": repr(exc)}
                print(f"  [ERROR] {model_key}/{key}: {exc!r}", flush=True)
            res["wall_seconds"] = round(time.monotonic() - t_d, 2)
            doc["dimensions"][key] = res
            doc["monitor_snapshot"] = sess.monitor.summary()
            write_json(out_file, doc)
            print(f"--- [{model_key}] Finished {key}: score={res.get('score')} in {res['wall_seconds']}s ---", flush=True)

        if partial_merge:
            doc["partial_reruns"].append({
                "dims": selected_dims,
                "finished_at": now_iso(),
                "wall_seconds": round(time.monotonic() - t_start, 2),
                "monitor_summary": sess.monitor.summary(),
            })
        else:
            doc["metrics_final_totals"] = (sess.get_metrics().get("totals") or {})
            doc["monitor_summary"] = sess.monitor.summary()

    if not partial_merge:
        doc["total_wall_seconds"] = round(time.monotonic() - t_start, 2)
        doc["hw_after_stop"] = {**query_gpu(), **win_commit_gb()}
        doc["finished_at"] = now_iso()
    else:
        doc["updated_at"] = now_iso()
    write_json(out_file, doc)
    mon = sess.monitor.summary()
    print(f"=== COMPLETED {model_key} dims={selected_dims} in {round(time.monotonic() - t_start, 2)}s | PeakVRAM={mon.get('peak_vram_gib')}GiB PeakCommit={mon.get('peak_commit_gb')}GB ===\n", flush=True)
    return doc


def compile_summary(models: list[str] | None = None) -> dict:
    combined = {"generated_at": now_iso(), "models": {}}
    for m in (models or list(MODEL_SPECS.keys())):
        f = RESULTS_DIR / f"boundary_{m}.json"
        if f.is_file():
            combined["models"][m] = json.loads(f.read_text(encoding="utf-8"))
    write_json(RESULTS_DIR / "boundary_3model_summary.json", combined)
    return combined


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--models", nargs="+", choices=list(MODEL_SPECS.keys()), default=["qwen4", "qwen38", "glimmer"])
    ap.add_argument("--dims", nargs="+", choices=list(ALL_DIMS), default=list(ALL_DIMS))
    args = ap.parse_args()

    if args.self_test:
        return run_self_test()

    for m in args.models:
        run_one_model(m, dims=args.dims)
        time.sleep(3)

    compile_summary(list(MODEL_SPECS.keys()))
    print("=== ALL MODELS COMPLETE & SUMMARY SAVED ===", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
