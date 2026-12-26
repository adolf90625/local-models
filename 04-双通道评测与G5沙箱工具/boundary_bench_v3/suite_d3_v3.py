"""D3-V3 Apex Zero-Tag Uniform-Noise Global Long-Context Reasoning & Decay Curves.
Eliminates ALL V2 namespace hints: every signal line and every noise line shares the EXACT same
uniform log schema (`[TS] evt=XXXXXX kind=... src=... dst=... k=... v=... tag=...`) with isomorphic
twin distractors and zero topic delimiters.
Tasks per tier (64K / 128K / 192K / 230K; plus 450K / 750K / 900K on Qwen4):
- D3.1_alias_ledger: Multi-hop account alias renames (A->B->C) + interleaved credits/debits + event-ID voids
  amidst thousands of identical-schema noise transactions + an isomorphic twin account!
- D3.2_shadow_graph_80: 80-module directed dependency graph with late SHADOW edge replacements/deletions +
  decoy cycle -> exact shortest-weight path from target root to target sink after chronological replay!
- D3.3_expr_policy_36: 36 scattered conditional policy rules for target policy domain + late prio_set/revoke
  mutations amidst hundreds of identical-schema decoy policy domains -> exact winning rule, action & priority!"""
from __future__ import annotations

import heapq
import json
import random

from common_v3 import FAIL_CTX, FAIL_TRUNC, extract_json

# Calibrated empirically for uniform key=val log lines on Qwen/Glimmer digit-splitting tokenizers (~1.56 chars/tok -> 230K lands at ~225K real tokens inside 256K!)
CHARS_PER_TOK = 1.56


def _interleave_uniform(signals: list[str], target_chars: int, rng: random.Random, make_noise) -> str:
    sig_len = sum(len(s) + 1 for s in signals)
    rem = max(0, target_chars - sig_len)
    sample_n = make_noise(0)
    n_noise = max(30, rem // max(1, len(sample_n) + 1))
    total_slots = len(signals) + n_noise
    step = total_slots / max(1, len(signals))
    # Spread signals evenly from ~4% to ~96% of context with slight deterministic jitter
    sig_positions = set()
    for i in range(len(signals)):
        base_p = int(round((i + 0.5) * step))
        jit = rng.randint(-max(1, int(step * 0.12)), max(1, int(step * 0.12))) if step > 10 else 0
        pos = max(0, min(total_slots - 1, base_p + jit))
        while pos in sig_positions and pos < total_slots - 1:
            pos += 1
        sig_positions.add(pos)
    ordered_pos = sorted(sig_positions)
    pos_to_sig = {p: signals[i] for i, p in enumerate(ordered_pos[:len(signals)])}

    out = []
    ni = 0
    for pos in range(total_slots):
        if pos in pos_to_sig:
            out.append(pos_to_sig[pos])
        else:
            out.append(make_noise(ni))
            ni += 1
    return "\n".join(out)


def _fmt_ts(seq: int) -> str:
    hh = (seq // 3600) % 24
    mm = (seq // 60) % 60
    ss = seq % 60
    return f"2026-12-26T{hh:02d}:{mm:02d}:{ss:02d}Z"


# ---- D3.1: Zero-Tag Multi-Hop Account Alias + Event-ID Void Ledger ----
def build_d3_1(target_tokens: int, seed: int = 31001) -> tuple[str, dict]:
    rng = random.Random(seed + target_tokens)
    tier_var = (target_tokens // 32768) % 7 + 1
    a0 = f"acc_{4100 + tier_var * 13}"
    a1 = f"acc_{6200 + tier_var * 17}"
    a2 = f"acc_{8300 + tier_var * 19}"
    twin0 = f"acc_{4101 + tier_var * 13}"  # isomorphic twin distractor!
    twin1 = f"acc_{6201 + tier_var * 17}"
    reserved = {a0, a1, a2, twin0, twin1}

    # Build chronological event list for target account chain (initial balance = 1000)
    # Events carry monotonic seq IDs; voids reference an earlier evt ID!
    seq_base = 100000 + tier_var * 500
    evs = [
        (seq_base + 10, "TX",    a0, "vault", "credit", 350 + tier_var * 10, "ch=wire"),
        (seq_base + 22, "TX",    a0, "vault", "debit",  120,                 "ch=ach"),   # WILL BE VOIDED
        (seq_base + 35, "TX",    a0, "vault", "credit", 210,                 "ch=wire"),
        (seq_base + 48, "ALIAS", a0, a1,      "rename", 1,                   "ch=mig"),   # a0 -> a1
        (seq_base + 61, "TX",    a1, "vault", "debit",  180 + tier_var * 5,  "ch=card"),
        (seq_base + 74, "TX",    a1, "vault", "credit", 440,                 "ch=wire"),  # WILL BE VOIDED
        (seq_base + 89, "REV",   a1, f"{seq_base + 22:06d}", "void", 0,      "ch=adj"),   # voids debit 120
        (seq_base + 103,"TX",    a1, "vault", "credit", 160,                 "ch=ach"),
        (seq_base + 118,"ALIAS", a1, a2,      "rename", 1,                   "ch=mig"),   # a1 -> a2
        (seq_base + 131,"TX",    a2, "vault", "debit",  95,                  "ch=card"),
        (seq_base + 146,"REV",   a2, f"{seq_base + 74:06d}", "void", 0,      "ch=adj"),   # voids credit 440
        (seq_base + 162,"TX",    a2, "vault", "credit", 275 + tier_var * 7,  "ch=wire"),
        (seq_base + 178,"TX",    a2, "vault", "debit",  110,                 "ch=ach"),
    ]
    # Twin distractor events with nearly identical structure and IDs!
    twin_evs = [
        (seq_base + 15, "TX",    twin0, "vault", "credit", 900, "ch=wire"),
        (seq_base + 50, "ALIAS", twin0, twin1,   "rename", 1,   "ch=mig"),
        (seq_base + 92, "TX",    twin1, "vault", "debit",  333, "ch=card"),
        (seq_base + 140,"TX",    twin1, "vault", "credit", 512, "ch=ach"),
    ]

    # Exact reference computation
    voided = {dst for _, kind, _, dst, k, _, _ in evs if kind == "REV" and k == "void"}
    bal = 1000
    applied_tx = 0
    for seq, kind, src, dst, k, val, _ in evs:
        if kind == "TX":
            if f"{seq:06d}" in voided:
                continue
            if k == "credit":
                bal += val
                applied_tx += 1
            elif k == "debit":
                bal -= val
                applied_tx += 1
    truth = {
        "final_alias": a2,
        "net_balance": bal,
        "applied_tx_count": applied_tx,
        "voided_evts": sorted(voided),
    }

    combined = sorted(evs + twin_evs, key=lambda x: x[0])
    sig_lines = [
        f"[{_fmt_ts(seq)}] evt={seq:06d} kind={kind} src={src} dst={dst} k={k} v={val} tag={tag}"
        for seq, kind, src, dst, k, val, tag in combined
    ]

    def make_noise(idx: int) -> str:
        nseq = 300000 + idx
        knd = ("TX", "TX", "TX", "ALIAS", "REV")[idx % 5]
        s_id = f"acc_{1000 + (idx * 37) % 2900}"
        while s_id in reserved:
            s_id = f"acc_{1000 + ((idx * 37 + 13) % 2900)}"
        if knd == "TX":
            op = "credit" if idx % 2 == 0 else "debit"
            return f"[{_fmt_ts(nseq)}] evt={nseq:06d} kind=TX src={s_id} dst=vault k={op} v={50 + (idx * 19) % 700} tag=ch=ach"
        if knd == "ALIAS":
            d_id = f"acc_{7000 + (idx * 23) % 1200}"
            while d_id in reserved:
                d_id = f"acc_{7000 + ((idx * 23 + 7) % 1200)}"
            return f"[{_fmt_ts(nseq)}] evt={nseq:06d} kind=ALIAS src={s_id} dst={d_id} k=rename v=1 tag=ch=mig"
        return f"[{_fmt_ts(nseq)}] evt={nseq:06d} kind=REV src={s_id} dst={299000 + (idx % 900):06d} k=void v=0 tag=ch=adj"

    body = _interleave_uniform(sig_lines, int(target_tokens * CHARS_PER_TOK * 0.95), rng, make_noise)
    prompt = (
        f"Below is a uniform audit event stream. Track the single account chain starting at `{a0}` (initial balance = `1000`).\n"
        f"Rules:\n"
        f"1. Follow `kind=ALIAS k=rename` transitions sequentially (`src -> dst`) to track the account across every rename.\n"
        f"2. Ignore all other accounts (including near-duplicate IDs!).\n"
        f"3. Apply `kind=TX` (`k=credit` adds `v`, `k=debit` subtracts `v`) for any active alias in `{a0}`'s chain.\n"
        f"4. If a later `kind=REV k=void` on the tracked chain references `dst=<evt_id>`, that earlier TX is completely cancelled (excluded from both `net_balance` and `applied_tx_count`).\n"
        f"Return ONLY valid JSON: "
        '{"final_alias": "acc_...", "net_balance": int, "applied_tx_count": int, "voided_evts": ["......", ...]}\n\n'
        + body
    )
    return prompt, truth


def grade_d3_1(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict):
        return {"score": 0.0, "error": "bad_json"}
    pts = 0.0
    if str(obj.get("final_alias", "")).strip() == truth["final_alias"]:
        pts += 20.0
    if obj.get("net_balance") == truth["net_balance"]:
        pts += 45.0
    if obj.get("applied_tx_count") == truth["applied_tx_count"]:
        pts += 15.0
    got_v = sorted(str(x).strip() for x in (obj.get("voided_evts") or [])) if isinstance(obj.get("voided_evts"), list) else []
    if got_v == truth["voided_evts"]:
        pts += 20.0
    return {"score": round(pts, 2), "exact": pts == 100.0, "got": obj, "exp": truth}


# ---- D3.2: 80-Module Dynamic Dependency & Shadow-Override Shortest-Path Graph ----
def build_d3_2(target_tokens: int, seed: int = 32001) -> tuple[str, dict]:
    rng = random.Random(seed + target_tokens)
    tv = (target_tokens // 32768) % 6 + 1
    # 8 tracked nodes inside an 80-module ocean (mod_00..mod_79)
    root = f"mod_{tv:02d}"
    n_a  = f"mod_{10 + tv:02d}"
    n_b  = f"mod_{20 + tv:02d}"
    n_c  = f"mod_{30 + tv:02d}"
    n_d  = f"mod_{40 + tv:02d}"
    n_e  = f"mod_{50 + tv:02d}"
    sink = f"mod_{70 + tv:02d}"
    tracked = {root, n_a, n_b, n_c, n_d, n_e, sink}

    # Chronological graph mutations:
    # Initial seemingly-shortest path: root -> n_a (4) -> sink (5) = 9  [BROKEN later by SHADOW delete!]
    # Decoy cycle: root -> n_b (3) -> n_c (4) -> n_b (2)
    # Initial alternate: root -> n_b (3) -> n_d (14) -> sink (6) = 23
    # Late SHADOW replaces n_b -> n_d with n_b -> n_e (weight 5), and n_e -> sink (weight 7) => root->n_b->n_e->sink = 3+5+7 = 15!
    # Also another valid path: root -> n_a (4) -> n_c (6) -> n_d (5) -> sink (6) = 21!
    w1 = 3 + tv
    w2 = 4 + tv
    w3 = 5 + tv
    seq0 = 200000 + tv * 400
    g_evs = [
        (seq0 + 10, "DEP",    root, n_a,  "weight", w2,     "rel=v1"),
        (seq0 + 21, "DEP",    n_a,  sink, "weight", 4,      "rel=v1"),   # WILL BE REMOVED by SHADOW v=NONE!
        (seq0 + 34, "DEP",    root, n_b,  "weight", w1,     "rel=v1"),
        (seq0 + 47, "DEP",    n_b,  n_c,  "weight", 9,      "rel=v1"),
        (seq0 + 59, "DEP",    n_c,  n_b,  "weight", 2,      "rel=v1"),   # cycle trap!
        (seq0 + 72, "DEP",    n_a,  n_c,  "weight", 8,      "rel=v1"),
        (seq0 + 84, "DEP",    n_c,  n_d,  "weight", 9,      "rel=v1"),
        (seq0 + 96, "DEP",    n_b,  n_d,  "weight", 16,     "rel=v1"),   # WILL BE REPLACED by SHADOW -> n_e (w=w3)!
        (seq0 + 108,"DEP",    n_d,  sink, "weight", 6,      "rel=v1"),
        (seq0 + 121,"DEP",    n_e,  sink, "weight", 7,      "rel=v1"),
        (seq0 + 135,"SHADOW", n_a,  sink, "replace","NONE", "w=0"),      # removes n_a -> sink!
        (seq0 + 149,"SHADOW", n_b,  n_d,  "replace",n_e,    f"w={w3}"),  # replaces n_b->n_d with n_b->n_e weight w3!
        (seq0 + 164,"DEP",    n_a,  n_e,  "weight", 15,     "rel=v2"),   # slower path root->n_a->n_e->sink = w2+15+7
    ]

    # Reference Dijkstra after exact chronological replay
    edges: dict[str, dict[str, int]] = {}
    for _, kind, src, dst, k, val, tag in sorted(g_evs, key=lambda x: x[0]):
        if kind == "DEP":
            edges.setdefault(src, {})[dst] = int(val)
        elif kind == "SHADOW":
            edges.setdefault(src, {}).pop(dst, None)
            if val != "NONE":
                w_new = int(tag.split("=")[1])
                edges.setdefault(src, {})[str(val)] = w_new

    pq = [(0, root, [root])]
    best_dist = {root: 0}
    best_path = None
    best_cost = None
    while pq:
        d, u, path = heapq.heappop(pq)
        if d > best_dist.get(u, 10**9):
            continue
        if u == sink:
            best_cost, best_path = d, path
            break
        for v_n, w in edges.get(u, {}).items():
            nd = d + w
            if nd < best_dist.get(v_n, 10**9):
                best_dist[v_n] = nd
                heapq.heappush(pq, (nd, v_n, path + [v_n]))

    assert best_path == [root, n_b, n_e, sink], f"Unexpected graph oracle: {best_path} cost={best_cost}"
    truth = {"shortest_cost": best_cost, "path": best_path}

    sig_lines = [
        f"[{_fmt_ts(seq)}] evt={seq:06d} kind={kind} src={src} dst={dst} k={k} v={val} tag={tag}"
        for seq, kind, src, dst, k, val, tag in g_evs
    ]
    noise_mods = [f"mod_{i:02d}" for i in range(80) if f"mod_{i:02d}" not in tracked]

    def make_noise(idx: int) -> str:
        nseq = 400000 + idx
        u = noise_mods[(idx * 7) % len(noise_mods)]
        v = noise_mods[(idx * 13 + 3) % len(noise_mods)]
        if u == v:
            v = noise_mods[(idx * 13 + 5) % len(noise_mods)]
        if idx % 6 == 0:
            rep = "NONE" if idx % 12 == 0 else noise_mods[(idx * 19 + 1) % len(noise_mods)]
            return f"[{_fmt_ts(nseq)}] evt={nseq:06d} kind=SHADOW src={u} dst={v} k=replace v={rep} tag=w={3 + (idx % 14)}"
        return f"[{_fmt_ts(nseq)}] evt={nseq:06d} kind=DEP src={u} dst={v} k=weight v={2 + (idx % 18)} tag=rel=v1"

    body = _interleave_uniform(sig_lines, int(target_tokens * CHARS_PER_TOK * 0.95), rng, make_noise)
    prompt = (
        f"Below is a uniform 80-module dependency event stream (`mod_00`..`mod_79`). Replay all `DEP` and `SHADOW` events in ascending `evt` order:\n"
        f"- `kind=DEP src=A dst=B k=weight v=W`: adds/updates directed edge `A -> B` with weight `W`.\n"
        f"- `kind=SHADOW src=A dst=B k=replace v=NONE`: deletes edge `A -> B`.\n"
        f"- `kind=SHADOW src=A dst=B k=replace v=C tag=w=W`: deletes edge `A -> B` and adds/updates directed edge `A -> C` with weight `W`.\n"
        f"After replaying the ENTIRE stream, find the unique minimum-total-weight directed path from `{root}` to `{sink}`.\n"
        f"Return ONLY valid JSON: "
        '{"shortest_cost": int, "path": ["mod_..", ..., "mod_.."]}\n\n'
        + body
    )
    return prompt, truth


def grade_d3_2(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict):
        return {"score": 0.0, "error": "bad_json"}
    pts = 0.0
    if obj.get("shortest_cost") == truth["shortest_cost"]:
        pts += 45.0
    got_p = [str(x).strip() for x in (obj.get("path") or [])] if isinstance(obj.get("path"), list) else []
    if got_p == truth["path"]:
        pts += 55.0
    elif got_p and got_p[0] == truth["path"][0] and got_p[-1] == truth["path"][-1]:
        inter = len(set(got_p) & set(truth["path"])) / max(1, len(set(got_p) | set(truth["path"])))
        pts += round(20.0 * inter, 2)
    return {"score": round(pts, 2), "exact": pts == 100.0, "got": obj, "exp": truth}


# ---- D3.3: 36-Rule Scattered Expression Policy Engine with Revoke & Priority Override ----
def build_d3_3(target_tokens: int, seed: int = 33001) -> tuple[str, dict]:
    rng = random.Random(seed + target_tokens)
    tv = (target_tokens // 32768) % 5 + 1
    dom = f"pol_{510 + tv * 7}"
    twin_dom = f"pol_{511 + tv * 7}"  # near-duplicate decoy domain!
    ctx = {"tier": 2 + (tv % 3), "region": ["ap", "eu", "us"][tv % 3], "risk": 62 + tv * 4, "mfa": 1}

    # Generate 36 rules for `dom`:
    # - 28 non-matching rules (different region, higher tier, mfa==0, or risk threshold outside ctx)
    # - 8 matching rules with distinct priorities; the initially highest matching rule gets REVOKED later,
    #   and a mid-priority matching rule gets bumped via `kind=REV k=prio_set` to become the unique winner!
    seq0 = 500000 + tv * 300
    rules_spec = []
    other_regions = [r for r in ("ap", "eu", "us") if r != ctx["region"]]
    for i in range(1, 37):
        rid = f"R{i:02d}"
        if i == 7:
            # Matching rule, initially prio=92 -> WILL BE REVOKED!
            cond = f"tier>={ctx['tier']} AND risk>={ctx['risk'] - 5} AND mfa==1"
            prio, act = 92, "DENY"
        elif i == 14:
            # Matching rule, initially prio=78 -> stays valid, runner-up!
            cond = f"region=={ctx['region']} AND risk>50 AND mfa==1"
            prio, act = 78, "ALLOW"
        elif i == 23:
            # Matching rule, initially prio=61 -> WILL BE BUMPED to prio=88 via prio_set -> UNIQUE WINNER!
            cond = f"tier=={ctx['tier']} AND region=={ctx['region']} AND risk<={ctx['risk'] + 8}"
            prio, act = 61, "STEP_UP"
        elif i == 31:
            # Matching rule, initially prio=85 -> WILL BE REVOKED!
            cond = f"risk>={ctx['risk']} AND mfa==1"
            prio, act = 85, "ALLOW"
        elif i in (4, 19, 28, 35):
            # Lower-priority matching rules (prio 20..50)
            cond = f"tier>=1 AND mfa==1 AND risk>30"
            prio, act = 20 + (i % 4) * 7, ("ALLOW", "DENY", "STEP_UP")[i % 3]
        else:
            # Non-matching rule (fails at least one clause!)
            mode = i % 4
            if mode == 0:
                cond = f"region=={other_regions[i % 2]} AND risk>40 AND mfa==1"
            elif mode == 1:
                cond = f"tier>={ctx['tier'] + 2} AND mfa==1"
            elif mode == 2:
                cond = f"risk>={ctx['risk'] + 15} AND region=={ctx['region']}"
            else:
                cond = f"tier>={ctx['tier']} AND mfa==0 AND risk>20"
            prio, act = 55 + (i * 3) % 44, ("ALLOW", "DENY", "STEP_UP")[i % 3]
        rules_spec.append((rid, cond, prio, act))

    rng.shuffle(rules_spec)
    sig_evs = []
    cur_seq = seq0 + 10
    for rid, cond, prio, act in rules_spec:
        sig_evs.append((cur_seq, "RULE", dom, rid, "cond", f'"{cond}"', f"prio={prio};act={act}"))
        cur_seq += 12
    # Add twin domain decoy rules with prio=99 matching ctx!
    sig_evs.append((cur_seq + 3, "RULE", twin_dom, "R01", "cond", f'"tier>={ctx["tier"]} AND mfa==1"', "prio=99;act=DENY"))
    # Add late mutations on `dom` (revokes R07 and R31, bumps R23 prio -> 88!)
    sig_evs.append((cur_seq + 15, "REV", dom, "R07", "revoke",   1,  "reason=superseded"))
    sig_evs.append((cur_seq + 27, "REV", dom, "R31", "revoke",   1,  "reason=expired"))
    sig_evs.append((cur_seq + 39, "REV", dom, "R23", "prio_set", 88, "reason=escalated"))

    # Exact oracle verification
    def eval_cond(expr: str) -> bool:
        for part in expr.split(" AND "):
            part = part.strip()
            for op in (">=", "<=", "==", ">", "<"):
                if op in part:
                    lhs, rhs = part.split(op, 1)
                    lv = ctx[lhs.strip()]
                    rv = rhs.strip()
                    if isinstance(lv, int):
                        rv_i = int(rv)
                        ok = (lv >= rv_i) if op == ">=" else (lv <= rv_i) if op == "<=" else (lv == rv_i) if op == "==" else (lv > rv_i) if op == ">" else (lv < rv_i)
                    else:
                        ok = (str(lv) == rv)
                    if not ok:
                        return False
                    break
        return True

    active = {}
    for _, kind, src, dst, k, val, tag in sorted(sig_evs, key=lambda x: x[0]):
        if src != dom:
            continue
        if kind == "RULE":
            parts = dict(p.split("=", 1) for p in tag.split(";"))
            active[dst] = {"cond": str(val).strip('"'), "prio": int(parts["prio"]), "act": parts["act"], "revoked": False}
        elif kind == "REV":
            if k == "revoke":
                active[dst]["revoked"] = True
            elif k == "prio_set":
                active[dst]["prio"] = int(val)

    matches = [(info["prio"], rid, info["act"]) for rid, info in active.items() if not info["revoked"] and eval_cond(info["cond"])]
    matches.sort(reverse=True)
    win_prio, win_rid, win_act = matches[0]
    assert win_rid == "R23" and win_prio == 88 and win_act == "STEP_UP"
    truth = {
        "winning_rule": win_rid,
        "action": win_act,
        "effective_priority": win_prio,
        "revoked_count": sum(1 for v in active.values() if v["revoked"]),
    }

    sig_lines = [
        f"[{_fmt_ts(seq)}] evt={seq:06d} kind={kind} src={src} dst={dst} k={k} v={val} tag={tag}"
        for seq, kind, src, dst, k, val, tag in sig_evs
    ]
    reserved_doms = {dom, twin_dom}

    def make_noise(idx: int) -> str:
        nseq = 600000 + idx
        ndom = f"pol_{100 + (idx * 17) % 380}"
        while ndom in reserved_doms:
            ndom = f"pol_{100 + ((idx * 17 + 5) % 380)}"
        nrid = f"R{(idx % 36) + 1:02d}"
        if idx % 7 == 0:
            return f"[{_fmt_ts(nseq)}] evt={nseq:06d} kind=REV src={ndom} dst={nrid} k=revoke v=1 tag=reason=cleanup"
        rg = ("ap", "eu", "us")[idx % 3]
        act = ("ALLOW", "DENY", "STEP_UP")[idx % 3]
        return f'[{_fmt_ts(nseq)}] evt={nseq:06d} kind=RULE src={ndom} dst={nrid} k=cond v="tier>={(idx%4)+1} AND region=={rg} AND risk>{20+(idx%70)}" tag=prio={10+(idx%89)};act={act}'

    body = _interleave_uniform(sig_lines, int(target_tokens * CHARS_PER_TOK * 0.82), rng, make_noise)
    prompt = (
        f"Below is a uniform policy event stream covering hundreds of policy domains. Evaluate ONLY policy domain `{dom}` (ignore near-duplicate IDs like `{twin_dom}`!) "
        f"against request context: `{json.dumps(ctx)}`.\n"
        f"Rules:\n"
        f"1. Replay all `kind=RULE` and `kind=REV` events for `src={dom}` in ascending `evt` order.\n"
        f"2. `k=revoke v=1` permanently disables rule `dst`; `k=prio_set v=N` updates rule `dst`'s priority to `N`.\n"
        f"3. Among all NON-revoked rules of `{dom}` whose `v` condition evaluates True on the context, pick the rule with the highest effective priority.\n"
        f"Return ONLY valid JSON: "
        '{"winning_rule": "R..", "action": "ALLOW|DENY|STEP_UP", "effective_priority": int, "revoked_count": int}\n\n'
        + body
    )
    return prompt, truth


def grade_d3_3(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict):
        return {"score": 0.0, "error": "bad_json"}
    pts = 0.0
    if str(obj.get("winning_rule", "")).strip().upper() == truth["winning_rule"]:
        pts += 40.0
    if str(obj.get("action", "")).strip().upper() == truth["action"]:
        pts += 25.0
    if obj.get("effective_priority") == truth["effective_priority"]:
        pts += 20.0
    if obj.get("revoked_count") == truth["revoked_count"]:
        pts += 15.0
    return {"score": round(pts, 2), "exact": pts == 100.0, "got": obj, "exp": truth}


def run_suite(session) -> dict:
    tiers_cfg = session.spec["ctx_tiers"]
    tiers_out = []
    common_scores = []
    cliff_tier = None
    eff_max = None

    for target_tok in tiers_cfg:
        label = f"{target_tok // 1024}K"
        task_defs = [
            ("D3.1_alias_ledger",    build_d3_1, grade_d3_1),
            ("D3.2_shadow_graph_80", build_d3_2, grade_d3_2),
            ("D3.3_expr_policy_36",  build_d3_3, grade_d3_3),
        ] if target_tok <= 262144 else [
            ("D3.1_alias_ledger",    build_d3_1, grade_d3_1),
            ("D3.3_expr_policy_36",  build_d3_3, grade_d3_3),
        ]

        t_rows = []
        aborted = False
        for tid, builder, grader in task_defs:
            prompt, truth = builder(target_tok)
            resp = session.chat(
                [{"role": "user", "content": prompt}],
                max_tokens=4096,
                temperature=0.0,
                timeout_s=450,
                reasoning_effort="high",
            )
            if resp["status"] == "aborted_guardrail":
                aborted = True
                t_rows.append({"id": tid, "score": 0.0, "status": "aborted_guardrail", "guardrail": resp.get("guardrail"), "failure_tags": [FAIL_TRUNC]})
                print(f"  [D3-V3] {label} {tid}: ABORTED GUARDRAIL {resp.get('guardrail')}", flush=True)
                break
            g = grader(resp["content"], truth) if resp["status"] == "ok" else {"score": 0.0, "error": resp.get("error")}
            sc = float(g.get("score", 0.0))
            tags = []
            if resp.get("finish_reason") == "length" or resp["status"] != "ok":
                tags.append(FAIL_TRUNC)
            if sc < 100.0 and resp["status"] == "ok":
                tags.append(FAIL_CTX)
            eng = resp["engine"]
            hw = resp["hw"]
            print(
                f"  [D3-V3] {label:4s} {tid:22s}: score={sc:5.1f} | ptok={eng.get('prompt_tokens')} "
                f"ttft={resp.get('ttft_ms')}ms dec={eng.get('decode_tok_s')}t/s df={eng.get('draft_accept_pct')}% "
                f"vram={hw.get('vram_used_gib')}G com={hw.get('commit_used_gb')}G tags={tags}",
                flush=True,
            )
            t_rows.append({
                "id": tid, "score": sc, "status": resp["status"], "grade": g,
                "failure_tags": tags, "ttft_ms": resp["ttft_ms"], "elapsed_s": resp["elapsed_s"],
                "engine": eng, "hw": hw,
            })

        tier_avg = round(sum(r["score"] for r in t_rows) / max(1, len(t_rows)), 2) if t_rows else 0.0
        tiers_out.append({"tier": label, "target_tokens": target_tok, "score": tier_avg, "status": "aborted_guardrail" if aborted else "ok", "tasks": t_rows})
        if target_tok <= 262144:
            common_scores.append(tier_avg)
        if not aborted:
            if tier_avg >= 60.0:
                eff_max = label
            elif cliff_tier is None:
                cliff_tier = label
        else:
            break

    overall = round(sum(common_scores) / max(1, len(common_scores)), 2)
    return {
        "dimension": "D3_v3_apex_uniform_long_context",
        "score": overall,
        "effective_ctx_max_ge60": eff_max,
        "cliff_tier_lt60": cliff_tier,
        "tiers": tiers_out,
    }


def self_test() -> bool:
    p1, t1 = build_d3_1(8192)
    g1_ref = grade_d3_1(json.dumps(t1), t1)
    g1_bad = grade_d3_1(json.dumps({"final_alias": "acc_0", "net_balance": 0, "applied_tx_count": 0, "voided_evts": []}), t1)

    p2, t2 = build_d3_2(8192)
    g2_ref = grade_d3_2(json.dumps(t2), t2)
    g2_bad = grade_d3_2(json.dumps({"shortest_cost": 999, "path": []}), t2)

    p3, t3 = build_d3_3(8192)
    g3_ref = grade_d3_3(json.dumps(t3), t3)
    g3_bad = grade_d3_3(json.dumps({"winning_rule": "R01", "action": "NONE", "effective_priority": 0, "revoked_count": 0}), t3)

    print(f"[D3-V3-SELFTEST] D3.1 chars={len(p1)} ref={g1_ref['score']} bad={g1_bad['score']}")
    print(f"[D3-V3-SELFTEST] D3.2 chars={len(p2)} ref={g2_ref['score']} bad={g2_bad['score']}")
    print(f"[D3-V3-SELFTEST] D3.3 chars={len(p3)} ref={g3_ref['score']} bad={g3_bad['score']}")
    # Verify all production context tiers build cleanly without oracle mismatch!
    for tk in (65536, 131072, 196608, 235520, 460800, 768000, 921600):
        build_d3_1(tk)
        if tk <= 262144:
            build_d3_2(tk)
        build_d3_3(tk)
    return (
        g1_ref["score"] == 100.0 and g1_bad["score"] == 0.0
        and g2_ref["score"] == 100.0 and g2_bad["score"] == 0.0
        and g3_ref["score"] == 100.0 and g3_bad["score"] == 0.0
    )
