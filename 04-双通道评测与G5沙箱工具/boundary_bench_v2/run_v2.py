"""Master V2 Nightmare / True-Cliff Orchestrator (Cloud Frontier Anchor + 3 Local Strata Models).
Supports:
  --self-test                   Offline Reference-Oracle + Mutant self-tests across D1..D6 (zero GPU / zero API)
  --models cloud qwen4 ...      Run Cloud Frontier Anchor and/or local models sequentially with crash-safe persistence
  --dims D1 D2 ...              Partial rerun & clean merge into existing results/v2_<model>.json"""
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

from common_v2 import MODEL_SPECS, RESULTS_DIR, ModelSession, now_iso, query_gpu, win_commit_gb  # noqa: E402
import suite_d1_v2 as d1  # noqa: E402
import suite_d2_v2 as d2  # noqa: E402
import suite_d3_v2 as d3  # noqa: E402
import suite_d4_v2 as d4  # noqa: E402
import suite_d5_v2 as d5  # noqa: E402
import suite_d6_v2 as d6  # noqa: E402

ALL_DIMS = ("D1", "D2", "D3", "D4", "D5", "D6")
DIM_MODS = {"D1": d1, "D2": d2, "D3": d3, "D4": d4, "D5": d5, "D6": d6}


def write_json(path: Path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def run_self_test() -> int:
    print("=== RUNNING V2 NIGHTMARE OFFLINE ORACLE + MUTANT SELF-TESTS (D1..D6) ===", flush=True)
    ok = True
    for name in ALL_DIMS:
        res = DIM_MODS[name].self_test()
        print(f"[V2-SELF-TEST] {name}: {'PASS' if res else 'FAIL'}", flush=True)
        ok = ok and res
    print(f"=== V2 SELF-TEST OVERALL: {'ALL PASS' if ok else 'FAILED'} ===", flush=True)
    return 0 if ok else 1


def _collect_failure_counts(dims: dict) -> dict:
    counts = {"L": 0, "T": 0, "H": 0, "A": 0, "V": 0, "C": 0}
    def walk(obj):
        if isinstance(obj, dict):
            for t in (obj.get("failure_tags") or []):
                if t in counts:
                    counts[t] += 1
            for k, v in obj.items():
                if k != "failure_tags":
                    walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)
    walk(dims)
    return counts


def run_one_model(model_key: str, dims: list[str] | None = None) -> dict:
    spec = MODEL_SPECS[model_key]
    selected_dims = list(dims) if dims else list(ALL_DIMS)
    partial_merge = set(selected_dims) != set(ALL_DIMS)
    out_file = RESULTS_DIR / f"v2_{model_key}.json"
    print(f"\n============================================================", flush=True)
    print(f"=== [V2 NIGHTMARE] STARTING: {spec['label']} (port {spec['port']}) dims={selected_dims} at {now_iso()} ===", flush=True)
    print(f"============================================================", flush=True)

    t_start = time.monotonic()
    if partial_merge and out_file.is_file():
        doc = json.loads(out_file.read_text(encoding="utf-8"))
        doc.setdefault("dimensions", {})
        doc.setdefault("partial_reruns", [])
    else:
        doc = {
            "model_key": model_key,
            "label": spec["label"],
            "is_cloud": bool(spec.get("is_cloud")),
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
            print(f"\n--- [{model_key}] Running V2 {key} ---", flush=True)
            try:
                res = mod.run_suite(sess)
            except Exception as exc:
                res = {"dimension": key, "score": 0.0, "status": "exception", "error": repr(exc)}
                print(f"  [ERROR] {model_key}/{key}: {exc!r}", flush=True)
            res["wall_seconds"] = round(time.monotonic() - t_d, 2)
            doc["dimensions"][key] = res
            doc["failure_taxonomy_counts"] = _collect_failure_counts(doc["dimensions"])
            doc["monitor_snapshot"] = sess.monitor.summary()
            write_json(out_file, doc)
            print(f"--- [{model_key}] Finished V2 {key}: score={res.get('score')} in {res['wall_seconds']}s ---", flush=True)

        if partial_merge:
            doc["partial_reruns"].append({"dims": selected_dims, "finished_at": now_iso(), "wall_seconds": round(time.monotonic() - t_start, 2)})
        else:
            doc["metrics_final_totals"] = (sess.get_metrics().get("totals") or {})
            doc["monitor_summary"] = sess.monitor.summary()

    scores = [doc["dimensions"][k].get("score") for k in ALL_DIMS if k in doc["dimensions"] and doc["dimensions"][k].get("score") is not None]
    doc["overall_mean_score"] = round(sum(scores) / len(scores), 2) if scores else 0.0
    doc["failure_taxonomy_counts"] = _collect_failure_counts(doc["dimensions"])
    if not partial_merge:
        doc["total_wall_seconds"] = round(time.monotonic() - t_start, 2)
        doc["hw_after_stop"] = {**query_gpu(), **win_commit_gb()}
        doc["finished_at"] = now_iso()
    else:
        doc["updated_at"] = now_iso()
    write_json(out_file, doc)
    mon = sess.monitor.summary()
    print(
        f"=== COMPLETED {model_key} mean={doc['overall_mean_score']} failures={doc['failure_taxonomy_counts']} "
        f"in {round(time.monotonic() - t_start, 2)}s | PeakVRAM={mon.get('peak_vram_gib')}GiB PeakCommit={mon.get('peak_commit_gb')}GB ===\n",
        flush=True,
    )
    return doc


def compile_summary() -> dict:
    combined = {"generated_at": now_iso(), "models": {}, "cloud_vs_local_gap": {}}
    for m in MODEL_SPECS:
        f = RESULTS_DIR / f"v2_{m}.json"
        if f.is_file():
            combined["models"][m] = json.loads(f.read_text(encoding="utf-8"))
    cloud = combined["models"].get("cloud")
    if cloud:
        for m, doc in combined["models"].items():
            if m == "cloud":
                continue
            gaps = {}
            for dk in ALL_DIMS:
                cs = (cloud["dimensions"].get(dk) or {}).get("score")
                ls = (doc["dimensions"].get(dk) or {}).get("score")
                if cs is not None and ls is not None:
                    gaps[dk] = round(cs - ls, 2)
            gaps["overall_mean"] = round(cloud.get("overall_mean_score", 0.0) - doc.get("overall_mean_score", 0.0), 2)
            combined["cloud_vs_local_gap"][m] = gaps
    write_json(RESULTS_DIR / "boundary_v2_4model_summary.json", combined)
    return combined


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--models", nargs="+", choices=list(MODEL_SPECS.keys()), default=["cloud", "qwen4", "qwen38", "glimmer"])
    ap.add_argument("--dims", nargs="+", choices=list(ALL_DIMS), default=list(ALL_DIMS))
    args = ap.parse_args()

    if args.self_test:
        return run_self_test()

    for m in args.models:
        run_one_model(m, dims=args.dims)
        time.sleep(3)

    compile_summary()
    print("=== V2 NIGHTMARE RUN COMPLETE & SUMMARY SAVED ===", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
