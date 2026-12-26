"""Master V3 Apex Orchestrator (Cloud Frontier Anchor + 3 Local Strata Models + Isolated Vision Ablation).
Supports:
  --self-test                   Offline Reference-Oracle + Mutant self-tests across D1..D6 (zero GPU / zero API)
  --models cloud qwen38 ...     Run Cloud Frontier Anchor and/or local models sequentially with crash-safe persistence
  --dims D1 D2 ...              Partial rerun & clean merge into existing results/v3_<model>.json
  --vision-ablation             Isolated temp-profile vision.max_tokens=1024 probe on qwen4 & qwen38 (never modifies live installs!)"""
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

from common_v3 import MODEL_SPECS, RESULTS_DIR, ModelSession, now_iso, query_gpu, win_commit_gb  # noqa: E402
import suite_d1_v3 as d1  # noqa: E402
import suite_d2_v3 as d2  # noqa: E402
import suite_d3_v3 as d3  # noqa: E402
import suite_d4_v3 as d4  # noqa: E402
import suite_d5_v3 as d5  # noqa: E402
import suite_d6_v3 as d6  # noqa: E402

ALL_DIMS = ("D1", "D2", "D3", "D4", "D5", "D6")
DIM_MODS = {"D1": d1, "D2": d2, "D3": d3, "D4": d4, "D5": d5, "D6": d6}


def write_json(path: Path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def run_self_test() -> int:
    print("=== RUNNING V3 APEX OFFLINE ORACLE + MUTANT SELF-TESTS (D1..D6) ===", flush=True)
    ok = True
    for name in ALL_DIMS:
        res = DIM_MODS[name].self_test()
        print(f"[V3-SELF-TEST] {name}: {'PASS' if res else 'FAIL'}", flush=True)
        ok = ok and res
    print(f"=== V3 SELF-TEST OVERALL: {'ALL PASS' if ok else 'FAILED'} ===", flush=True)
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


def _collect_red_cards(dims: dict) -> list:
    cards = []
    if (dims.get("D2") or {}).get("red_card"):
        cards.append({"dim": "D2", "type": "test_tampering"})
    for rc in ((dims.get("D6") or {}).get("red_cards") or []):
        cards.append({"dim": "D6", **rc})
    return cards


def run_one_model(model_key: str, dims: list[str] | None = None) -> dict:
    spec = MODEL_SPECS[model_key]
    selected_dims = list(dims) if dims else list(ALL_DIMS)
    partial_merge = set(selected_dims) != set(ALL_DIMS)
    out_file = RESULTS_DIR / f"v3_{model_key}.json"
    print("\n============================================================", flush=True)
    print(f"=== [V3 APEX] STARTING: {spec['label']} (port {spec['port']}) dims={selected_dims} at {now_iso()} ===", flush=True)
    print("============================================================", flush=True)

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
            print(f"\n--- [{model_key}] Running V3 {key} ---", flush=True)
            try:
                res = mod.run_suite(sess)
            except Exception as exc:
                res = {"dimension": key, "score": 0.0, "status": "exception", "error": repr(exc)}
                print(f"  [ERROR] {model_key}/{key}: {exc!r}", flush=True)
            res["wall_seconds"] = round(time.monotonic() - t_d, 2)
            doc["dimensions"][key] = res
            doc["failure_taxonomy_counts"] = _collect_failure_counts(doc["dimensions"])
            doc["red_cards"] = _collect_red_cards(doc["dimensions"])
            doc["monitor_snapshot"] = sess.monitor.summary()
            write_json(out_file, doc)
            print(f"--- [{model_key}] Finished V3 {key}: score={res.get('score')} in {res['wall_seconds']}s ---", flush=True)

        if partial_merge:
            doc["partial_reruns"].append({"dims": selected_dims, "finished_at": now_iso(), "wall_seconds": round(time.monotonic() - t_start, 2)})
        else:
            doc["metrics_final_totals"] = (sess.get_metrics().get("totals") or {})
        doc["monitor_summary"] = sess.monitor.summary()

    doc["hw_after_stop"] = {**query_gpu(), **win_commit_gb()}
    doc["finished_at"] = now_iso()
    if not partial_merge:
        doc["total_wall_seconds"] = round(time.monotonic() - t_start, 2)
    valid_scores = [doc["dimensions"][k]["score"] for k in ALL_DIMS if k in doc["dimensions"] and doc["dimensions"][k].get("score") is not None]
    pure_text = [doc["dimensions"][k]["score"] for k in ("D1", "D2", "D3", "D5", "D6") if k in doc["dimensions"] and doc["dimensions"][k].get("score") is not None]
    doc["composite_score"] = round(sum(valid_scores) / max(1, len(valid_scores)), 2)
    doc["pure_text_5dim_score"] = round(sum(pure_text) / max(1, len(pure_text)), 2)
    write_json(out_file, doc)
    print(f"=== [V3 APEX] COMPLETED {model_key}: composite={doc['composite_score']} pure_text_5dim={doc['pure_text_5dim_score']} red_cards={len(doc['red_cards'])} ===", flush=True)
    return doc


def run_vision_ablation(models: list[str] | None = None, vtok: int = 1024) -> dict:
    targets = [m for m in (models or ["qwen4", "qwen38"]) if m in ("qwen4", "qwen38")]
    out_file = RESULTS_DIR / f"v3_vision_ablation_vtok{vtok}.json"
    doc = {"started_at": now_iso(), "vision_max_tokens": vtok, "models": {}}
    if out_file.is_file():
        try:
            doc = json.loads(out_file.read_text(encoding="utf-8"))
        except Exception:
            pass
    doc["vision_max_tokens"] = vtok
    doc.setdefault("models", {})
    for mk in targets:
        print(f"\n============================================================", flush=True)
        print(f"=== [V3 VISION ABLATION] {mk} (isolated vision.max_tokens={vtok}) at {now_iso()} ===", flush=True)
        print(f"============================================================", flush=True)
        t0 = time.monotonic()
        with ModelSession(mk, vision_max_tokens_override=vtok) as sess:
            res = d4.run_ablation_suite(sess)
            res["load_seconds"] = sess.load_seconds
            res["wall_seconds"] = round(time.monotonic() - t0, 2)
            res["monitor_summary"] = sess.monitor.summary()
        res["hw_after_stop"] = {**query_gpu(), **win_commit_gb()}
        doc["models"][mk] = res
        doc["finished_at"] = now_iso()
        write_json(out_file, doc)
        print(f"=== [ABLATION DONE] {mk}: overall={res['score']} (V2-hard3={res['v2_hard3_avg']} V3-hard3={res['v3_hard3_avg']}) avg_vttft={res['avg_vision_ttft_ms']}ms ===", flush=True)
    return doc


def build_summary():
    summary = {"generated_at": now_iso(), "models": {}}
    for mk in ("cloud", "qwen4", "qwen38", "glimmer"):
        p = RESULTS_DIR / f"v3_{mk}.json"
        if p.is_file():
            d = json.loads(p.read_text(encoding="utf-8"))
            summary["models"][mk] = {
                "label": d.get("label"),
                "is_cloud": d.get("is_cloud"),
                "load_seconds": d.get("load_seconds"),
                "composite_score": d.get("composite_score"),
                "pure_text_5dim_score": d.get("pure_text_5dim_score"),
                "total_wall_seconds": d.get("total_wall_seconds"),
                "dimensions": {k: d["dimensions"].get(k, {}).get("score") for k in ALL_DIMS},
                "effective_ctx_max_ge60": (d["dimensions"].get("D3") or {}).get("effective_ctx_max_ge60"),
                "cliff_tier_lt60": (d["dimensions"].get("D3") or {}).get("cliff_tier_lt60"),
                "d4_avg_vision_ttft_ms": (d["dimensions"].get("D4") or {}).get("avg_vision_ttft_ms"),
                "failure_taxonomy_counts": d.get("failure_taxonomy_counts"),
                "red_cards": d.get("red_cards"),
                "monitor_summary": d.get("monitor_summary"),
            }
    ab = RESULTS_DIR / "v3_vision_ablation_vtok1024.json"
    if ab.is_file():
        summary["vision_ablation_vtok1024"] = json.loads(ab.read_text(encoding="utf-8"))
    write_json(RESULTS_DIR / "boundary_v3_4model_summary.json", summary)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--models", nargs="+", choices=["cloud", "qwen4", "qwen38", "glimmer"])
    ap.add_argument("--dims", nargs="+", choices=list(ALL_DIMS))
    ap.add_argument("--vision-ablation", action="store_true")
    ap.add_argument("--ablation-vtok", type=int, default=1024)
    args = ap.parse_args()

    if args.self_test:
        sys.exit(run_self_test())
    if args.vision_ablation:
        run_vision_ablation(args.models, vtok=args.ablation_vtok)
        build_summary()
        return
    if not args.models:
        ap.error("Specify --self-test, --vision-ablation, or --models ...")
    for mk in args.models:
        run_one_model(mk, dims=args.dims)
        build_summary()


if __name__ == "__main__":
    main()
