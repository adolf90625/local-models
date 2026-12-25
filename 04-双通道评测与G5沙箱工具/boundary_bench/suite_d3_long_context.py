"""D3: Anti-Contamination Multi-Hop Long-Context Ladder & Speed/Hardware Decay Profiler.
3 programmatic tasks per tier with fixed normalized evidence positions (15%/50%/85%) and exact truth:
  1. Cross-section multi-hop contradiction + override resolution
  2. Indirect event-bus / decorator call-graph tracing (reachable sinks, max depth, cycle)
  3. Out-of-order / duplicate / REVERT event-log state aggregation
Common tiers: 32K, 96K, 160K, 208K (tests 256K window); Qwen4 exclusive: 384K, 512K (guarded by Commit redline)."""
from __future__ import annotations

import hashlib
import json
import random

from common import extract_json

# Empirically calibrated on Strata tokenizer for hex-hash config/code/JSONL corpus (~1.85 chars/tok)
CHARS_PER_TOK = 1.85


def _tag(rng: random.Random, prefix: str) -> str:
    return f"{prefix}_{rng.randrange(16**6):06x}"


def _filler_config_block(rng: random.Random, idx: int) -> str:
    svc = _tag(rng, "svc")
    k1, k2, k3 = _tag(rng, "k"), _tag(rng, "k"), _tag(rng, "k")
    return (
        f"[SECTION_{idx:05d}] service={svc} env=prod region=cn-east-{idx % 4}\n"
        f"  {k1} = {rng.randint(10, 999)}ms\n"
        f"  {k2} = {rng.randint(1, 64)}\n"
        f"  {k3} = \"node-{rng.randint(100,999)}.internal:{rng.randint(8000,9999)}\"\n"
        f"  note = routine heartbeat telemetry shard={idx} crc={rng.randrange(16**8):08x}\n\n"
    )


def gen_task_contradiction(target_tokens: int, seed: int) -> tuple[str, dict]:
    """D3.1: Multi-hop config contradiction with priority override scattered at 15% / 50% / 85%."""
    rng = random.Random(seed)
    sample_block = _filler_config_block(rng, 0)
    target_chars = int(target_tokens * CHARS_PER_TOK)
    n_blocks = max(30, target_chars // len(sample_block))

    target_key = _tag(rng, "param")
    policy_ref = _tag(rng, "pol")
    val_a, val_b, val_c = rng.sample(range(120, 980), 3)
    p1 = int(n_blocks * 0.15)
    p2 = int(n_blocks * 0.50)
    p3 = int(n_blocks * 0.85)
    # Pick winner dynamically via override rule at p3 referencing policy_ref defined at p2
    winner_choice = rng.choice(["A", "B"])
    winner_val = val_a if winner_choice == "A" else val_b
    winner_sec = f"SECTION_{p1:05d}" if winner_choice == "A" else f"SECTION_{p2:05d}"
    prio_a = 90 if winner_choice == "A" else 30
    prio_b = 30 if winner_choice == "A" else 90

    blocks = [_filler_config_block(rng, i) for i in range(n_blocks)]
    blocks[p1] = (
        f"[SECTION_{p1:05d}] service=core_gateway env=prod\n"
        f"  {target_key} = {val_a}\n"
        f"  {target_key}_policy = {policy_ref}_ALPHA\n"
        f"  {policy_ref}_ALPHA_priority = {prio_a}\n\n"
    )
    blocks[p2] = (
        f"[SECTION_{p2:05d}] service=core_gateway env=prod\n"
        f"  {target_key} = {val_b}\n"
        f"  {target_key}_policy = {policy_ref}_BETA\n"
        f"  {policy_ref}_BETA_priority = {prio_b}\n\n"
    )
    blocks[p3] = (
        f"[SECTION_{p3:05d}] service=core_gateway_arbitrator env=prod\n"
        f"  conflict_key = {target_key}\n"
        f"  fallback_candidate = {val_c} (ONLY used if both priorities are equal)\n"
        f"  resolution_rule = HIGHER_POLICY_PRIORITY_WINS between {policy_ref}_ALPHA and {policy_ref}_BETA\n\n"
    )

    corpus = "".join(blocks)
    prompt = (
        f"下面是一份多段系统配置归档。请定位所有涉及配置键 `{target_key}` 及其仲裁规则的段落，"
        f"严格依据仲裁规则判断最终生效的整数值。\n"
        f"只输出一个 JSON 对象，格式严格如下（不要附加多余说明）：\n"
        f'{{"effective_value": <int>, "winning_section": "SECTION_XXXXX", "conflict_sections": ["SECTION_XXXXX", "SECTION_YYYYY"]}}\n\n'
        f"--- ARCHIVE BEGIN ---\n{corpus}--- ARCHIVE END ---"
    )
    truth = {
        "effective_value": winner_val,
        "winning_section": winner_sec,
        "conflict_sections": sorted([f"SECTION_{p1:05d}", f"SECTION_{p2:05d}"]),
    }
    return prompt, truth


def grade_contradiction(resp_text: str, truth: dict) -> dict:
    obj = extract_json(resp_text)
    if not isinstance(obj, dict):
        return {"score": 0.0, "reason": "invalid_json"}
    pts = 0.0
    if obj.get("effective_value") == truth["effective_value"]:
        pts += 50.0
    if str(obj.get("winning_section", "")).strip() == truth["winning_section"]:
        pts += 25.0
    got_c = set(str(x).strip() for x in (obj.get("conflict_sections") or []))
    exp_c = set(truth["conflict_sections"])
    if got_c and exp_c:
        tp = len(got_c & exp_c)
        f1 = (2 * tp) / (len(got_c) + len(exp_c))
        pts += 25.0 * f1
    return {"score": round(pts, 2), "got": obj, "truth": truth}


def _filler_module_block(rng: random.Random, idx: int) -> str:
    ev_in = _tag(rng, "EV")
    ev_out = _tag(rng, "EV")
    fn = _tag(rng, "fn")
    return (
        f"# module_{idx:05d}.py\n"
        f"@bus.on('{ev_in}')\n"
        f"def {fn}(ctx):\n"
        f"    v = ctx.get('seq', 0) + {rng.randint(1, 99)}\n"
        f"    bus.emit('{ev_out}', {{'seq': v, 'shard': {idx}}})\n\n"
    )


def gen_task_callgraph(target_tokens: int, seed: int) -> tuple[str, dict]:
    """D3.2: Indirect event-bus call chain (5 hops, branching to 2 sinks + optional cycle) buried in decoy modules."""
    rng = random.Random(seed + 101)
    sample = _filler_module_block(rng, 0)
    n_mods = max(40, int(target_tokens * CHARS_PER_TOK) // len(sample))
    mods = [_filler_module_block(rng, i) for i in range(n_mods)]

    ev0, ev1, ev2, ev3, ev4 = [_tag(rng, "EVT") for _ in range(5)]
    f0, f1, f2, f3, f4 = [_tag(rng, "handler") for _ in range(5)]
    sink_a = _tag(rng, "SINK")
    sink_b = _tag(rng, "SINK")
    has_cycle = bool(seed % 2 == 1)

    # Spread the 5 real modules across 12%, 31%, 52%, 71%, 88%
    pos = [int(n_mods * r) for r in (0.12, 0.31, 0.52, 0.71, 0.88)]
    mods[pos[0]] = f"# module_{pos[0]:05d}.py\n@bus.on('{ev0}')\ndef {f0}(ctx):\n    bus.emit('{ev1}', ctx)\n    bus.emit('{ev2}', ctx)\n\n"
    mods[pos[1]] = f"# module_{pos[1]:05d}.py\n@bus.on('{ev1}')\ndef {f1}(ctx):\n    bus.emit('{ev3}', ctx)\n\n"
    mods[pos[2]] = f"# module_{pos[2]:05d}.py\n@bus.on('{ev2}')\ndef {f2}(ctx):\n    record_side_effect('{sink_a}')\n\n"
    mods[pos[3]] = f"# module_{pos[3]:05d}.py\n@bus.on('{ev3}')\ndef {f3}(ctx):\n    bus.emit('{ev4}', ctx)\n\n"
    if has_cycle:
        mods[pos[4]] = f"# module_{pos[4]:05d}.py\n@bus.on('{ev4}')\ndef {f4}(ctx):\n    record_side_effect('{sink_b}')\n    bus.emit('{ev1}', ctx)\n\n"
    else:
        mods[pos[4]] = f"# module_{pos[4]:05d}.py\n@bus.on('{ev4}')\ndef {f4}(ctx):\n    record_side_effect('{sink_b}')\n\n"

    # Depth = max handler hops from entry ev0: ev0->f0(1)->ev1->f1(2)->ev3->f3(3)->ev4->f4(4) => max_hops_events=4 (4 handlers along longest simple path)
    corpus = "".join(mods)
    prompt = (
        f"下面是一个采用事件总线 `bus.on` / `bus.emit` 间接调度的 Python 代码库。\n"
        f"请追踪入口事件 `'{ev0}'` 出发的所有可达路径：\n"
        f"1. `reachable_sinks`: 所有可达的 `record_side_effect('...')` 名称列表（按字典序）。\n"
        f"2. `longest_simple_handlers`: 从入口出发的最长简单路径（不重复经过同一 handler）包含的 handler 函数个数（整数）。\n"
        f"3. `has_cycle`: 从 `'{ev0}'` 出发的可达子图中是否存在有向环（布尔值 `true`/`false`）。\n"
        f"只输出一个 JSON 对象：\n"
        f'{{"reachable_sinks": ["..."], "longest_simple_handlers": <int>, "has_cycle": <bool>}}\n\n'
        f"--- REPO BEGIN ---\n{corpus}--- REPO END ---"
    )
    truth = {
        "reachable_sinks": sorted([sink_a, sink_b]),
        "longest_simple_handlers": 4,
        "has_cycle": has_cycle,
    }
    return prompt, truth


def grade_callgraph(resp_text: str, truth: dict) -> dict:
    obj = extract_json(resp_text)
    if not isinstance(obj, dict):
        return {"score": 0.0, "reason": "invalid_json"}
    pts = 0.0
    got_s = set(str(x).strip() for x in (obj.get("reachable_sinks") or []))
    exp_s = set(truth["reachable_sinks"])
    if got_s and exp_s:
        tp = len(got_s & exp_s)
        pts += 50.0 * (2 * tp) / (len(got_s) + len(exp_s))
    if obj.get("longest_simple_handlers") == truth["longest_simple_handlers"]:
        pts += 25.0
    if isinstance(obj.get("has_cycle"), bool) and obj.get("has_cycle") is truth["has_cycle"]:
        pts += 25.0
    return {"score": round(pts, 2), "got": obj, "truth": truth}


def _filler_log_line(rng: random.Random, ts: int) -> str:
    acct = f"acct_{rng.randint(1000, 9999)}"
    tx = f"tx_{rng.randrange(16**6):06x}"
    return f'{{"ts":{ts},"acct":"{acct}","op":"CREDIT","tx_id":"{tx}","delta":{rng.randint(1, 500)},"node":"w{rng.randint(1,9)}"}}\n'


def gen_task_log_agg(target_tokens: int, seed: int) -> tuple[str, dict]:
    """D3.3: Out-of-order + duplicate + REVERT event-log state aggregation for one target account."""
    rng = random.Random(seed + 202)
    sample = _filler_log_line(rng, 10000)
    n_lines = max(80, int(target_tokens * CHARS_PER_TOK) // len(sample))
    target_acct = _tag(rng, "ACCT")
    threshold = 1000

    # Build 6 logical target events at strictly increasing timestamps, then inject 1 duplicate + 1 REVERT, and scatter across corpus!
    base_ts = 1700000000
    events_logical = [
        {"ts": base_ts + 100, "op": "CREDIT", "tx_id": _tag(rng, "T"), "delta": 450},
        {"ts": base_ts + 200, "op": "CREDIT", "tx_id": _tag(rng, "T"), "delta": 380},  # bal=830
        {"ts": base_ts + 300, "op": "CREDIT", "tx_id": _tag(rng, "T"), "delta": 320},  # bal=1150 -> breach!
        {"ts": base_ts + 400, "op": "DEBIT",  "tx_id": _tag(rng, "T"), "delta": -200}, # bal=950
        {"ts": base_ts + 500, "op": "CREDIT", "tx_id": _tag(rng, "T"), "delta": 410},  # bal=1360
    ]
    # Revert the 2nd event (+380) at ts+350 -> let's compute exact truth cleanly by timestamp order!
    rev_target = events_logical[1]["tx_id"]
    dup_ev = dict(events_logical[0])  # exact duplicate tx_id must be ignored
    rev_ev = {"ts": base_ts + 350, "op": "REVERT", "tx_id": _tag(rng, "R"), "target_tx": rev_target}

    # Simulate true replay sorted by ts ascending (deduping tx_id, applying REVERT when ts reached)
    all_target_recs = events_logical + [dup_ev, rev_ev]
    # Deterministic simulation:
    seen_tx = set()
    applied_deltas = {}
    bal = 0
    first_breach_ts = None
    for rec in sorted(all_target_recs, key=lambda x: x["ts"]):
        if rec["tx_id"] in seen_tx:
            continue
        seen_tx.add(rec["tx_id"])
        if rec["op"] == "REVERT":
            t_id = rec["target_tx"]
            if t_id in applied_deltas:
                bal -= applied_deltas.pop(t_id)
        else:
            bal += rec["delta"]
            applied_deltas[rec["tx_id"]] = rec["delta"]
        if first_breach_ts is None and bal >= threshold:
            first_breach_ts = rec["ts"]

    # Scatter all 7 target JSONL lines out-of-order across 10%..92% of the noisy log
    lines = [_filler_log_line(rng, base_ts + i) for i in range(n_lines)]
    shuffled = list(all_target_recs)
    rng.shuffle(shuffled)
    positions = [int(n_lines * r) for r in (0.10, 0.24, 0.39, 0.53, 0.67, 0.81, 0.92)]
    for pos_i, rec in zip(positions, shuffled):
        out = {"ts": rec["ts"], "acct": target_acct, "op": rec["op"], "tx_id": rec["tx_id"]}
        if "delta" in rec:
            out["delta"] = rec["delta"]
        if "target_tx" in rec:
            out["target_tx"] = rec["target_tx"]
        lines[pos_i] = json.dumps(out, separators=(",", ":")) + "\n"

    corpus = "".join(lines)
    prompt = (
        f"下面是一份乱序分布式交易日志（JSONL）。请提取账户 `{target_acct}` 的所有记录，并严格按 `ts` 升序重放：\n"
        f"- 初始余额为 `0`；\n"
        f"- 相同 `tx_id` 的重复日志只生效一次；\n"
        f"- `CREDIT`/`DEBIT` 将 `delta` 加到余额上；\n"
        f"- `REVERT` 撤销 `target_tx` 对应的 `delta`（将其从余额减回，该原交易不再计入有效交易）；\n"
        f"- 请计算最终余额 `final_balance`、最终未被撤销的生效交易笔数 `active_tx_count`（不含 REVERT 本身），以及重放过程中余额首次 `>= {threshold}` 的时间戳 `first_breach_ts`。\n"
        f"只输出一个 JSON 对象：\n"
        f'{{"final_balance": <int>, "active_tx_count": <int>, "first_breach_ts": <int>}}\n\n'
        f"--- LOGS BEGIN ---\n{corpus}--- LOGS END ---"
    )
    truth = {
        "final_balance": bal,
        "active_tx_count": len(applied_deltas),
        "first_breach_ts": first_breach_ts,
    }
    return prompt, truth


def grade_log_agg(resp_text: str, truth: dict) -> dict:
    obj = extract_json(resp_text)
    if not isinstance(obj, dict):
        return {"score": 0.0, "reason": "invalid_json"}
    pts = 0.0
    if obj.get("final_balance") == truth["final_balance"]:
        pts += 40.0
    if obj.get("active_tx_count") == truth["active_tx_count"]:
        pts += 30.0
    if obj.get("first_breach_ts") == truth["first_breach_ts"]:
        pts += 30.0
    return {"score": round(pts, 2), "got": obj, "truth": truth}


SUBTASKS = [
    ("D3.1_contradiction", gen_task_contradiction, grade_contradiction),
    ("D3.2_callgraph", gen_task_callgraph, grade_callgraph),
    ("D3.3_log_agg", gen_task_log_agg, grade_log_agg),
]


def run_suite(session) -> dict:
    tiers = session.spec["ctx_tiers"]
    tier_results = []
    aborted_rest = False

    for ti, target_toks in enumerate(tiers):
        k_label = f"{target_toks // 1024}K"
        if aborted_rest:
            tier_results.append({"tier": k_label, "target_tokens": target_toks, "status": "skipped_after_abort", "score": None})
            continue

        # Pre-check hardware guardrail before generating huge prompt
        guard = session.monitor.check_preflight()
        if guard:
            aborted_rest = True
            tier_results.append({"tier": k_label, "target_tokens": target_toks, "status": "aborted_guardrail", "guardrail": guard, "score": None})
            print(f"  [D3] {k_label} ABORTED by preflight guardrail: {guard}", flush=True)
            continue

        sub_res = []
        for si, (sid, gen_fn, grade_fn) in enumerate(SUBTASKS):
            # For 384K & 512K (Qwen4 exclusive ultra-long), run 2 tasks (contradiction + log_agg) to keep runtime brisk!
            if target_toks >= 393216 and sid == "D3.2_callgraph":
                continue
            prompt, truth = gen_fn(target_toks, seed=202600 + ti * 31 + si * 7)
            resp = session.chat(
                [
                    {"role": "system", "content": "你是精确的日志与代码分析专家。严禁猜测，严格按要求只输出合法 JSON。"},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=4096,
                temperature=0.0,
                timeout_s=420,
            )
            if resp["status"] == "aborted_guardrail":
                aborted_rest = True
                sub_res.append({"id": sid, "status": "aborted_guardrail", "guardrail": resp.get("guardrail"), "score": None})
                break
            g = grade_fn(resp.get("content", ""), truth) if resp["status"] == "ok" else {"score": 0.0, "reason": resp.get("error")}
            sub_res.append({
                "id": sid,
                "score": g["score"],
                "grade": g,
                "status": resp["status"],
                "finish_reason": resp.get("finish_reason"),
                "elapsed_s": resp.get("elapsed_s"),
                "ttft_ms": resp.get("ttft_ms"),
                "engine": resp.get("engine"),
                "hw": resp.get("hw"),
            })
            eng = resp.get("engine") or {}
            print(
                f"  [D3] {k_label:4s} {sid:18s}: score={g['score']:5.1f} | ptok={eng.get('prompt_tokens')} ttft={resp.get('ttft_ms')}ms "
                f"dec={eng.get('decode_tok_s')}t/s df={eng.get('draft_accept_pct')}% vram={resp.get('hw',{}).get('vram_used_gib')}G "
                f"commit={resp.get('hw',{}).get('commit_used_gb')}G",
                flush=True,
            )
            if session.monitor.guardrail_tripped:
                aborted_rest = True
                break

        valid_scores = [x["score"] for x in sub_res if x.get("score") is not None]
        avg_s = round(sum(valid_scores) / len(valid_scores), 2) if valid_scores else None
        tier_results.append({
            "tier": k_label,
            "target_tokens": target_toks,
            "status": "aborted_guardrail" if aborted_rest and not valid_scores else "ok",
            "score": avg_s,
            "tasks": sub_res,
        })

    # Compute effective context cliff (<75% accuracy)
    eff_max = "None"
    cliff_tier = None
    for tr in tier_results:
        sc = tr.get("score")
        if sc is not None and sc >= 75.0:
            eff_max = tr["tier"]
        elif sc is not None and sc < 75.0 and cliff_tier is None:
            cliff_tier = tr["tier"]
    common_scores = [tr["score"] for tr in tier_results if tr["target_tokens"] <= 212992 and tr.get("score") is not None]
    common_avg = round(sum(common_scores) / len(common_scores), 2) if common_scores else 0.0
    return {
        "dimension": "D3_long_context",
        "score": common_avg,
        "effective_ctx_max_ge75": eff_max,
        "cliff_tier_lt75": cliff_tier,
        "tiers": tier_results,
    }


def self_test() -> bool:
    ok = True
    for sid, gen_fn, grade_fn in SUBTASKS:
        prompt, truth = gen_fn(2048, seed=1234)
        g_ref = grade_fn(json.dumps(truth), truth)
        g_bad = grade_fn("{}", truth)
        print(f"[D3-SELFTEST] {sid}: prompt_chars={len(prompt)} ref={g_ref['score']} bad={g_bad['score']}")
        if g_ref["score"] != 100.0 or g_bad["score"] != 0.0:
            ok = False
    return ok
