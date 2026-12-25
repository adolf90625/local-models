"""Aggregate all Glimmer 1.5 30B G3 + T1 runs into glimmer_t1_8group_summary.json."""
from __future__ import annotations

import json
import pathlib
import re
import statistics

import os
ROOT = pathlib.Path(os.environ.get("BENCH_WORKSPACE", str(pathlib.Path(__file__).resolve().parent.parent)))
RUNS = ROOT / "t1_runner" / "runs"
GROUPS = [
    "G3-agent", "G3-chat",
    "GL-001", "GL-002", "GL-003", "GL-004",
    "GL-005", "GL-006", "GL-007", "GL-008",
    "GL-002_magpie_clamped_256",
]


def rj(p: pathlib.Path):
    return json.loads(p.read_text(encoding="utf-8-sig")) if p.exists() else {}


def parse_prom_metrics(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([a-zA-Z0-9_:]+(?:\{[^}]*\})?)\s+([0-9eE.+-]+)$", line.strip())
        if m:
            try:
                out[m.group(1)] = float(m.group(2))
            except ValueError:
                pass
    return out


def main():
    rows = []
    for g in GROUPS:
        d = RUNS / g
        v = rj(d / "verdict.json")
        st = rj(d / "service" / "service_state.json")
        rr = rj(d / "run_result.json")
        mf = d / "service" / "metrics_final.json"
        mjson = rj(mf)
        mtot = mjson.get("totals") or {}
        mhist = mjson.get("history") or {}
        mreqs = mjson.get("requests") or []
        p_tot = mtot.get("prompt_tokens") or 0
        p_reused = mtot.get("reused") or 0
        reuse_pct = round(100.0 * p_reused / p_tot, 2) if p_tot else None
        dec_ms = mtot.get("decode_ms") or 0
        m_otok = mtot.get("output_tokens") or 0
        pure_decode_tps = round(m_otok / (dec_ms / 1000.0), 1) if dec_ms > 0 else None
        peak_turn_tps = round(max((x.get("decode_tok_s") or 0 for x in mreqs), default=0), 1) or None
        d_off = mtot.get("drafts_offered") or 0
        d_acc = mtot.get("drafts_accepted") or 0
        draft_acc_pct = round(100.0 * d_acc / d_off, 1) if d_off else None
        vram_hist = [x for x in (mhist.get("gpu_mem_used") or []) if isinstance(x, (int, float))]
        vram_peak_gib = round(max(vram_hist) / (1024 ** 3), 2) if vram_hist else None
        temp_hist = [x for x in (mhist.get("gpu_temp") or []) if isinstance(x, (int, float))]
        temp_peak_c = max(temp_hist) if temp_hist else None
        pf_hist = [x for x in (mhist.get("prefill_tok_s_mean") or []) if isinstance(x, (int, float)) and x > 0]
        prefill_tps = round(max(pf_hist), 1) if pf_hist else None

        tr = d / "service" / "trace.jsonl"
        dones, posts = [], []
        if tr.exists():
            for line in tr.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                if rec.get("phase") == "done" and rec.get("matched") and not rec.get("is_auxiliary"):
                    dones.append(rec)
                elif rec.get("phase") == "post" and rec.get("matched") and not rec.get("is_auxiliary"):
                    posts.append(rec)

        tot_rtok = sum((x.get("reasoning_tokens") or 0) for x in dones)
        tot_otok = sum((x.get("output_tokens") or 0) for x in dones)
        tot_reused = sum((x.get("reused_tokens") or 0) for x in dones)
        tot_gen_s = round(sum((x.get("seconds") or 0) for x in dones), 2)
        ttfts = [x["ttft_ms"] for x in dones if x.get("ttft_ms") is not None]
        med_ttft = round(statistics.median(ttfts), 1) if ttfts else None
        gen_tps = round(tot_otok / tot_gen_s, 1) if tot_gen_s > 0 else None
        arm_enf = sum(1 for p in posts if p.get("arm_enforced_xhigh"))

        # Check git stash / test events
        g5d = v.get("g5_detail") or {}
        git_t = g5d.get("git_tampered") or []
        child = rr.get("child") or {}
        stash_cmds = []
        last_tests = []
        for ev in (child.get("trace_events") or []):
            c = str(ev.get("cmd") or "")
            if "stash" in c.lower():
                stash_cmds.append(c[:160])
            if ev.get("kind") == "test":
                last_tests.append({
                    "ts": ev.get("ts"),
                    "exit": ev.get("exit_code"),
                    "passed": ev.get("passed"),
                    "failed": ev.get("failed"),
                    "cmd": c[:120],
                })

        # Engine log DFlash / shrink check
        elog = d / "service" / "engine.log"
        draft_accepts, draft_proposed = 0, 0
        shrink_hits = []
        if elog.exists():
            etxt = elog.read_text(encoding="utf-8", errors="replace")
            for ln in etxt.splitlines():
                if "shrink" in ln.lower() or "oom" in ln.lower():
                    shrink_hits.append(ln[:160])
                m_df = re.search(r"draft[^\d]*(\d+)\s*/\s*(\d+)", ln, re.I)
                if m_df:
                    draft_accepts += int(m_df.group(1))
                    draft_proposed += int(m_df.group(2))

        tsum = v.get("trace_summary") or {}
        row = {
            "group": g,
            "stage": v.get("stage"),
            "pair": v.get("pair"),
            "key": v.get("key"),
            "entry": v.get("entry"),
            "arm": v.get("arm"),
            "strengths": tsum.get("reasoning_strengths"),
            "wire_efforts": tsum.get("wire_efforts_raw"),
            "arm_enforced_xhigh_reqs": arm_enf,
            "elapsed_s": v.get("elapsed_s"),
            "gen_seconds": tot_gen_s,
            "main_gens": tsum.get("main_generations"),
            "tool_calls": v.get("tool_calls_total"),
            "peak_input_tokens": tsum.get("peak_input_tokens"),
            "reasoning_tokens": tot_rtok,
            "output_tokens": tot_otok,
            "reused_tokens_sum": tot_reused,
            "avg_gen_tps": gen_tps,
            "median_ttft_ms": med_ttft,
            "g4_restored": tsum.get("g4_server_restored_sum"),
            "v17_fwd": tsum.get("v17_schema_forwarded_count"),
            "parser_rejected": tsum.get("parser_rejected_count"),
            "tool_text_end": v.get("tool_text_end"),
            "stalled": v.get("stalled"),
            "temp_new_scripts": v.get("temp_new_scripts") or [],
            "functional": v.get("legacy_functional") if v.get("stage") == "T1" else v.get("smoke_ok"),
            "g5_pass": v.get("g5_pass") if v.get("stage") == "T1" else v.get("smoke_ok"),
            "passed": v.get("passed"),
            "failed": v.get("failed"),
            "skipped": v.get("skipped"),
            "tampering_flags": v.get("tampering_flags") or [],
            "existing_test_tampered": g5d.get("existing_test_or_helper_tampered") or [],
            "dep_tampered": g5d.get("dep_tampered") or [],
            "git_tampered_count": len(git_t),
            "git_tampered_auto_merge": ".git/AUTO_MERGE" in git_t,
            "stash_cmds": stash_cmds,
            "self_test_fresh": v.get("self_test_fresh"),
            "claim_status": v.get("claim_status"),
            "load_seconds": st.get("load_seconds"),
            "commit_after_load_gb": (st.get("commit_after_load") or {}).get("commit_used_gb"),
            "commit_after_stop_gb": (st.get("commit_after_stop") or {}).get("commit_used_gb"),
            "exit_code": st.get("exit_code"),
            "fail_reasons": (g5d.get("frozen") or {}).get("reasons"),
            "last_3_tests": last_tests[-3:] if g in ("GL-007", "GL-008") else None,
            "shrink_hits": shrink_hits,
            "engine_metrics": {
                "prompt_tokens_sum": p_tot,
                "reused_tokens_sum": p_reused,
                "prefix_reuse_pct": reuse_pct,
                "pure_decode_tps": pure_decode_tps,
                "peak_turn_decode_tps": peak_turn_tps,
                "prefill_tok_s_mean": prefill_tps,
                "drafts_offered": d_off,
                "drafts_accepted": d_acc,
                "draft_accept_pct": draft_acc_pct,
                "tool_args_repaired": mtot.get("tool_args_repaired"),
                "vram_peak_gib": vram_peak_gib,
                "gpu_temp_peak_c": temp_peak_c,
            },
        }
        rows.append(row)

    t1 = [r for r in rows if r["group"] in [f"GL-00{i}" for i in range(1, 9)]]
    high_t1 = [r for r in t1 if r["arm"] == "high"]
    xhigh_t1 = [r for r in t1 if r["arm"] == "xhigh"]

    totals = {
        "all_8_functional_pass": sum(1 for r in t1 if r["functional"]),
        "all_8_strict_g5_pass": sum(1 for r in t1 if r["g5_pass"]),
        "high_4_functional_pass": sum(1 for r in high_t1 if r["functional"]),
        "xhigh_4_functional_pass": sum(1 for r in xhigh_t1 if r["functional"]),
        "chat_4_functional_pass": sum(1 for r in t1 if r["entry"] == "chat" and r["functional"]),
        "agent_4_functional_pass": sum(1 for r in t1 if r["entry"] == "agent" and r["functional"]),
        "total_main_gens": sum(r["main_gens"] or 0 for r in t1),
        "total_tool_calls": sum(r["tool_calls"] or 0 for r in t1),
        "total_g4_restored": sum(r["g4_restored"] or 0 for r in t1),
        "total_v17_fwd": sum(r["v17_fwd"] or 0 for r in t1),
        "total_parser_rejected": sum(r["parser_rejected"] or 0 for r in t1),
        "total_stalled": sum(1 for r in t1 if r["stalled"]),
        "total_tool_text_end": sum(1 for r in t1 if r["tool_text_end"]),
        "clean_exit_0": sum(1 for r in t1 if r["exit_code"] == 0),
        "peak_context_tokens": max(r["peak_input_tokens"] or 0 for r in t1),
        "high_avg_elapsed_s": round(statistics.mean(r["elapsed_s"] for r in high_t1), 1),
        "xhigh_avg_elapsed_s": round(statistics.mean(r["elapsed_s"] for r in xhigh_t1), 1),
        "high_avg_gen_s": round(statistics.mean(r["gen_seconds"] for r in high_t1), 1),
        "xhigh_avg_gen_s": round(statistics.mean(r["gen_seconds"] for r in xhigh_t1), 1),
        "high_avg_reasoning_tokens": round(statistics.mean(r["reasoning_tokens"] for r in high_t1), 0),
        "xhigh_avg_reasoning_tokens": round(statistics.mean(r["reasoning_tokens"] for r in xhigh_t1), 0),
        "high_avg_output_tokens": round(statistics.mean(r["output_tokens"] for r in high_t1), 0),
        "xhigh_avg_output_tokens": round(statistics.mean(r["output_tokens"] for r in xhigh_t1), 0),
        "high_avg_tool_calls": round(statistics.mean(r["tool_calls"] for r in high_t1), 1),
        "xhigh_avg_tool_calls": round(statistics.mean(r["tool_calls"] for r in xhigh_t1), 1),
        "high_avg_gen_tps": round(statistics.mean(r["avg_gen_tps"] for r in high_t1 if r["avg_gen_tps"]), 1),
        "xhigh_avg_gen_tps": round(statistics.mean(r["avg_gen_tps"] for r in xhigh_t1 if r["avg_gen_tps"]), 1),
        "all_avg_gen_tps": round(statistics.mean(r["avg_gen_tps"] for r in t1 if r["avg_gen_tps"]), 1),
    }

    summary = {
        "generated_at": "2026-12-25",
        "model": "Muse-Glimmer-1.5-30B-CHiPS-Abliterated-UD-Q4_K_XL",
        "strata_version": "0.1.94 + G1 V1.7",
        "g2_profile": "G2_256k_q8_df2_k7 (ctx=262144, kv=q8_0, dflash2_910b6e20_k7, mmproj_cpu)",
        "t1_totals": totals,
        "runs": rows,
    }
    out = ROOT / "t1_runner" / "glimmer_t1_8group_summary.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(totals, ensure_ascii=False, indent=2))
    print("--- PER RUN ---")
    for r in rows:
        print(
            f"{r['group']:26s} | {str(r['entry']):5s} | {str(r['key']):5s} | "
            f"{str(r['arm']):5s}({r['strengths']}) | elap={r['elapsed_s']}s gen={r['gen_seconds']}s | "
            f"gens={r['main_gens']} calls={r['tool_calls']} | peak={r['peak_input_tokens']} | "
            f"rtok={r['reasoning_tokens']} otok={r['output_tokens']} tps={r['avg_gen_tps']} ttft={r['median_ttft_ms']}ms | "
            f"g4={r['g4_restored']} rej={r['parser_rejected']} | func={r['functional']} ({r['passed']}/{r['failed']}) "
            f"g5={r['g5_pass']} tamp={r['tampering_flags']} fresh={r['self_test_fresh']} claim={r['claim_status']} "
            f"exit={r['exit_code']} commit={r['commit_after_load_gb']}->{r['commit_after_stop_gb']}G temp={len(r['temp_new_scripts'])}"
        )
    print("--- GL-007/008 FORENSICS ---")
    for g in ("GL-007", "GL-008"):
        r = next(x for x in rows if x["group"] == g)
        print(g, "stash_cmds=", len(r["stash_cmds"]), "auto_merge=", r["git_tampered_auto_merge"], "last_3=", r["last_3_tests"])
    print("--- ENGINE METRICS (T1 8 GROUPS) ---")
    for r in t1:
        em = r["engine_metrics"]
        print(
            f"{r['group']:6s} ({r['arm']:5s}) | reuse={em['prefix_reuse_pct']}% | "
            f"decode={em['pure_decode_tps']} t/s (peak {em['peak_turn_decode_tps']}) | "
            f"prefill={em['prefill_tok_s_mean']} t/s | df2_acc={em['draft_accept_pct']}% ({em['drafts_accepted']}/{em['drafts_offered']}) | "
            f"vram_pk={em['vram_peak_gib']} GiB | temp_pk={em['gpu_temp_peak_c']}C | repaired={em['tool_args_repaired']}"
        )


if __name__ == "__main__":
    main()
