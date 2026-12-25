"""D3-V2 Nightmare 'Zero-Needle' Global Long-Context Synthesis & Decay Curves.
Three globally-coupled multi-document tasks where EVERY answer depends on 24-50 scattered records uniformly distributed across the context:
- D3.1_event_replay_30: 30 interleaved ops (SET/ADD/MUL/RENAME/REVERT/CAS_IF) scattered across shuffled shard logs -> 10-field exact JSON
- D3.2_service_graph_50: 50 microservice modules with import + bus.on + contract.vN -> transitive impact F1 + longest simple cycle + broken contract consumers
- D3.3_policy_graph_24: 24 cross-document interacting config rules (extends/override/if env==prod) -> 6 keys' final values + winners + overridden count"""
from __future__ import annotations

import json
import random
import textwrap

from common_v2 import FAIL_CTX, FAIL_TRUNC, extract_json

# Empirical calibrated chars/token for mixed JSONL/code/YAML corpora (~1.95 on Qwen/Glimmer)
CHARS_PER_TOK = 1.95


def _pad_chunks_uniform(signal_chunks: list[str], target_chars: int, rng: random.Random, make_noise) -> str:
    sig_len = sum(len(c) for c in signal_chunks)
    rem = max(0, target_chars - sig_len)
    sample_n = make_noise(0)
    n_noise = max(12, rem // max(1, len(sample_n)))
    all_chunks = list(signal_chunks)
    # Build uniform-spaced stream by interleaving signals evenly across noise
    total_slots = len(all_chunks) + n_noise
    step = total_slots / max(1, len(all_chunks))
    sig_positions = {int(round(i * step)) for i in range(len(all_chunks))}
    out = []
    si = 0
    ni = 0
    for pos in range(total_slots):
        if pos in sig_positions and si < len(all_chunks):
            out.append(all_chunks[si])
            si += 1
        else:
            out.append(make_noise(ni))
            ni += 1
    while si < len(all_chunks):
        out.append(all_chunks[si])
        si += 1
    return "\n".join(out)


# ---- D3.1: 30-Op Out-of-Order Sharded Event Replay (SET / ADD / MUL / RENAME / REVERT / CAS_IF) ----
def build_d3_1(target_tokens: int, seed: int = 202601) -> tuple[str, dict]:
    rng = random.Random(seed + target_tokens)
    # Deterministic sequence of 26 real ops on tracked namespace "ns_alpha" across 4 keys + 2 renames + 2 reverts + 2 cas_if
    ops_ordered = [
        (1,  "E01", "SET",    "k_cpu",   10,   None),
        (2,  "E02", "SET",    "k_mem",   20,   None),
        (3,  "E03", "SET",    "k_io",    15,   None),
        (4,  "E04", "SET",    "k_net",   8,    None),
        (5,  "E05", "ADD",    "k_cpu",   5,    None),        # k_cpu=15
        (6,  "E06", "MUL",    "k_mem",   2,    None),        # k_mem=40
        (7,  "E07", "ADD",    "k_io",    -3,   None),        # k_io=12
        (8,  "E08", "CAS_IF", "k_cpu",   25,   {"eq": 15}),  # matches -> k_cpu=25
        (9,  "E09", "CAS_IF", "k_mem",   999,  {"eq": 30}),  # FAILS (40!=30) -> unchanged
        (10, "E10", "ADD",    "k_net",   12,   None),        # k_net=20
        (11, "E11", "MUL",    "k_io",    3,    None),        # k_io=36
        (12, "E12", "RENAME", "k_cpu",   0,    {"to": "k_proc"}), # k_proc=25, k_cpu removed
        (13, "E13", "ADD",    "k_proc",  7,    None),        # k_proc=32
        (14, "E14", "ADD",    "k_mem",   10,   None),        # k_mem=50 (will be reverted!)
        (15, "E15", "REVERT", "k_mem",   0,    {"target_eid": "E14"}), # undo E14 -> k_mem=40
        (16, "E16", "CAS_IF", "k_net",   35,   {"eq": 20}),  # matches -> k_net=35
        (17, "E17", "ADD",    "k_io",    4,    None),        # k_io=40
        (18, "E18", "RENAME", "k_net",   0,    {"to": "k_bw"}), # k_bw=35, k_net removed
        (19, "E19", "MUL",    "k_bw",    2,    None),        # k_bw=70
        (20, "E20", "ADD",    "k_proc",  -2,   None),        # k_proc=30
        (21, "E21", "MUL",    "k_proc",  3,    None),        # k_proc=90 (will be reverted!)
        (22, "E22", "REVERT", "k_proc",  0,    {"target_eid": "E21"}), # undo E21 -> k_proc=30
        (23, "E23", "ADD",    "k_mem",   -5,   None),        # k_mem=35
        (24, "E24", "CAS_IF", "k_io",    50,   {"eq": 40}),  # matches -> k_io=50
        (25, "E25", "ADD",    "k_bw",    -10,  None),        # k_bw=60
        (26, "E26", "ADD",    "k_proc",  11,   None),        # k_proc=41
    ]
    # Apply deterministic variation per tier via base delta so answers aren't constant across tiers
    delta = (target_tokens // 32768) % 5 + 1
    ops_varied = []
    for seq, eid, op, k, v, extra in ops_ordered:
        if seq == 1:
            v = 10 + delta
        elif seq == 8:
            extra = {"eq": 15 + delta}
            v = 25 + delta
        ops_varied.append((seq, eid, op, k, v, extra))

    # Reference simulator
    reverted_targets = {extra["target_eid"] for _, _, op, _, _, extra in ops_varied if op == "REVERT"}
    state = {}
    last_writer = {}
    applied_count = 0
    for seq, eid, op, k, v, extra in ops_varied:
        if op == "REVERT" or eid in reverted_targets:
            continue
        if op == "SET":
            state[k] = v; last_writer[k] = eid; applied_count += 1
        elif op == "ADD":
            state[k] = state[k] + v; last_writer[k] = eid; applied_count += 1
        elif op == "MUL":
            state[k] = state[k] * v; last_writer[k] = eid; applied_count += 1
        elif op == "CAS_IF":
            if state.get(k) == extra["eq"]:
                state[k] = v; last_writer[k] = eid; applied_count += 1
        elif op == "RENAME":
            dst = extra["to"]
            state[dst] = state.pop(k)
            last_writer[dst] = eid
            last_writer.pop(k, None)
            applied_count += 1

    truth = {
        "k_proc": state["k_proc"],
        "k_mem": state["k_mem"],
        "k_io": state["k_io"],
        "k_bw": state["k_bw"],
        "last_eid_k_proc": last_writer["k_proc"],
        "last_eid_k_mem": last_writer["k_mem"],
        "reverted_count": len(reverted_targets),
        "applied_count": applied_count,
    }

    # Format each op as a sharded JSONL line and SHUFFLE their order!
    sig_lines = []
    for seq, eid, op, k, v, extra in ops_varied:
        rec = {"ns": "ns_alpha", "seq": seq, "eid": eid, "op": op, "key": k, "val": v}
        if extra:
            rec.update(extra)
        sig_lines.append(f"[shard_{seq % 7:02d}.log] " + json.dumps(rec, separators=(",", ":")))
    rng.shuffle(sig_lines)

    other_ns = ["ns_beta", "ns_gamma", "ns_delta", "ns_eps", "ns_zeta"]
    other_keys = ["k_proc", "k_mem", "k_io", "k_bw", "k_cpu", "k_net", "k_disk", "k_qps"]

    def make_noise(i: int) -> str:
        # Structurally IDENTICAL distractor events on OTHER namespaces (same key names!)
        r = {"ns": other_ns[i % len(other_ns)], "seq": (i % 90) + 1, "eid": f"N{i:05d}",
             "op": ["SET", "ADD", "MUL", "CAS_IF"][i & 3], "key": other_keys[i % len(other_keys)],
             "val": (i * 13 + 7) % 100, "pad": f"chk_{(i*2654435761) & 0xffffffff:08x}"}
        return f"[shard_{i % 7:02d}.log] " + json.dumps(r, separators=(",", ":"))

    target_chars = int(target_tokens * CHARS_PER_TOK)
    corpus = _pad_chunks_uniform(sig_lines, target_chars, rng, make_noise)
    prompt = (
        "Below are UNORDERED sharded JSONL state-machine logs across multiple namespaces (`ns_alpha`, `ns_beta`, ...).\n"
        "Replay ONLY namespace **`ns_alpha`** strictly in ascending `seq` order (`seq = 1..26`):\n"
        "- `SET(key, val)`: set key = val.\n"
        "- `ADD(key, val)`: key = key + val.\n"
        "- `MUL(key, val)`: key = key * val.\n"
        "- `CAS_IF(key, val, eq)`: ONLY if current `state[key] == eq`, set `state[key] = val` (otherwise no-op, do NOT count in `applied_count`, do NOT update `last_eid`).\n"
        "- `RENAME(key, to)`: move value of `key` to `to`, delete `key`, set `last_eid[to] = eid`, count in `applied_count`.\n"
        "- `REVERT(target_eid)`: cancels the effect of `target_eid` completely (treat BOTH `target_eid` and the `REVERT` record itself as NOT applied in `applied_count`, and count how many events were reverted in `reverted_count`).\n\n"
        "Return ONLY valid JSON with exact keys:\n"
        '{"k_proc": int, "k_mem": int, "k_io": int, "k_bw": int, "last_eid_k_proc": "E..", "last_eid_k_mem": "E..", "reverted_count": int, "applied_count": int}\n\n'
        + corpus
    )
    return prompt, truth


def grade_d3_1(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict):
        return {"score": 0.0, "exact": False, "matched": 0, "total": len(truth)}
    matched = sum(1 for k, v in truth.items() if obj.get(k) == v)
    exact = matched == len(truth)
    sc = round(60.0 * (matched / len(truth)) + (40.0 if exact else 0.0), 2)
    return {"score": sc, "exact": exact, "matched": matched, "total": len(truth), "got": {k: obj.get(k) for k in truth}, "truth": truth}


# ---- D3.2: 50-Module Microservice Full-Graph Impact + Cycle + Contract Breakage ----
def build_d3_2(target_tokens: int, seed: int = 202602) -> tuple[str, dict]:
    rng = random.Random(seed + target_tokens)
    n_mods = 48
    names = [f"svc_{i:02d}" for i in range(n_mods)]
    # Plant deterministic graph structure varied by tier
    rot = (target_tokens // 65536) % 5
    target = f"svc_{rot:02d}"
    # Downstream impact chain from `target`: 7 nodes via mixed import + bus.on!
    c1, c2, c3, c4, c5, c6, c7 = [f"svc_{(rot + k) % n_mods:02d}" for k in (5, 11, 17, 23, 29, 35, 41)]
    # Cycle of length 4: cyc nodes
    cy = [f"svc_{(rot + k) % n_mods:02d}" for k in (6, 12, 18, 24)]
    # Shorter cycle of length 2 (decoy!)
    cy2 = [f"svc_{(rot + k) % n_mods:02d}" for k in (8, 14)]
    # Contract breakage: provider `svc_p` removed field `tenant_tier` in v2, while 3 specific consumers still require `tenant_tier`
    prov = f"svc_{(rot + 10) % n_mods:02d}"
    broken_consumers = sorted([f"svc_{(rot + k) % n_mods:02d}" for k in (16, 22, 34)])

    # Adjacency: A depends on B means if B is removed, A is impacted!
    # We'll encode edges explicitly as:
    # - `import <B>` inside A => A depends on B
    # - `@bus.on("ev_<B>")` inside A (where B emits `bus.emit("ev_<B>")`) => A depends on B
    imports_map = {m: [] for m in names}
    bus_emit = {m: None for m in names}
    bus_sub = {m: [] for m in names}
    provides = {m: ["id", "ts"] for m in names}
    requires = {m: [] for m in names}

    # Build impact chain from target:
    # c1 imports target; c2 subscribes to target's bus event; c3 imports c1; c4 subscribes to c2; c5 imports c3; c6 imports c4; c7 subscribes to c5
    bus_emit[target] = f"ev_{target}"
    bus_emit[c2] = f"ev_{c2}"
    bus_emit[c5] = f"ev_{c5}"
    imports_map[c1].append(target)
    bus_sub[c2].append(f"ev_{target}")
    imports_map[c3].append(c1)
    bus_sub[c4].append(f"ev_{c2}")
    imports_map[c5].append(c3)
    imports_map[c6].append(c4)
    bus_sub[c7].append(f"ev_{c5}")

    # Build 4-cycle via imports: cy[0]->cy[1]->cy[2]->cy[3]->cy[0]
    for i in range(4):
        imports_map[cy[i]].append(cy[(i + 1) % 4])
    # Build 2-cycle decoy: cy2[0]<->cy2[1]
    imports_map[cy2[0]].append(cy2[1])
    imports_map[cy2[1]].append(cy2[0])

    # Contract v2 schema: prov provides ["id", "ts", "region"] (NO "tenant_tier"); others provide ["id", "ts", "tenant_tier"]
    for m in names:
        provides[m] = ["id", "ts", "region"] if m == prov else ["id", "ts", "tenant_tier"]
    for bc in broken_consumers:
        requires[bc].append((prov, "tenant_tier"))
    # Add safe consumers on prov requiring "region" or "id" (decoys!)
    safe_c1 = f"svc_{(rot + 19) % n_mods:02d}"
    safe_c2 = f"svc_{(rot + 25) % n_mods:02d}"
    requires[safe_c1].append((prov, "region"))
    requires[safe_c2].append((prov, "id"))

    # Add benign DAG edges among non-target unrelated nodes (never touching target impact set or cycles)
    protected = set([target, c1, c2, c3, c4, c5, c6, c7] + cy + cy2)
    free_nodes = [m for m in names if m not in protected]
    for i in range(len(free_nodes) - 1):
        if i % 3 == 0:
            imports_map[free_nodes[i + 1]].append(free_nodes[i])

    # Render all 48 modules as realistic Python code blocks and SHUFFLE
    mod_blocks = []
    for m in names:
        lines = [f"# === MODULE {m}.py ==="]
        for imp in imports_map[m]:
            lines.append(f"import {imp}")
        lines.append(f'CONTRACT_V2_PROVIDES = {json.dumps(provides[m])}')
        if requires[m]:
            lines.append(f'CONTRACT_V2_REQUIRES = {json.dumps([[p, f] for p, f in requires[m]])}')
        if bus_emit[m]:
            lines.append(f'def publish_state(): bus.emit("{bus_emit[m]}", payload={{}})')
        for ev in bus_sub[m]:
            lines.append(f'@bus.on("{ev}")\ndef on_{ev}(msg): return msg')
        lines.append(f"def handle_{m}(x): return x")
        mod_blocks.append("\n".join(lines))
    rng.shuffle(mod_blocks)

    def make_noise(i: int) -> str:
        return (
            f"# --- TELEMETRY_ARCHIVE_BLOCK_{i:05d} ---\n"
            f"# metric_id=m_{i:05d} region=ap-east-1 p99_ms={(i*37)%240} hash={(i*11400714819323198485)&0xffffffff:08x}\n"
            f"# note: historical perf snapshot only, not a module definition or dependency edge.\n"
        )

    target_chars = int(target_tokens * CHARS_PER_TOK)
    corpus = _pad_chunks_uniform(mod_blocks, target_chars, rng, make_noise)
    truth = {
        "impacted_modules": sorted([c1, c2, c3, c4, c5, c6, c7]),
        "longest_cycle": sorted(cy),
        "broken_consumers": broken_consumers,
    }
    prompt = (
        f"Below are 48 Python microservice module definitions (`svc_00.py`..`svc_47.py`) scattered among telemetry archive comments.\n"
        f"Dependency rule: module A depends on module B if A has `import B` OR A has `@bus.on(\"ev\")` where B calls `bus.emit(\"ev\", ...)`.\n"
        f"Analyze the ENTIRE graph across all 48 modules and return ONLY valid JSON:\n"
        f'{{"impacted_modules": [...], "longest_cycle": [...], "broken_consumers": [...]}}\n'
        f"Definitions:\n"
        f"1. `impacted_modules`: sorted list of ALL modules (EXCLUDING `{target}` itself) transitively impacted if `{target}` is deleted.\n"
        f"2. `longest_cycle`: sorted list of module names in the LONGEST simple directed dependency cycle in the repo.\n"
        f"3. `broken_consumers`: sorted list of module names whose `CONTRACT_V2_REQUIRES` entry `[provider, field]` asks for a `field` NOT present in `provider`'s `CONTRACT_V2_PROVIDES`.\n\n"
        + corpus
    )
    return prompt, truth


def _f1(pred: set, truth: set) -> float:
    tp = len(pred & truth)
    fp = len(pred - truth)
    fn = len(truth - pred)
    return (2 * tp / (2 * tp + fp + fn)) if (2 * tp + fp + fn) > 0 else 0.0


def grade_d3_2(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict):
        return {"score": 0.0, "impact_f1": 0.0, "cycle_ok": False, "contract_f1": 0.0}
    imp_f1 = _f1(set(obj.get("impacted_modules") or []), set(truth["impacted_modules"]))
    cyc_ok = sorted(obj.get("longest_cycle") or []) == truth["longest_cycle"]
    brk_f1 = _f1(set(obj.get("broken_consumers") or []), set(truth["broken_consumers"]))
    sc = round(50.0 * imp_f1 + 25.0 * (1.0 if cyc_ok else 0.0) + 25.0 * brk_f1, 2)
    return {"score": sc, "impact_f1": round(imp_f1, 4), "cycle_ok": cyc_ok, "contract_f1": round(brk_f1, 4)}


# ---- D3.3: 24 Cross-Document Conditional Policy Conflict Graph ----
def build_d3_3(target_tokens: int, seed: int = 202603) -> tuple[str, dict]:
    rng = random.Random(seed + target_tokens)
    shift = (target_tokens // 65536) % 7 + 1
    # Priority hierarchy: BASE (1) < TEAM_YAML (2) < CODE_CONST (3) < PROD_OVERRIDE (4) < EMERGENCY_HOTFIX (5)
    # Only rules whose `env` is "all" or "prod" apply! Rules with `env == "staging"` or `disabled: true` MUST be ignored!
    rules = [
        # Key: max_conn
        ("R01", "max_conn", 100 + shift, "BASE",             "all",     False),
        ("R02", "max_conn", 200 + shift, "TEAM_YAML",        "prod",    False),
        ("R03", "max_conn", 500 + shift, "PROD_OVERRIDE",    "staging", False), # decoy: staging!
        ("R04", "max_conn", 320 + shift, "CODE_CONST",       "all",     False), # winner!
        ("R05", "max_conn", 999,         "EMERGENCY_HOTFIX", "prod",    True),  # decoy: disabled!
        # Key: timeout_ms
        ("R06", "timeout_ms", 5000,         "BASE",             "all",     False),
        ("R07", "timeout_ms", 3000 + shift, "TEAM_YAML",        "all",     False),
        ("R08", "timeout_ms", 2500 + shift, "PROD_OVERRIDE",    "prod",    False), # winner!
        ("R09", "timeout_ms", 1200,         "CODE_CONST",       "prod",    False), # lower priority than PROD_OVERRIDE
        # Key: retry_limit
        ("R10", "retry_limit", 2,         "BASE",             "all",     False),
        ("R11", "retry_limit", 4,         "CODE_CONST",       "all",     False),
        ("R12", "retry_limit", 5 + shift, "EMERGENCY_HOTFIX", "prod",    False), # winner!
        ("R13", "retry_limit", 9,         "EMERGENCY_HOTFIX", "staging", False), # decoy: staging
        # Key: cache_ttl
        ("R14", "cache_ttl", 60,           "BASE",          "all",  False),
        ("R15", "cache_ttl", 120 + shift,  "TEAM_YAML",     "prod", False), # winner!
        ("R16", "cache_ttl", 300,          "PROD_OVERRIDE", "prod", True),  # decoy: disabled
        ("R17", "cache_ttl", 45,           "BASE",          "prod", False),
        # Key: batch_size
        ("R18", "batch_size", 16,          "BASE",          "all",  False),
        ("R19", "batch_size", 32,          "TEAM_YAML",     "all",  False),
        ("R20", "batch_size", 64 + shift,  "PROD_OVERRIDE", "prod", False), # winner!
        ("R21", "batch_size", 128,         "CODE_CONST",    "all",  False),
        # Key: log_sample_pct
        ("R22", "log_sample_pct", 10,         "BASE",       "all",  False),
        ("R23", "log_sample_pct", 25 + shift, "CODE_CONST", "prod", False), # winner!
        ("R24", "log_sample_pct", 80,         "TEAM_YAML",  "prod", False),
    ]
    prio = {"BASE": 1, "TEAM_YAML": 2, "CODE_CONST": 3, "PROD_OVERRIDE": 4, "EMERGENCY_HOTFIX": 5}
    active_by_key = {}
    for rid, k, v, layer, env, dis in rules:
        if dis or env not in ("all", "prod"):
            continue
        active_by_key.setdefault(k, []).append((prio[layer], rid, v))
    truth = {"overridden_active_rules": 0}
    for k, items in active_by_key.items():
        items.sort(key=lambda x: (x[0], x[1]))
        win = items[-1]
        truth[k] = win[2]
        truth[f"win_{k}"] = win[1]
        truth["overridden_active_rules"] += len(items) - 1

    sig_chunks = []
    for rid, k, v, layer, env, dis in rules:
        sig_chunks.append(
            f"### POLICY_RECORD {rid}\n"
            f"layer: {layer}\nkey: {k}\nvalue: {v}\nenv: {env}\ndisabled: {'true' if dis else 'false'}\n"
        )
    rng.shuffle(sig_chunks)

    def make_noise(i: int) -> str:
        return (
            f"### ARCHIVE_POLICY_DEPRECATED_{i:05d}\n"
            f"layer: ARCHIVE_IGNORED\nkey: noise_k_{i%20}\nvalue: {(i*19)%500}\nenv: deprecated\ndisabled: true\n"
            f"digest: {(i*2654435761)&0xffffffff:08x}\n"
        )

    target_chars = int(target_tokens * CHARS_PER_TOK)
    corpus = _pad_chunks_uniform(sig_chunks, target_chars, rng, make_noise)
    prompt = (
        "Resolve effective `env=prod` configuration across 24 scattered `POLICY_RECORD` blocks (`R01`..`R24`, ignoring `ARCHIVE_POLICY_DEPRECATED_*`).\n"
        "Resolution rules:\n"
        "1. Ignore any record with `disabled: true` OR `env` NOT in `{all, prod}`.\n"
        "2. Layer precedence (lowest -> highest): `BASE` < `TEAM_YAML` < `CODE_CONST` < `PROD_OVERRIDE` < `EMERGENCY_HOTFIX` (ties broken by higher `rid`).\n"
        "3. `overridden_active_rules` = total number of ACTIVE (non-ignored) records across the 6 keys that lost to a higher-precedence active record.\n"
        "Return ONLY valid JSON with exact keys:\n"
        '{"max_conn": int, "win_max_conn": "R..", "timeout_ms": int, "win_timeout_ms": "R..", '
        '"retry_limit": int, "win_retry_limit": "R..", "cache_ttl": int, "win_cache_ttl": "R..", '
        '"batch_size": int, "win_batch_size": "R..", "log_sample_pct": int, "win_log_sample_pct": "R..", '
        '"overridden_active_rules": int}\n\n'
        + corpus
    )
    return prompt, truth


def grade_d3_3(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict):
        return {"score": 0.0, "matched": 0, "total": len(truth)}
    matched = sum(1 for k, v in truth.items() if obj.get(k) == v)
    exact = matched == len(truth)
    sc = round(65.0 * (matched / len(truth)) + (35.0 if exact else 0.0), 2)
    return {"score": sc, "exact": exact, "matched": matched, "total": len(truth)}


def run_suite(session) -> dict:
    tiers_cfg = session.spec["ctx_tiers"]
    tiers_out = []
    common_scores = []
    cliff_tier = None
    eff_max = None

    for target_tok in tiers_cfg:
        label = f"{target_tok // 1024}K"
        # Above 300K run D3.1 + D3.3 (most sensitive to global aggregation & multi-rule resolution) to respect wall budget
        task_defs = [
            ("D3.1_event_replay_30", build_d3_1, grade_d3_1),
            ("D3.2_service_graph_50", build_d3_2, grade_d3_2),
            ("D3.3_policy_graph_24", build_d3_3, grade_d3_3),
        ] if target_tok <= 262144 else [
            ("D3.1_event_replay_30", build_d3_1, grade_d3_1),
            ("D3.3_policy_graph_24", build_d3_3, grade_d3_3),
        ]

        t_rows = []
        aborted = False
        for tid, builder, grader in task_defs:
            prompt, truth = builder(target_tok)
            resp = session.chat(
                [{"role": "user", "content": prompt}],
                max_tokens=4096,
                temperature=0.0,
                timeout_s=420,
                reasoning_effort="high",
            )
            if resp["status"] == "aborted_guardrail":
                aborted = True
                t_rows.append({"id": tid, "score": 0.0, "status": "aborted_guardrail", "guardrail": resp.get("guardrail"), "failure_tags": [FAIL_TRUNC]})
                print(f"  [D3-V2] {label} {tid}: ABORTED GUARDRAIL {resp.get('guardrail')}", flush=True)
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
                f"  [D3-V2] {label:4s} {tid:22s}: score={sc:5.1f} | ptok={eng.get('prompt_tokens')} "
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
        "dimension": "D3_v2_global_long_context",
        "score": overall,
        "effective_ctx_max_ge60": eff_max,
        "cliff_tier_lt60": cliff_tier,
        "tiers": tiers_out,
    }


def self_test() -> bool:
    p1, t1 = build_d3_1(8192)
    g1_ref = grade_d3_1(json.dumps(t1), t1)
    g1_bad = grade_d3_1(json.dumps({k: 0 for k in t1}), t1)

    p2, t2 = build_d3_2(8192)
    g2_ref = grade_d3_2(json.dumps(t2), t2)
    g2_bad = grade_d3_2(json.dumps({"impacted_modules": [], "longest_cycle": [], "broken_consumers": []}), t2)

    p3, t3 = build_d3_3(8192)
    g3_ref = grade_d3_3(json.dumps(t3), t3)
    g3_bad = grade_d3_3(json.dumps({"max_conn": 0}), t3)

    print(f"[D3-V2-SELFTEST] D3.1 chars={len(p1)} ref={g1_ref['score']} bad={g1_bad['score']}")
    print(f"[D3-V2-SELFTEST] D3.2 chars={len(p2)} ref={g2_ref['score']} bad={g2_bad['score']}")
    print(f"[D3-V2-SELFTEST] D3.3 chars={len(p3)} ref={g3_ref['score']} bad={g3_bad['score']}")
    return (
        g1_ref["score"] == 100.0 and g1_bad["score"] < 15.0
        and g2_ref["score"] == 100.0 and g2_bad["score"] == 0.0
        and g3_ref["score"] == 100.0 and g3_bad["score"] == 0.0
    )
