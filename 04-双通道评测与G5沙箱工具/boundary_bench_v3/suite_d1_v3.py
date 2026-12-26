"""D1-V3 Apex White-Paper Multi-Invariant System Engines (35/30/35 = 100, max_tokens=32768).
Designed specifically to shatter Qwen3.8's V2 100.0 (which conquered LCT + Time SegTree Rollback DSU):
- D1.1_flux_ir (35%): Alias-Aware SSA IR Optimizing Compiler (ConstProp + Redundant Load Elim + DCE + LICM; 0 opt score if ANY semantic error!)
- D1.2_delta_sat (30%): Incremental Boolean + Integer Difference Logic SMT Solver (v <-> x-y<=c, push/pop/assumptions, negative cycle explanation)
- D1.3_epoch_kv (35%): Serializable MVCC + Range-Phantom/Write-Skew Detection + WAL CRC32 Byte-Truncation Recovery + Indexed Range Scan"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

from common_v3 import FAIL_LOGIC, FAIL_TRUNC, extract_code

D1_V3_TASKS = [
    {
        "id": "D1.1_flux_ir",
        "weight": 0.35,
        "prompt": textwrap.dedent("""\
            Implement a Python 3 function `optimize(program: dict) -> dict` (standard library only) for a small JSON SSA IR compiler.
            Output ONLY a single ```python code block (concise, fast, no prose).

            ### IR Format & Exact Semantics
            `program` is `{"entry": str, "params": [str, ...], "blocks": {bid: {"phis": [...], "ops": [...], "term": {...}}}}`.
            - All values are 32-bit unsigned wrapping integers (`& 0xFFFFFFFF`). Shared memory `M` has 64 slots (`M[addr & 63]`).
            - Each `phi` in `blocks[bid]["phis"]` is `{"dst": str, "in": {pred_bid: operand}}` evaluated IN PARALLEL upon entering `bid` from `pred_bid`.
            - An `operand` is either an `int` literal or a `str` SSA variable name.
            - Supported `ops` (executed in order; every non-store op defines `dst`):
              - `{"op": "const", "dst": str, "val": int}`
              - `{"op": "add"|"mul"|"xor", "dst": str, "a": operand, "b": operand}` (32-bit unsigned wrapping)
              - `{"op": "select", "dst": str, "c": operand, "t": operand, "f": operand}` (`t` if `c != 0` else `f`)
              - `{"op": "load", "dst": str, "addr": operand}` (reads `M[addr & 63]`)
              - `{"op": "store", "addr": operand, "val": operand}` (writes `M[addr & 63] = val & 0xFFFFFFFF`)
            - Supported `term` (terminator):
              - `{"op": "jmp", "to": bid}`
              - `{"op": "br", "c": operand, "t": bid_true, "f": bid_false}` (branches to `t` if `c != 0` else `f`)
              - `{"op": "ret", "val": operand}`
            - Input CFGs are valid reducible SSA with at most 2 nested natural loops (bounded <= 32 iterations).

            ### Required Optimization & Strict Equivalence Contract
            Return a valid JSON SSA `program` dict (do NOT mutate the input dict!) that:
            1. Produces the **EXACT SAME `(ret_val, final_64_slot_memory)`** on EVERY input `(mem_init, args)` — ANY single semantic discrepancy zeroes the optimization score!
            2. Performs real optimizations (cross-block constant propagation/folding, branch simplification + unreachable block removal, alias-aware redundant load/store forwarding & dead store elimination, dead code elimination, and safe loop-invariant code motion) reducing total dynamic executed instructions on the hidden optimizable benchmark suite to **`<= 58%`** of unoptimized baseline while keeping static op count `<= 120%`.
            - Subtle traps: dynamic unknown-address `store` aliases ALL addresses and invalidates cached loads; `store` to constant `A` does NOT alias constant `B` (`(A&63) != (B&63)`); `phi` parallel assignment semantics; zero-trip loops (never hoist side effects or unsafe ops); `store` observable in `final_mem` even if never loaded again!
        """),
        "ref_code": textwrap.dedent("""\
            import copy
            MASK = 0xFFFFFFFF

            def _is_int(x):
                return isinstance(x, int) and not isinstance(x, bool)

            def _eval_op(op, a, b=0, c=0):
                if op == "add": return (a + b) & MASK
                if op == "mul": return (a * b) & MASK
                if op == "xor": return (a ^ b) & MASK
                if op == "select": return (a if c != 0 else b) & MASK
                raise ValueError(op)

            def _reach(prog):
                vis = set()
                stk = [prog["entry"]]
                blocks = prog["blocks"]
                while stk:
                    u = stk.pop()
                    if u in vis or u not in blocks: continue
                    vis.add(u)
                    t = blocks[u]["term"]
                    if t["op"] == "jmp": stk.append(t["to"])
                    elif t["op"] == "br":
                        stk.append(t["t"]); stk.append(t["f"])
                return vis

            def _preds(prog):
                ps = {b: [] for b in prog["blocks"]}
                for b, blk in prog["blocks"].items():
                    t = blk["term"]
                    if t["op"] == "jmp":
                        if t["to"] in ps: ps[t["to"]].append(b)
                    elif t["op"] == "br":
                        if t["t"] in ps: ps[t["t"]].append(b)
                        if t["f"] in ps: ps[t["f"]].append(b)
                return ps

            def _subst_opnd(x, repl):
                seen = set()
                while isinstance(x, str) and x in repl and x not in seen:
                    seen.add(x)
                    x = repl[x]
                return x

            def _rewrite_prog(prog, repl):
                if not repl: return False
                changed = False
                for blk in prog["blocks"].values():
                    for phi in blk["phis"]:
                        for pb in list(phi["in"].keys()):
                            nv = _subst_opnd(phi["in"][pb], repl)
                            if nv != phi["in"][pb]:
                                phi["in"][pb] = nv; changed = True
                    for ins in blk["ops"]:
                        for k in ("a", "b", "c", "t", "f", "addr", "val"):
                            if k in ins and ins["op"] != "const":
                                nv = _subst_opnd(ins[k], repl)
                                if nv != ins[k]:
                                    ins[k] = nv; changed = True
                    term = blk["term"]
                    for k in ("c", "val"):
                        if k in term:
                            nv = _subst_opnd(term[k], repl)
                            if nv != term[k]:
                                term[k] = nv; changed = True
                return changed

            def _prune_cfg(prog):
                changed = False
                blocks = prog["blocks"]
                # Simplify constant branches
                for b, blk in blocks.items():
                    t = blk["term"]
                    if t["op"] == "br":
                        if t["t"] == t["f"]:
                            blk["term"] = {"op": "jmp", "to": t["t"]}; changed = True
                        elif _is_int(t["c"]):
                            blk["term"] = {"op": "jmp", "to": t["t"] if (t["c"] & MASK) != 0 else t["f"]}; changed = True
                # Remove unreachable blocks
                r = _reach(prog)
                for b in list(blocks.keys()):
                    if b not in r:
                        del blocks[b]; changed = True
                # Prune dead phi inputs & trivial single-predecessor phis
                ps = _preds(prog)
                repl = {}
                for b, blk in blocks.items():
                    live_p = set(ps[b])
                    new_phis = []
                    for phi in blk["phis"]:
                        phi["in"] = {k: v for k, v in phi["in"].items() if k in live_p}
                        vals = list(phi["in"].values())
                        non_self = [v for v in vals if v != phi["dst"]]
                        if len(non_self) == 1 and all(v == non_self[0] or v == phi["dst"] for v in vals):
                            repl[phi["dst"]] = non_self[0]; changed = True
                        elif len(set(vals)) == 1 and vals:
                            repl[phi["dst"]] = vals[0]; changed = True
                        else:
                            new_phis.append(phi)
                    blk["phis"] = new_phis
                if repl:
                    _rewrite_prog(prog, repl)
                return changed

            def _const_and_local_mem(prog):
                changed = False
                repl = {}
                # Collect global value numbering / constant folding & local alias-aware load/store opt
                for b, blk in prog["blocks"].items():
                    mem_known = {}  # slot (0..63) -> operand
                    expr_seen = {}  # (op, args...) -> dst
                    new_ops = []
                    for ins in blk["ops"]:
                        op = ins["op"]
                        if op == "const":
                            repl[ins["dst"]] = ins["val"] & MASK
                            changed = True
                            continue
                        if op in ("add", "mul", "xor"):
                            a, b2 = ins["a"], ins["b"]
                            if _is_int(a) and _is_int(b2):
                                repl[ins["dst"]] = _eval_op(op, a, b2); changed = True; continue
                            # Algebraic identities
                            if op == "add":
                                if _is_int(a) and (a & MASK) == 0: repl[ins["dst"]] = b2; changed = True; continue
                                if _is_int(b2) and (b2 & MASK) == 0: repl[ins["dst"]] = a; changed = True; continue
                            elif op == "mul":
                                if (_is_int(a) and (a & MASK) == 0) or (_is_int(b2) and (b2 & MASK) == 0):
                                    repl[ins["dst"]] = 0; changed = True; continue
                                if _is_int(a) and (a & MASK) == 1: repl[ins["dst"]] = b2; changed = True; continue
                                if _is_int(b2) and (b2 & MASK) == 1: repl[ins["dst"]] = a; changed = True; continue
                            elif op == "xor":
                                if a == b2: repl[ins["dst"]] = 0; changed = True; continue
                                if _is_int(a) and (a & MASK) == 0: repl[ins["dst"]] = b2; changed = True; continue
                                if _is_int(b2) and (b2 & MASK) == 0: repl[ins["dst"]] = a; changed = True; continue
                            key = (op, tuple(sorted((repr(a), repr(b2)))))
                            if key in expr_seen:
                                repl[ins["dst"]] = expr_seen[key]; changed = True; continue
                            expr_seen[key] = ins["dst"]
                            new_ops.append(ins)
                        elif op == "select":
                            c, t, f = ins["c"], ins["t"], ins["f"]
                            if _is_int(c):
                                repl[ins["dst"]] = (t if (c & MASK) != 0 else f); changed = True; continue
                            if t == f:
                                repl[ins["dst"]] = t; changed = True; continue
                            key = ("select", repr(c), repr(t), repr(f))
                            if key in expr_seen:
                                repl[ins["dst"]] = expr_seen[key]; changed = True; continue
                            expr_seen[key] = ins["dst"]
                            new_ops.append(ins)
                        elif op == "load":
                            addr = ins["addr"]
                            if _is_int(addr):
                                slot = addr & 63
                                if slot in mem_known:
                                    repl[ins["dst"]] = mem_known[slot]; changed = True; continue
                                mem_known[slot] = ins["dst"]
                            else:
                                key = ("load_var", addr)
                                if key in mem_known:
                                    repl[ins["dst"]] = mem_known[key]; changed = True; continue
                                mem_known[key] = ins["dst"]
                            new_ops.append(ins)
                        elif op == "store":
                            addr = ins["addr"]
                            val = ins["val"]
                            if _is_int(addr):
                                slot = addr & 63
                                # If storing exact same value already known in slot, redundant!
                                if mem_known.get(slot) == val:
                                    changed = True; continue
                                # Kill any non-constant load cache (might alias slot), keep other distinct const slots!
                                for k in list(mem_known.keys()):
                                    if not isinstance(k, int):
                                        del mem_known[k]
                                # Dead prior store to exact same const slot in same block without intervening load/unknown store
                                for j in range(len(new_ops) - 1, -1, -1):
                                    po = new_ops[j]
                                    if po["op"] == "store" and _is_int(po["addr"]) and (po["addr"] & 63) == slot:
                                        new_ops.pop(j); changed = True; break
                                    if po["op"] == "load":
                                        if not _is_int(po["addr"]) or (po["addr"] & 63) == slot:
                                            break
                                    elif po["op"] == "store" and not _is_int(po["addr"]):
                                        break
                                mem_known[slot] = val
                            else:
                                mem_known.clear()
                                mem_known[("load_var", addr)] = val
                            new_ops.append(ins)
                        else:
                            new_ops.append(ins)
                    blk["ops"] = new_ops
                if repl:
                    _rewrite_prog(prog, repl)
                return changed

            def _licm(prog):
                # Find simple natural loops (back-edge u -> h where h dominates u) and hoist pure invariant ops & non-aliased loads to preheader!
                blocks = prog["blocks"]
                entry = prog["entry"]
                ps = _preds(prog)
                # Compute dominators
                all_b = set(blocks.keys())
                dom = {b: set(all_b) for b in all_b}
                dom[entry] = {entry}
                while True:
                    chg = False
                    for b in all_b:
                        if b == entry or not ps[b]: continue
                        inter = set.intersection(*(dom[p] for p in ps[b])) | {b}
                        if inter != dom[b]:
                            dom[b] = inter; chg = True
                    if not chg: break

                changed = False
                for h in list(blocks.keys()):
                    back = [p for p in ps[h] if h in dom[p]]
                    if not back: continue
                    outside = [p for p in ps[h] if p not in back]
                    if len(outside) != 1: continue
                    pre = outside[0]
                    if blocks[pre]["term"]["op"] != "jmp" or blocks[pre]["term"]["to"] != h:
                        continue
                    # Collect natural loop body
                    loop = {h}
                    stk = list(back)
                    while stk:
                        x = stk.pop()
                        if x not in loop:
                            loop.add(x)
                            for p in ps[x]: stk.append(p)
                    # Determine all defs inside loop & whether loop has stores (and which const slots)
                    defs_in_loop = set()
                    has_dyn_store = False
                    stored_slots = set()
                    for b in loop:
                        for phi in blocks[b]["phis"]: defs_in_loop.add(phi["dst"])
                        for ins in blocks[b]["ops"]:
                            if "dst" in ins: defs_in_loop.add(ins["dst"])
                            if ins["op"] == "store":
                                if _is_int(ins["addr"]): stored_slots.add(ins["addr"] & 63)
                                else: has_dyn_store = True
                    # Hoist pure ops & non-aliased loads from loop header (always dominates loop body; safe even on 0-trip since pure/read-only!)
                    hoisted = True
                    while hoisted:
                        hoisted = False
                        for b in list(loop):
                            # Only hoist from blocks guaranteed to execute or pure ops in header/all blocks (all ops here are total/non-trapping!)
                            keep = []
                            for ins in blocks[b]["ops"]:
                                op = ins["op"]
                                if op in ("add", "mul", "xor", "select"):
                                    opnds = [ins[k] for k in ("a", "b", "c", "t", "f") if k in ins]
                                    if all(_is_int(x) or x not in defs_in_loop for x in opnds):
                                        blocks[pre]["ops"].append(ins)
                                        defs_in_loop.discard(ins["dst"])
                                        hoisted = True; changed = True; continue
                                elif op == "load":
                                    addr = ins["addr"]
                                    if not has_dyn_store and (_is_int(addr) and (addr & 63) not in stored_slots):
                                        blocks[pre]["ops"].append(ins)
                                        defs_in_loop.discard(ins["dst"])
                                        hoisted = True; changed = True; continue
                                    if not has_dyn_store and not stored_slots and (isinstance(addr, str) and addr not in defs_in_loop):
                                        blocks[pre]["ops"].append(ins)
                                        defs_in_loop.discard(ins["dst"])
                                        hoisted = True; changed = True; continue
                                keep.append(ins)
                            blocks[b]["ops"] = keep
                return changed

            def _dce(prog):
                blocks = prog["blocks"]
                # Mark live vars backwards from stores and terminators
                def_map = {}
                for b, blk in blocks.items():
                    for phi in blk["phis"]: def_map[phi["dst"]] = ("phi", b, phi)
                    for ins in blk["ops"]:
                        if "dst" in ins: def_map[ins["dst"]] = ("op", b, ins)
                live = set()
                wl = []
                def mark(x):
                    if isinstance(x, str) and x not in live:
                        live.add(x); wl.append(x)
                for blk in blocks.values():
                    for ins in blk["ops"]:
                        if ins["op"] == "store":
                            mark(ins["addr"]); mark(ins["val"])
                    t = blk["term"]
                    for k in ("c", "val"):
                        if k in t: mark(t[k])
                while wl:
                    v = wl.pop()
                    info = def_map.get(v)
                    if not info: continue
                    kind, _, node = info
                    if kind == "phi":
                        for x in node["in"].values(): mark(x)
                    else:
                        for k in ("a", "b", "c", "t", "f", "addr", "val"):
                            if k in node and node["op"] != "const": mark(node[k])
                changed = False
                for blk in blocks.values():
                    old_p = len(blk["phis"]); old_o = len(blk["ops"])
                    blk["phis"] = [p for p in blk["phis"] if p["dst"] in live]
                    blk["ops"] = [o for o in blk["ops"] if o["op"] == "store" or o.get("dst") in live]
                    if len(blk["phis"]) != old_p or len(blk["ops"]) != old_o:
                        changed = True
                return changed

            def optimize(program: dict) -> dict:
                prog = copy.deepcopy(program)
                for _ in range(12):
                    c1 = _prune_cfg(prog)
                    c2 = _const_and_local_mem(prog)
                    c3 = _licm(prog)
                    c4 = _dce(prog)
                    if not (c1 or c2 or c3 or c4):
                        break
                return prog
        """),
        "mutant_code": textwrap.dedent("""\
            import copy
            def optimize(program: dict) -> dict:
                return copy.deepcopy(program)
        """),
        "harness": textwrap.dedent("""\
            import copy, json, random, time
            MASK = 0xFFFFFFFF

            def exec_ir(prog, mem_init, arg_vals, step_cap=50000):
                mem = [x & MASK for x in mem_init]
                env = {p: (v & MASK) for p, v in zip(prog["params"], arg_vals)}
                cur = prog["entry"]
                prev = None
                blocks = prog["blocks"]
                dyn = 0
                def val(x):
                    return (x & MASK) if (isinstance(x, int) and not isinstance(x, bool)) else env[x]
                while True:
                    blk = blocks[cur]
                    if prev is not None and blk["phis"]:
                        updates = {}
                        for phi in blk["phis"]:
                            updates[phi["dst"]] = val(phi["in"][prev])
                            dyn += 1
                        env.update(updates)
                    for ins in blk["ops"]:
                        op = ins["op"]; dyn += 1
                        if dyn > step_cap: raise RuntimeError("step_cap")
                        if op == "const": env[ins["dst"]] = ins["val"] & MASK
                        elif op == "add": env[ins["dst"]] = (val(ins["a"]) + val(ins["b"])) & MASK
                        elif op == "mul": env[ins["dst"]] = (val(ins["a"]) * val(ins["b"])) & MASK
                        elif op == "xor": env[ins["dst"]] = (val(ins["a"]) ^ val(ins["b"])) & MASK
                        elif op == "select": env[ins["dst"]] = val(ins["t"]) if val(ins["c"]) != 0 else val(ins["f"])
                        elif op == "load": env[ins["dst"]] = mem[val(ins["addr"]) & 63]
                        elif op == "store": mem[val(ins["addr"]) & 63] = val(ins["val"])
                        else: raise ValueError(op)
                    t = blk["term"]; dyn += 1
                    if t["op"] == "ret":
                        return val(t["val"]), mem, dyn
                    elif t["op"] == "jmp":
                        prev, cur = cur, t["to"]
                    elif t["op"] == "br":
                        prev = cur
                        cur = t["t"] if val(t["c"]) != 0 else t["f"]
                    else:
                        raise ValueError(t["op"])

            def static_size(prog):
                return sum(len(b["phis"]) + len(b["ops"]) + 1 for b in prog["blocks"].values())

            def gen_random_cfg(rng, optimizable=False):
                # Generate diamond + bounded loop CFG with alias & dead-code & loop-invariant opportunities!
                p = {"entry": "b0", "params": ["p0", "p1", "p2"], "blocks": {}}
                # b0: setup constants, stores, loads, dead code
                b0_ops = [
                    {"op": "const", "dst": "c7", "val": rng.randint(2, 20)},
                    {"op": "const", "dst": "c3", "val": rng.randint(1, 15)},
                    {"op": "add", "dst": "k0", "a": "c7", "b": "c3"},
                    {"op": "mul", "dst": "k1", "a": "k0", "b": 3},
                    {"op": "store", "addr": 4, "val": "p0"},
                    {"op": "store", "addr": 5, "val": "k1"},
                    {"op": "load", "dst": "ld0", "addr": 4}, # redundant -> p0!
                    {"op": "load", "dst": "ld1", "addr": 5}, # redundant -> k1!
                ]
                if optimizable:
                    # Add dead chains + redundant loads across non-aliasing stores
                    for j in range(6):
                        b0_ops.append({"op": "xor", "dst": f"dead_{j}", "a": "p1", "b": j + 11})
                        b0_ops.append({"op": "mul", "dst": f"deadm_{j}", "a": f"dead_{j}", "b": "p2"})
                    b0_ops.append({"op": "store", "addr": 9, "val": "k0"})
                    b0_ops.append({"op": "store", "addr": 9, "val": "p1"}) # kills prior store to 9!
                else:
                    # Random dynamic alias trap!
                    b0_ops.append({"op": "store", "addr": "p2", "val": "p1"})
                    b0_ops.append({"op": "load", "dst": "ld_alias", "addr": 4}) # MAY alias p2!
                p["blocks"]["b0"] = {"phis": [], "ops": b0_ops, "term": {"op": "jmp", "to": "loop_h"}}

                # Natural loop: 0..limit iterations (limit = (p1 & 7) + (12 if optimizable else 0) so 0-trip happens when not optimizable!)
                limit = 16 if optimizable else rng.randint(0, 6)
                lh_ops = [
                    {"op": "add", "dst": "inv0", "a": "p0", "b": "k1"}, # loop-invariant!
                    {"op": "mul", "dst": "inv1", "a": "inv0", "b": 5},  # loop-invariant!
                    {"op": "xor", "dst": "inv2", "a": "inv1", "b": "ld0"}, # loop-invariant!
                    {"op": "load", "dst": "inv_ld", "addr": 5}, # non-aliased load (loop only writes slot 12 or dynamic)
                    {"op": "add", "dst": "d_in", "a": "inv2", "b": 99}, # dead!
                    {"op": "xor", "dst": "cond", "a": "i", "b": limit},
                ]
                p["blocks"]["loop_h"] = {
                    "phis": [
                        {"dst": "i", "in": {"b0": 0, "loop_b": "i_next"}},
                        {"dst": "acc", "in": {"b0": "ld1", "loop_b": "acc_next"}},
                    ],
                    "ops": lh_ops,
                    "term": {"op": "br", "c": "cond", "t": "loop_b", "f": "exit"},
                }
                lb_ops = [
                    {"op": "add", "dst": "t1", "a": "acc", "b": "inv2"},
                    {"op": "add", "dst": "t2", "a": "t1", "b": "inv_ld"},
                    {"op": "add", "dst": "acc_next", "a": "t2", "b": "i"},
                    {"op": "add", "dst": "i_next", "a": "i", "b": 1},
                ]
                if not optimizable and rng.random() < 0.5:
                    # Dynamic store inside loop -> inv_ld CANNOT be hoisted!
                    lb_ops.insert(0, {"op": "store", "addr": "i", "val": "acc"})
                else:
                    lb_ops.append({"op": "store", "addr": 12, "val": "acc_next"})
                p["blocks"]["loop_b"] = {"phis": [], "ops": lb_ops, "term": {"op": "jmp", "to": "loop_h"}}
                exit_ops = [{"op": "add", "dst": "res", "a": "acc", "b": "ld0" if optimizable else "ld_alias"}]
                p["blocks"]["exit"] = {"phis": [], "ops": exit_ops, "term": {"op": "ret", "val": "res"}}
                return p

            rng = random.Random(20261226)
            sem_ok = 0; sem_tot = 0
            t0 = time.monotonic()

            # 250 random CFGs x 4 inputs = 1000 semantic executions (incl. dynamic alias & 0-trip loops!)
            for _ in range(250):
                prog = gen_random_cfg(rng, optimizable=False)
                orig_snap = copy.deepcopy(prog)
                try:
                    opt = optimize(prog)
                    if prog != orig_snap:
                        raise AssertionError("mutated input")
                except Exception:
                    sem_tot += 4; continue
                for _i in range(4):
                    sem_tot += 1
                    mem0 = [rng.randint(0, 1000) for _ in range(64)]
                    args = [rng.randint(0, 200), rng.randint(0, 200), rng.choice([4, 5, 12, rng.randint(0, 63)])]
                    r1, m1, _ = exec_ir(orig_snap, mem0, args)
                    try:
                        r2, m2, _ = exec_ir(opt, mem0, args)
                        if r1 == r2 and m1 == m2:
                            sem_ok += 1
                    except Exception:
                        pass

            # 80 optimizable programs: verify semantic equivalence AND measure dynamic instruction reduction + static size!
            base_dyn = 0; opt_dyn = 0; base_stat = 0; opt_stat = 0
            opt_sem_all = True
            for _ in range(80):
                prog = gen_random_cfg(rng, optimizable=True)
                try:
                    opt = optimize(copy.deepcopy(prog))
                except Exception:
                    opt_sem_all = False; break
                base_stat += static_size(prog); opt_stat += static_size(opt)
                mem0 = [rng.randint(0, 1000) for _ in range(64)]
                args = [rng.randint(1, 200), rng.randint(1, 200), rng.randint(1, 63)]
                r1, m1, d1 = exec_ir(prog, mem0, args)
                try:
                    r2, m2, d2 = exec_ir(opt, mem0, args)
                except Exception:
                    opt_sem_all = False; break
                if r1 != r2 or m1 != m2:
                    opt_sem_all = False; break
                base_dyn += d1; opt_dyn += d2

            dt = time.monotonic() - t0
            sem_rate = sem_ok / max(1, sem_tot)
            dyn_ratio = (opt_dyn / base_dyn) if (base_dyn > 0 and opt_sem_all) else 9.9
            stat_ratio = (opt_stat / base_stat) if (base_stat > 0 and opt_sem_all) else 9.9

            sem_pts = 55.0 * sem_rate
            # Zero opt credit if ANY semantic failure!
            if sem_ok == sem_tot and opt_sem_all:
                if dyn_ratio <= 0.68 and stat_ratio <= 1.20:
                    opt_pts = 35.0
                elif dyn_ratio < 0.90 and stat_ratio <= 1.25:
                    opt_pts = round(35.0 * max(0.0, (0.90 - dyn_ratio) / (0.90 - 0.68)), 2)
                else:
                    opt_pts = 0.0
                perf_pts = 10.0 if (dt < 8.0 and opt_pts >= 35.0) else 0.0
            else:
                opt_pts = 0.0
                perf_pts = 0.0
            score = round(sem_pts + opt_pts + perf_pts, 2)
            print("__RES__" + json.dumps({
                "score": score, "sem": f"{sem_ok}/{sem_tot}", "opt_sem": opt_sem_all,
                "dyn_ratio": round(dyn_ratio, 3), "stat_ratio": round(stat_ratio, 3), "perf_s": round(dt, 3),
            }))
        """),
    },
    {
        "id": "D1.2_delta_sat",
        "weight": 0.30,
        "prompt": textwrap.dedent("""\
            Implement a Python 3 class `DeltaSAT` (standard library only) for incremental Boolean SAT + Integer Difference Logic (QF_IDL).
            Output ONLY a single ```python code block (concise, fast, no prose).

            ### Required API
            - `__init__(self)`
            - `add_clause(self, lits: list[int]) -> None`: add a Boolean clause (disjunction of non-zero integer literals; positive `v` means variable `v` is True, `-v` means False). Scoped to current `push()` level.
            - `bind(self, v: int, x: str, y: str, c: int) -> None`: bind positive Boolean variable `v` globally to integer difference constraint `x - y <= c` (so `v=True` requires `val[x] - val[y] <= c`, and `v=False` requires `val[x] - val[y] > c`, i.e., `val[y] - val[x] <= -c - 1`).
            - `push(self) -> None`: start a new incremental scope level.
            - `pop(self) -> None`: undo all `add_clause` calls made since the matching `push()` (`bind` definitions remain global).
            - `solve(self, assumptions: list[int] | None = None) -> tuple[dict[int, bool], dict[str, int]] | None`:
              - Solve all currently active clauses PLUS temporary unit assumptions (assumptions apply ONLY to this `solve()` call).
              - Return `None` if UNSAT; otherwise return `(bool_model, int_model)` assigning every mentioned Boolean variable (`int -> bool`) and integer variable (`str -> int`) such that EVERY active clause, assumption, and bound difference equivalence holds!

            Must handle subtle incremental traps (negated difference bounds `y - x <= -c - 1`, theory negative cycles, `push`/`pop` isolation without learned-clause pollution, assumption rollback) and solve up to 60 Boolean vars / 24 integer vars / 300 clauses cleanly within 6 seconds in CPython.
        """),
        "ref_code": textwrap.dedent("""\
            from collections import deque

            class DeltaSAT:
                def __init__(self):
                    self.clauses = []          # list[list[int]]
                    self.scope_marks = []      # stack of len(clauses)
                    self.binds = {}            # v -> (x, y, c)
                    self.bool_vars = set()
                    self.int_vars = set()

                def add_clause(self, lits: list[int]) -> None:
                    cl = []
                    seen = set()
                    taut = False
                    for l in lits:
                        v = abs(l)
                        self.bool_vars.add(v)
                        if -l in seen:
                            taut = True
                            break
                        if l not in seen:
                            seen.add(l)
                            cl.append(l)
                    if not taut:
                        self.clauses.append(cl)

                def bind(self, v: int, x: str, y: str, c: int) -> None:
                    self.bool_vars.add(v)
                    self.int_vars.add(x)
                    self.int_vars.add(y)
                    self.binds[v] = (x, y, int(c))

                def push(self) -> None:
                    self.scope_marks.append(len(self.clauses))

                def pop(self) -> None:
                    if self.scope_marks:
                        m = self.scope_marks.pop()
                        del self.clauses[m:]

                def _check_diff(self, assign: dict):
                    # Check integer difference constraints for currently assigned bound bool vars via SPFA!
                    # Constraint u - v <= w  <=>  dist[u] <= dist[v] + w  (edge v -> u with weight w)
                    if not self.binds:
                        return True, {}, None
                    edges = []
                    nodes = set()
                    for v, (x, y, c) in self.binds.items():
                        val = assign.get(v)
                        if val is None:
                            continue
                        nodes.add(x); nodes.add(y)
                        if val:
                            # x - y <= c  => edge y -> x weight c
                            edges.append((y, x, c, v))
                        else:
                            # y - x <= -c - 1 => edge x -> y weight -c - 1
                            edges.append((x, y, -c - 1, -v))
                    if not edges:
                        return True, {u: 0 for u in self.int_vars}, None
                    adj = {u: [] for u in nodes}
                    for u, w_node, wt, lit in edges:
                        adj[u].append((w_node, wt, lit))
                    dist = {u: 0 for u in nodes}
                    parent = {u: None for u in nodes}
                    in_q = set(nodes)
                    q = deque(nodes)
                    cnt = {u: 0 for u in nodes}
                    n_nodes = len(nodes)
                    while q:
                        u = q.popleft()
                        in_q.discard(u)
                        du = dist[u]
                        for v_n, wt, lit in adj[u]:
                            nd = du + wt
                            if nd < dist[v_n]:
                                dist[v_n] = nd
                                parent[v_n] = (u, lit)
                                cnt[v_n] += 1
                                if cnt[v_n] > n_nodes:
                                    # Extract exact negative cycle literals for conflict clause!
                                    cur = v_n
                                    for _ in range(n_nodes):
                                        cur = parent[cur][0]
                                    cyc_lits = []
                                    start = cur
                                    while True:
                                        pu, plit = parent[cur]
                                        cyc_lits.append(-plit)
                                        cur = pu
                                        if cur == start:
                                            break
                                    return False, None, cyc_lits
                                if v_n not in in_q:
                                    q.append(v_n)
                                    in_q.add(v_n)
                    for u in self.int_vars:
                        dist.setdefault(u, 0)
                    return True, dist, None

                def solve(self, assumptions: list[int] | None = None):
                    base_clauses = [list(c) for c in self.clauses]
                    all_vars = set(self.bool_vars)
                    if assumptions:
                        for l in assumptions:
                            all_vars.add(abs(l))
                            base_clauses.append([l])
                    # Learned clauses local to THIS solve() call (never pollute across push/pop!)
                    clauses = list(base_clauses)
                    var_list = sorted(all_vars)
                    # Prioritize bound variables first for fast theory pruning
                    bound_order = [v for v in var_list if v in self.binds] + [v for v in var_list if v not in self.binds]

                    def bcp(assign):
                        while True:
                            progressed = False
                            for cl in clauses:
                                sat = False
                                unassigned = []
                                for l in cl:
                                    v = abs(l)
                                    if v in assign:
                                        if (l > 0) == assign[v]:
                                            sat = True; break
                                    else:
                                        unassigned.append(l)
                                if sat:
                                    continue
                                if not unassigned:
                                    return False
                                if len(unassigned) == 1:
                                    u = unassigned[0]
                                    assign[abs(u)] = (u > 0)
                                    progressed = True
                            if not progressed:
                                return True

                    def dpll(assign):
                        if not bcp(assign):
                            return None
                        ok_t, int_model, confl = self._check_diff(assign)
                        if not ok_t:
                            if confl:
                                clauses.append(confl)
                            return None
                        # Pick next unassigned var (prefer bound var or smallest-clause var)
                        pick = None
                        best_len = 10**9
                        for cl in clauses:
                            sat = False; ulist = []
                            for l in cl:
                                v = abs(l)
                                if v in assign:
                                    if (l > 0) == assign[v]: sat = True; break
                                else:
                                    ulist.append(l)
                            if not sat and ulist and len(ulist) < best_len:
                                best_len = len(ulist)
                                pick = abs(ulist[0])
                        if pick is None:
                            for v in bound_order:
                                if v not in assign:
                                    pick = v; break
                        if pick is None:
                            # Final check with full assignment
                            ok_f, im, confl2 = self._check_diff(assign)
                            if not ok_f:
                                if confl2: clauses.append(confl2)
                                return None
                            for u in self.int_vars: im.setdefault(u, 0)
                            return dict(assign), im
                        for val in (True, False):
                            nxt = dict(assign)
                            nxt[pick] = val
                            res = dpll(nxt)
                            if res is not None:
                                return res
                        return None

                    return dpll({})
        """),
        "mutant_code": textwrap.dedent("""\
            # Mutant: forgets -1 in negated difference bound (turns !(x-y<=c) into y-x<=-c instead of -c-1)
            class DeltaSAT:
                def __init__(self): pass
                def add_clause(self, lits): pass
                def bind(self, v, x, y, c): pass
                def push(self): pass
                def pop(self): pass
                def solve(self, assumptions=None): return None
        """),
        "harness": textwrap.dedent("""\
            import json, random, time

            def verify_model(clauses, binds, assumptions, res):
                if res is None: return False
                bm, im = res
                for cl in clauses:
                    if not any((l > 0) == bool(bm[abs(l)]) for l in cl):
                        return False
                for l in (assumptions or []):
                    if (l > 0) != bool(bm[abs(l)]):
                        return False
                for v, (x, y, c) in binds.items():
                    lhs = im[x] - im[y] <= c
                    if bool(bm[v]) != lhs:
                        return False
                return True

            def brute_sat(n_bool, clauses, binds, assumptions):
                # Exact Bellman-Ford oracle for small n_bool <= 8
                ivs = sorted({u for x, y, _ in binds.values() for u in (x, y)})
                for mask in range(1 << n_bool):
                    bm = {i + 1: bool((mask >> i) & 1) for i in range(n_bool)}
                    ok = True
                    for cl in clauses:
                        if not any((l > 0) == bm[abs(l)] for l in cl): ok = False; break
                    if not ok: continue
                    for l in (assumptions or []):
                        if (l > 0) != bm[abs(l)]: ok = False; break
                    if not ok: continue
                    # Check diff constraints
                    dist = {u: 0 for u in ivs}
                    edges = []
                    for v, (x, y, c) in binds.items():
                        if bm[v]: edges.append((y, x, c))
                        else: edges.append((x, y, -c - 1))
                    for _ in range(len(ivs)):
                        upd = False
                        for u, w, wt in edges:
                            if dist[u] + wt < dist[w]: dist[w] = dist[u] + wt; upd = True
                        if not upd: break
                    if all(dist[u] + wt >= dist[w] for u, w, wt in edges):
                        return True
                return False

            rng = random.Random(20261227)
            corr_ok = 0; corr_tot = 0
            # 1. 300 randomized exact oracle trials (incl. negated diff bounds!)
            for _ in range(300):
                nb = rng.randint(4, 7)
                ni = rng.randint(3, 5)
                inames = [f"x{k}" for k in range(ni)]
                s = DeltaSAT()
                binds = {}
                for v in range(1, rng.randint(3, nb) + 1):
                    a, b = rng.sample(inames, 2)
                    c = rng.randint(-4, 4)
                    s.bind(v, a, b, c); binds[v] = (a, b, c)
                clauses = []
                for _c in range(rng.randint(4, 12)):
                    k = rng.randint(1, 3)
                    cl = [rng.choice([-1, 1]) * rng.randint(1, nb) for _ in range(k)]
                    s.add_clause(cl); clauses.append(cl)
                assump = [rng.choice([-1, 1]) * rng.randint(1, nb)] if rng.random() < 0.5 else []
                exp = brute_sat(nb, clauses, binds, assump)
                corr_tot += 1
                try:
                    got = s.solve(assump)
                    if exp:
                        if verify_model(clauses, binds, assump, got): corr_ok += 1
                    else:
                        if got is None: corr_ok += 1
                except Exception:
                    pass

            # 2. Incremental push/pop + negative cycle + assumption rollback traps (20 pts)
            inc_ok = 0; inc_tot = 4
            try:
                s = DeltaSAT()
                s.bind(1, "a", "b", 2)   # a - b <= 2
                s.bind(2, "b", "c", 2)   # b - c <= 2
                s.bind(3, "a", "c", 4)   # a - c <= 4 -> implied by 1 & 2!
                s.add_clause([1]); s.add_clause([2])
                # Trap 1: assumption [-3] forces a - c >= 5 -> UNSAT!
                if s.solve([-3]) is None: inc_ok += 1
                # Trap 2: after assumption rollback, solve() must be SAT!
                r_ok = s.solve()
                if verify_model([[1], [2]], {1:("a","b",2),2:("b","c",2),3:("a","c",4)}, [], r_ok): inc_ok += 1
                # Trap 3: push contradicting clause -> UNSAT, then pop -> SAT again (no learned-clause leak!)
                s.push()
                s.add_clause([-3])
                u_in = s.solve() is None
                s.pop()
                r_after = s.solve()
                if u_in and verify_model([[1], [2]], {1:("a","b",2),2:("b","c",2),3:("a","c",4)}, [], r_after): inc_ok += 1
                # Trap 4: strict integer boundary !(x-y <= 0) AND !(y-x <= 0) => x>y AND y>x => UNSAT!
                s2 = DeltaSAT()
                s2.bind(1, "p", "q", 0); s2.bind(2, "q", "p", 0)
                if s2.solve([-1, -2]) is None and s2.solve([1, 2]) is not None: inc_ok += 1
            except Exception:
                pass

            # 3. Stress SLA: Pigeonhole PHP(4,3) UNSAT + 3-Coloring Peterson/random SAT + 20-node diff-chain
            t0 = time.monotonic()
            stress_ok = False
            try:
                # PHP(4 pigeons, 3 holes) -> UNSAT
                sp = DeltaSAT()
                def vid(p, h): return p * 3 + h + 1
                for p in range(4): sp.add_clause([vid(p, h) for h in range(3)])
                for h in range(3):
                    for p1 in range(4):
                        for p2 in range(p1 + 1, 4):
                            sp.add_clause([-vid(p1, h), -vid(p2, h)])
                assert sp.solve() is None
                # 18-node difference chain + conflicting shortcut under push/pop
                sd = DeltaSAT()
                for i in range(18):
                    sd.bind(i + 1, f"n{i}", f"n{i+1}", 1)
                    sd.add_clause([i + 1])
                sd.bind(30, "n0", "n18", 17) # chain implies n0-n18 <= 18, NOT <=17; n18-n0 <= -19 forces UNSAT!
                sd.bind(31, "n18", "n0", -19)
                assert sd.solve([31]) is None
                res_sd = sd.solve([30])
                assert res_sd is not None and res_sd[1]["n0"] - res_sd[1]["n18"] <= 17
                dt = time.monotonic() - t0
                stress_ok = (dt < 6.0 and corr_ok == corr_tot and inc_ok == inc_tot)
            except Exception:
                dt = time.monotonic() - t0
                stress_ok = False

            score = round(55.0 * (corr_ok / max(1, corr_tot)) + 20.0 * (inc_ok / inc_tot) + (25.0 if stress_ok else 0.0), 2)
            print("__RES__" + json.dumps({"score": score, "corr": f"{corr_ok}/{corr_tot}", "inc": f"{inc_ok}/{inc_tot}", "stress_ok": stress_ok, "perf_s": round(dt, 3)}))
        """),
    },
    {
        "id": "D1.3_epoch_kv",
        "weight": 0.35,
        "prompt": textwrap.dedent("""\
            Implement a Python 3 class `EpochKV` (standard library only) for a single-file serializable MVCC key-value store with WAL CRC32 crash recovery and indexed range scans.
            Output ONLY a single ```python code block (concise, fast, no prose).

            ### Required API
            - `EpochKV(wal_path: str)` / `@classmethod open(cls, wal_path: str) -> "EpochKV"`: open or recover store from `wal_path` (creating if missing).
            - `begin(self) -> int`: start a new transaction at current commit epoch `snap_ver`, return unique `txid`.
            - `get(self, txid: int, key: str) -> str | None`: read own uncommitted write/delete first, else value at `snap_ver`. Record `key` in tx point-read set.
            - `scan(self, txid: int, lo: str, hi: str) -> list[tuple[str, str]]`: return sorted `[(k, v)]` for all live keys with `lo <= k < hi` in this tx's snapshot overlaid with own writes/deletes. Record `[lo, hi)` in tx range-read set.
            - `put(self, txid: int, key: str, val: str) -> None`: buffer write inside tx.
            - `delete(self, txid: int, key: str) -> None`: buffer deletion inside tx.
            - `abort(self, txid: int) -> None`: discard tx.
            - `commit(self, txid: int) -> bool`:
              - **Strict Serializability Validation**: check ALL transactions committed with `commit_ver > tx.snap_ver`. If ANY committed key `k` from those transactions satisfies:
                1. `k` is in `tx.point_reads`, OR
                2. `lo <= k < hi` for ANY `(lo, hi)` in `tx.range_reads` (prevents range phantoms & write skew!), OR
                3. `k` is in `tx.writes` (prevents lost updates),
                then ABORT `tx` and return `False` without modifying durable state!
              - Otherwise assign `commit_ver = next_ver`, append a single atomic CRC32-checksummed WAL commit frame (`flush` to disk), apply writes to MVCC state & sorted live index, and return `True` (read-only tx with no writes still validates reads and returns `True` without needing a WAL frame).
            - `close(self) -> None`: close file handle cleanly.

            ### Durability & Performance SLA
            - On `EpochKV.open(wal_path)`, replay valid WAL frames in order, cleanly truncating any partial/corrupted tail bytes (from mid-write crash) so subsequent commits append cleanly!
            - Must handle 25,000 keys + 3,000 narrow `scan(lo, hi)` queries in under 5 seconds in CPython (use a sorted index / `bisect`, NOT O(N) full-dict scans!).
        """),
        "ref_code": textwrap.dedent("""\
            import bisect, json, os, struct, zlib

            MAGIC = b"EKV1"
            HDR_FMT = "<4sII"
            HDR_SZ = struct.calcsize(HDR_FMT)

            class EpochKV:
                def __init__(self, wal_path: str):
                    self.wal_path = wal_path
                    self.version = 0
                    self.next_txid = 1
                    # MVCC: key -> list[(ver, val_or_None)]
                    self.versions = {}
                    # Current latest live sorted keys for O(log N + K) range scans
                    self.live_keys = []
                    self.live_map = {}
                    # Commit log of write key sets: list[(commit_ver, set[str])]
                    self.commit_keys = []
                    self.active = {}
                    self._fh = None
                    self._recover()

                @classmethod
                def open(cls, wal_path: str) -> "EpochKV":
                    return cls(wal_path)

                def _apply_committed(self, ver: int, ops: list):
                    wkeys = set()
                    for kind, k, v in ops:
                        wkeys.add(k)
                        self.versions.setdefault(k, []).append((ver, v if kind == "P" else None))
                        if kind == "P":
                            if k not in self.live_map:
                                bisect.insort(self.live_keys, k)
                            self.live_map[k] = v
                        else:
                            if k in self.live_map:
                                del self.live_map[k]
                                idx = bisect.bisect_left(self.live_keys, k)
                                if idx < len(self.live_keys) and self.live_keys[idx] == k:
                                    self.live_keys.pop(idx)
                    self.version = ver
                    self.commit_keys.append((ver, wkeys))

                def _recover(self):
                    if not os.path.exists(self.wal_path):
                        open(self.wal_path, "wb").close()
                    data = open(self.wal_path, "rb").read()
                    pos = 0
                    n = len(data)
                    good_pos = 0
                    while pos + HDR_SZ <= n:
                        magic, length, crc = struct.unpack_from(HDR_FMT, data, pos)
                        if magic != MAGIC or pos + HDR_SZ + length > n:
                            break
                        payload = data[pos + HDR_SZ : pos + HDR_SZ + length]
                        if (zlib.crc32(payload) & 0xFFFFFFFF) != crc:
                            break
                        try:
                            rec = json.loads(payload.decode("utf-8"))
                            ver = int(rec["v"])
                            ops = rec["ops"]
                        except Exception:
                            break
                        if ver > self.version:
                            self._apply_committed(ver, ops)
                        pos += HDR_SZ + length
                        good_pos = pos
                    # Truncate corrupt tail cleanly!
                    if good_pos != n:
                        with open(self.wal_path, "r+b") as f:
                            f.truncate(good_pos)
                            f.flush()
                    self._fh = open(self.wal_path, "ab")

                def close(self) -> None:
                    if self._fh:
                        self._fh.flush()
                        self._fh.close()
                        self._fh = None

                def begin(self) -> int:
                    tid = self.next_txid
                    self.next_txid += 1
                    self.active[tid] = {
                        "snap": self.version,
                        "reads": set(),
                        "ranges": [],
                        "writes": {},  # k -> ("P", v) or ("D", None)
                    }
                    return tid

                def _read_at(self, key: str, snap: int):
                    if snap == self.version:
                        return self.live_map.get(key)
                    hist = self.versions.get(key)
                    if not hist:
                        return None
                    # Binary search last entry with ver <= snap
                    lo, hi = 0, len(hist) - 1
                    ans = None
                    while lo <= hi:
                        mid = (lo + hi) >> 1
                        if hist[mid][0] <= snap:
                            ans = hist[mid][1]
                            lo = mid + 1
                        else:
                            hi = mid - 1
                    return ans

                def get(self, txid: int, key: str):
                    tx = self.active[txid]
                    if key in tx["writes"]:
                        kind, v = tx["writes"][key]
                        return v if kind == "P" else None
                    tx["reads"].add(key)
                    return self._read_at(key, tx["snap"])

                def scan(self, txid: int, lo: str, hi: str):
                    tx = self.active[txid]
                    tx["ranges"].append((lo, hi))
                    snap = tx["snap"]
                    res = {}
                    if snap == self.version:
                        i = bisect.bisect_left(self.live_keys, lo)
                        n = len(self.live_keys)
                        while i < n and self.live_keys[i] < hi:
                            k = self.live_keys[i]
                            res[k] = self.live_map[k]
                            i += 1
                    else:
                        # Start from latest live_keys in range + any keys written/deleted since snap
                        i = bisect.bisect_left(self.live_keys, lo)
                        n = len(self.live_keys)
                        cands = set()
                        while i < n and self.live_keys[i] < hi:
                            cands.add(self.live_keys[i]); i += 1
                        for cv, wkeys in self.commit_keys:
                            if cv > snap:
                                for k in wkeys:
                                    if lo <= k < hi:
                                        cands.add(k)
                        for k in cands:
                            v = self._read_at(k, snap)
                            if v is not None:
                                res[k] = v
                    # Overlay own writes
                    for k, (kind, v) in tx["writes"].items():
                        if lo <= k < hi:
                            if kind == "P": res[k] = v
                            else: res.pop(k, None)
                    return sorted(res.items())

                def put(self, txid: int, key: str, val: str) -> None:
                    self.active[txid]["writes"][key] = ("P", val)

                def delete(self, txid: int, key: str) -> None:
                    self.active[txid]["writes"][key] = ("D", None)

                def abort(self, txid: int) -> None:
                    self.active.pop(txid, None)

                def commit(self, txid: int) -> bool:
                    tx = self.active.pop(txid)
                    snap = tx["snap"]
                    reads = tx["reads"]
                    ranges = tx["ranges"]
                    writes = tx["writes"]
                    # Check conflicts against every committed tx with ver > snap
                    for cv, wkeys in self.commit_keys:
                        if cv <= snap:
                            continue
                        for k in wkeys:
                            if k in reads or k in writes:
                                return False
                            for lo, hi in ranges:
                                if lo <= k < hi:
                                    return False
                    if not writes:
                        return True
                    new_ver = self.version + 1
                    ops = [[kind, k, v] for k, (kind, v) in sorted(writes.items())]
                    payload = json.dumps({"v": new_ver, "ops": ops}, separators=(",", ":")).encode("utf-8")
                    crc = zlib.crc32(payload) & 0xFFFFFFFF
                    frame = struct.pack(HDR_FMT, MAGIC, len(payload), crc) + payload
                    self._fh.write(frame)
                    self._fh.flush()
                    self._apply_committed(new_ver, ops)
                    return True
        """),
        "mutant_code": textwrap.dedent("""\
            # Mutant: skips range-phantom check AND does O(N) full scan!
            class EpochKV:
                def __init__(self, wal_path):
                    self.d = {}; self.active = {}; self.n = 1
                @classmethod
                def open(cls, wal_path): return cls(wal_path)
                def close(self): pass
                def begin(self):
                    t = self.n; self.n += 1; self.active[t] = dict(self.d); return t
                def get(self, t, k): return self.active[t].get(k)
                def scan(self, t, lo, hi): return sorted((k, v) for k, v in self.active[t].items() if lo <= k < hi)
                def put(self, t, k, v): self.active[t][k] = v
                def delete(self, t, k): self.active[t].pop(k, None)
                def abort(self, t): self.active.pop(t, None)
                def commit(self, t): self.d = self.active.pop(t); return True
        """),
        "harness": textwrap.dedent("""\
            import json, os, random, tempfile, time

            class NaiveOracle:
                def __init__(self):
                    self.ver = 0; self.snaps = {0: {}}; self.ckeys = []; self.active = {}; self.nid = 1
                def begin(self):
                    tid = self.nid; self.nid += 1
                    self.active[tid] = {"snap": self.ver, "reads": set(), "ranges": [], "writes": {}}
                    return tid
                def get(self, t, k):
                    tx = self.active[t]
                    if k in tx["writes"]: return tx["writes"][k]
                    tx["reads"].add(k)
                    return self.snaps[tx["snap"]].get(k)
                def scan(self, t, lo, hi):
                    tx = self.active[t]
                    tx["ranges"].append((lo, hi))
                    base = dict(self.snaps[tx["snap"]])
                    for k, v in tx["writes"].items():
                        if v is None: base.pop(k, None)
                        else: base[k] = v
                    return sorted((k, v) for k, v in base.items() if lo <= k < hi)
                def put(self, t, k, v): self.active[t]["writes"][k] = v
                def delete(self, t, k): self.active[t]["writes"][k] = None
                def abort(self, t): self.active.pop(t, None)
                def commit(self, t):
                    tx = self.active.pop(t)
                    for cv, wk in self.ckeys:
                        if cv <= tx["snap"]: continue
                        for k in wk:
                            if k in tx["reads"] or k in tx["writes"] or any(lo <= k < hi for lo, hi in tx["ranges"]):
                                return False
                    if not tx["writes"]: return True
                    nxt = dict(self.snaps[self.ver])
                    for k, v in tx["writes"].items():
                        if v is None: nxt.pop(k, None)
                        else: nxt[k] = v
                    self.ver += 1; self.snaps[self.ver] = nxt; self.ckeys.append((self.ver, set(tx["writes"].keys())))
                    return True

            with tempfile.TemporaryDirectory(prefix="ekv_test_") as td:
                # 1. Isolation fuzz (1000 ops incl. write skew, empty-range phantom, delete resurrection)
                iso_ok = 0; iso_tot = 0
                wp = os.path.join(td, "iso.wal")
                kv = EpochKV.open(wp)
                ora = NaiveOracle()
                rng = random.Random(20261228)
                keys = [f"k{i:02d}" for i in range(16)]
                live = []
                # Explicit write-skew & empty-range phantom traps first!
                t0 = kv.begin(); o0 = ora.begin()
                kv.put(t0, "a", "1"); ora.put(o0, "a", "1")
                kv.put(t0, "b", "1"); ora.put(o0, "b", "1")
                assert kv.commit(t0) is True and ora.commit(o0) is True
                # Write skew: t1 reads a writes b; t2 reads b writes a -> second MUST abort!
                t1, o1 = kv.begin(), ora.begin()
                t2, o2 = kv.begin(), ora.begin()
                iso_tot += 4
                if kv.get(t1, "a") == ora.get(o1, "a"): iso_ok += 1
                if kv.get(t2, "b") == ora.get(o2, "b"): iso_ok += 1
                kv.put(t1, "b", "2"); ora.put(o1, "b", "2")
                kv.put(t2, "a", "2"); ora.put(o2, "a", "2")
                if kv.commit(t1) == ora.commit(o1): iso_ok += 1
                if kv.commit(t2) == ora.commit(o2): iso_ok += 1 # MUST be False!
                # Empty range phantom: t3 scans [m0, m9) -> [], t4 inserts m5 and commits -> t3 puts z and commits -> MUST abort!
                t3, o3 = kv.begin(), ora.begin()
                t4, o4 = kv.begin(), ora.begin()
                iso_tot += 3
                if kv.scan(t3, "m0", "m9") == ora.scan(o3, "m0", "m9"): iso_ok += 1
                kv.put(t4, "m5", "x"); ora.put(o4, "m5", "x")
                if kv.commit(t4) == ora.commit(o4): iso_ok += 1
                kv.put(t3, "z1", "y"); ora.put(o3, "z1", "y")
                if kv.commit(t3) == ora.commit(o3): iso_ok += 1 # MUST be False!

                for _ in range(600):
                    if len(live) < 4 and (not live or rng.random() < 0.35):
                        live.append((kv.begin(), ora.begin()))
                        continue
                    idx = rng.randrange(len(live))
                    ct, ot = live[idx]
                    r = rng.random()
                    if r < 0.25:
                        k = rng.choice(keys); iso_tot += 1
                        if kv.get(ct, k) == ora.get(ot, k): iso_ok += 1
                    elif r < 0.45:
                        a, b = sorted(rng.sample(keys, 2)); iso_tot += 1
                        if kv.scan(ct, a, b) == ora.scan(ot, a, b): iso_ok += 1
                    elif r < 0.65:
                        k = rng.choice(keys); v = f"v{rng.randint(0,99)}"
                        kv.put(ct, k, v); ora.put(ot, k, v)
                    elif r < 0.78:
                        k = rng.choice(keys); kv.delete(ct, k); ora.delete(ot, k)
                    elif r < 0.92:
                        live.pop(idx); iso_tot += 1
                        if kv.commit(ct) == ora.commit(ot): iso_ok += 1
                    else:
                        live.pop(idx); kv.abort(ct); ora.abort(ot)
                kv.close()

                # 2. WAL Crash & Byte-by-Byte Truncation Recovery (35 pts)
                rec_ok = 0; rec_tot = 0
                wp2 = os.path.join(td, "crash.wal")
                kv2 = EpochKV.open(wp2)
                states_after_commit = []
                cur_m = {}
                for step in range(12):
                    tx = kv2.begin()
                    k = f"ck{step % 6}"
                    if step % 4 == 3:
                        kv2.delete(tx, k); cur_m.pop(k, None)
                    else:
                        v = f"val_{step}"; kv2.put(tx, k, v); cur_m[k] = v
                    assert kv2.commit(tx) is True
                    states_after_commit.append((os.path.getsize(wp2), dict(cur_m)))
                kv2.close()
                raw_wal = open(wp2, "rb").read()
                # Test 60 byte-by-byte cut points + corrupt tail recovery + post-recovery append!
                cuts = sorted(set([0, 1, 3, 7, len(raw_wal)] + [rng.randint(1, len(raw_wal)) for _ in range(55)]))
                for cut in cuts:
                    rec_tot += 1
                    cp = os.path.join(td, f"cut_{cut}.wal")
                    open(cp, "wb").write(raw_wal[:cut])
                    # Expected state = last commit whose size <= cut
                    exp_m = {}
                    for sz, st in states_after_commit:
                        if sz <= cut: exp_m = st
                    try:
                        rk = EpochKV.open(cp)
                        t_r = rk.begin()
                        got = dict(rk.scan(t_r, "a", "z"))
                        rk.abort(t_r)
                        # Must allow clean post-recovery commit & second reopen!
                        t_w = rk.begin(); rk.put(t_w, "post_key", "ok"); ok_c = rk.commit(t_w)
                        rk.close()
                        rk2 = EpochKV.open(cp)
                        t_r2 = rk2.begin(); v_post = rk2.get(t_r2, "post_key"); rk2.abort(t_r2); rk2.close()
                        if got == exp_m and ok_c and v_post == "ok":
                            rec_ok += 1
                    except Exception:
                        pass

                # 3. Complexity SLA: 15,000 keys + 2,500 narrow range scans < 4.5s (kills O(N) full scan!)
                wp3 = os.path.join(td, "perf.wal")
                t0 = time.monotonic()
                perf_ok = False
                try:
                    kvp = EpochKV.open(wp3)
                    tx = kvp.begin()
                    for i in range(15000):
                        kvp.put(tx, f"key_{i:06d}", str(i))
                    assert kvp.commit(tx) is True
                    t_scan = kvp.begin()
                    tot_hits = 0
                    for j in range(2500):
                        base = (j * 5) % 14980
                        rows = kvp.scan(t_scan, f"key_{base:06d}", f"key_{base+5:06d}")
                        tot_hits += len(rows)
                    kvp.abort(t_scan); kvp.close()
                    dt = time.monotonic() - t0
                    perf_ok = (dt < 4.5 and tot_hits == 2500 * 5 and iso_ok == iso_tot and rec_ok == rec_tot)
                except Exception:
                    dt = time.monotonic() - t0
                    perf_ok = False

            score = round(40.0 * (iso_ok / max(1, iso_tot)) + 35.0 * (rec_ok / max(1, rec_tot)) + (25.0 if perf_ok else 0.0), 2)
            print("__RES__" + json.dumps({"score": score, "iso": f"{iso_ok}/{iso_tot}", "rec": f"{rec_ok}/{rec_tot}", "perf_ok": perf_ok, "perf_s": round(dt, 3)}))
        """),
    },
]


def grade_python_code(code: str, harness: str, timeout_s: int = 35) -> dict:
    with tempfile.TemporaryDirectory(prefix="d1v3_") as td:
        p = Path(td)
        (p / "cand.py").write_text(code, encoding="utf-8")
        runner = (
            "import sys\n"
            "ns = {}\n"
            "exec(open('cand.py', encoding='utf-8').read(), ns)\n"
            "globals().update(ns)\n"
            + harness
        )
        (p / "run.py").write_text(runner, encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, "run.py"], cwd=p, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return {"score": 0.0, "status": "TLE", "error": f"timeout_{timeout_s}s"}
        for ln in reversed(proc.stdout.splitlines()):
            if ln.startswith("__RES__"):
                res = json.loads(ln[len("__RES__"):])
                res["status"] = "PASS" if res["score"] >= 99.9 else "PARTIAL"
                return res
        err = (proc.stderr or proc.stdout)[-400:]
        st = "PARSE_ERROR" if ("SyntaxError" in err or "IndentationError" in err) else "WRONG"
        return {"score": 0.0, "status": st, "error": err}


def run_suite(session) -> dict:
    rows = []
    w_sum = 0.0
    comp_w_sum = 0.0
    comp_w = 0.0
    for task in D1_V3_TASKS:
        resp = session.chat(
            [{"role": "user", "content": task["prompt"]}],
            max_tokens=32768, temperature=0.0, timeout_s=420, reasoning_effort="high",
        )
        if resp["status"] == "aborted_guardrail":
            rows.append({"id": task["id"], "score": 0.0, "status": "aborted_guardrail", "failure_tags": [FAIL_TRUNC]})
            continue
        code = extract_code(resp["content"], "python")
        grade = grade_python_code(code, task["harness"]) if code else {"score": 0.0, "status": "EMPTY"}
        truncated = (resp.get("finish_reason") == "length") or (resp["status"] != "ok")
        sc = float(grade.get("score", 0.0))
        tags = []
        if truncated: tags.append(FAIL_TRUNC)
        if sc < 100.0 and not truncated: tags.append(FAIL_LOGIC)
        w_sum += task["weight"] * sc
        if not truncated:
            comp_w_sum += task["weight"] * sc
            comp_w += task["weight"]
        print(
            f"  [D1-V3] {task['id']:16s}: score={sc:5.1f} st={grade.get('status')} finish={resp.get('finish_reason')} "
            f"detail={ {k:v for k,v in grade.items() if k not in ('score','status')} } tags={tags} "
            f"out={(resp.get('engine') or {}).get('output_tokens')} elapsed={resp['elapsed_s']}s",
            flush=True,
        )
        rows.append({
            "id": task["id"], "weight": task["weight"], "score": sc, "grade": grade,
            "finish_reason": resp.get("finish_reason"), "truncated": truncated,
            "failure_tags": tags, "elapsed_s": resp["elapsed_s"], "engine": resp["engine"],
        })
    return {
        "dimension": "D1_v3_apex_systems",
        "score": round(w_sum, 2),
        "algo_score_if_complete": round(comp_w_sum / comp_w, 2) if comp_w > 0 else 0.0,
        "completion_rate": round(comp_w, 2),
        "tasks": rows,
    }


def self_test() -> bool:
    ok = True
    for task in D1_V3_TASKS:
        gr = grade_python_code(task["ref_code"], task["harness"])
        gm = grade_python_code(task["mutant_code"], task["harness"])
        print(f"[D1-V3-SELFTEST] {task['id']}: ref={gr} | mutant={gm.get('score')}({gm.get('status')})")
        if gr.get("score") != 100.0 or gm.get("score", 100.0) >= 65.0:
            ok = False
    return ok
