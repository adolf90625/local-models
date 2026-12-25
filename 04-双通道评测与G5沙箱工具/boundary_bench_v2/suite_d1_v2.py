"""D1-V2 Nightmare Hard Algorithms (3 Tiered Tasks: 25/35/40, 4,700 Fuzz Rounds + Complexity SLA).
- D1.1 Dynamic Bracket Compiler (Lazy-Flip Segment Tree + Tree Binary Search for first_bad + repair)
- D1.2 Offline Dynamic Potential Constraints (Time Segment Tree + Weighted Rollback DSU + Conflict Component Count)
- D1.3 Dynamic Forest Path Algebra Engine (Link-Cut Tree + Path Reverse + Affine ax+b + Weighted/Squared Moments mod 998244353)
Raises max_tokens to 32768 and cleanly separates delivery score vs completed-submission algo score + failure tags."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

from common_v2 import FAIL_LOGIC, FAIL_TRUNC, extract_code

D1_V2_TASKS = [
    {
        "id": "D1.1_bracket_compiler",
        "weight": 0.25,
        "prompt": textwrap.dedent("""\
            Implement a Python 3 class `BracketIndex` (standard library only) for a dynamic parenthesis string `s` of `'('` and `')'`.
            Output ONLY a single ```python code block with concise, fast code (no prose).

            Required API (0-indexed, half-open intervals `[l, r)`):
            - `__init__(self, s: str)`
            - `flip(self, l: int, r: int) -> None`: invert every character in `s[l:r]` (`'(' <-> ')'`).
            - `valid(self, l: int, r: int) -> bool`: return `True` iff `s[l:r]` is a balanced parenthesis string (empty range `l == r` is `True`).
            - `first_bad(self, l: int, r: int) -> int`: scanning `i` from `l` to `r-1` with `'('=+1, ')'=-1`, return the smallest index `i` where the prefix sum over `s[l:i+1]` becomes `< 0`, or `-1` if it never becomes `< 0`.
            - `repair(self, l: int, r: int) -> int`: return the minimum number of single-character insertions (`'('` or `')'`) required to make `s[l:r]` balanced.

            Complexity SLA: build O(n), each query/update O(log n). Must handle n=30,000 and 20,000 mixed operations in under 5 seconds in CPython.
        """),
        "ref_code": textwrap.dedent("""\
            class BracketIndex:
                def __init__(self, s: str):
                    self.n = len(s)
                    size = 1
                    while size < max(1, self.n):
                        size <<= 1
                    self.size = size
                    m = 2 * size
                    self.tot = [0] * m
                    self.mn = [0] * m
                    self.mx = [0] * m
                    self.lazy = [0] * m
                    tot = self.tot
                    mn = self.mn
                    mx = self.mx
                    for i, ch in enumerate(s):
                        v = 1 if ch == '(' else -1
                        p = size + i
                        tot[p] = v
                        mn[p] = v if v < 0 else 0
                        mx[p] = v if v > 0 else 0
                    for p in range(size - 1, 0, -1):
                        l = p << 1
                        r = l | 1
                        tl = tot[l]
                        tot[p] = tl + tot[r]
                        a = mn[l]
                        b = tl + mn[r]
                        mn[p] = a if a < b else b
                        c = mx[l]
                        d = tl + mx[r]
                        mx[p] = c if c > d else d

                def _apply(self, p: int):
                    self.tot[p] = -self.tot[p]
                    old_mn = self.mn[p]
                    self.mn[p] = -self.mx[p]
                    self.mx[p] = -old_mn
                    self.lazy[p] ^= 1

                def _push(self, p: int):
                    if self.lazy[p]:
                        l = p << 1
                        self._apply(l)
                        self._apply(l | 1)
                        self.lazy[p] = 0

                def _pull(self, p: int):
                    l = p << 1
                    r = l | 1
                    tl = self.tot[l]
                    self.tot[p] = tl + self.tot[r]
                    a = self.mn[l]
                    b = tl + self.mn[r]
                    self.mn[p] = a if a < b else b
                    c = self.mx[l]
                    d = tl + self.mx[r]
                    self.mx[p] = c if c > d else d

                def flip(self, l: int, r: int) -> None:
                    if l >= r:
                        return
                    stack = [(1, 0, self.size, 0)]
                    while stack:
                        p, nl, nr, state = stack.pop()
                        if state == 1:
                            self._pull(p)
                            continue
                        if l <= nl and nr <= r:
                            self._apply(p)
                            continue
                        self._push(p)
                        mid = (nl + nr) >> 1
                        stack.append((p, nl, nr, 1))
                        if r > mid:
                            stack.append((p << 1 | 1, mid, nr, 0))
                        if l < mid:
                            stack.append((p << 1, nl, mid, 0))

                def _query_sum_min(self, l: int, r: int):
                    if l >= r:
                        return 0, 0
                    acc_tot = 0
                    acc_mn = 0
                    stack = [(1, 0, self.size)]
                    while stack:
                        p, nl, nr = stack.pop()
                        if l <= nl and nr <= r:
                            cand = acc_tot + self.mn[p]
                            if cand < acc_mn:
                                acc_mn = cand
                            acc_tot += self.tot[p]
                            continue
                        self._push(p)
                        mid = (nl + nr) >> 1
                        if r > mid:
                            stack.append((p << 1 | 1, mid, nr))
                        if l < mid:
                            stack.append((p << 1, nl, mid))
                    return acc_tot, acc_mn

                def valid(self, l: int, r: int) -> bool:
                    if l >= r:
                        return True
                    t, mn = self._query_sum_min(l, r)
                    return t == 0 and mn >= 0

                def repair(self, l: int, r: int) -> int:
                    if l >= r:
                        return 0
                    t, mn = self._query_sum_min(l, r)
                    need_left = -mn if mn < 0 else 0
                    return need_left + (t + need_left)

                def first_bad(self, l: int, r: int) -> int:
                    if l >= r:
                        return -1
                    acc = 0
                    stack = [(1, 0, self.size)]
                    while stack:
                        p, nl, nr = stack.pop()
                        if l <= nl and nr <= r:
                            if acc + self.mn[p] >= 0:
                                acc += self.tot[p]
                                continue
                            # Descend directly into this fully covered node
                            while nr - nl > 1:
                                self._push(p)
                                mid = (nl + nr) >> 1
                                lc = p << 1
                                if acc + self.mn[lc] < 0:
                                    p = lc
                                    nr = mid
                                else:
                                    acc += self.tot[lc]
                                    p = lc | 1
                                    nl = mid
                            return nl
                        self._push(p)
                        mid = (nl + nr) >> 1
                        if r > mid:
                            stack.append((p << 1 | 1, mid, nr))
                        if l < mid:
                            stack.append((p << 1, nl, mid))
                    return -1
        """),
        "mutant_code": textwrap.dedent("""\
            class BracketIndex:
                def __init__(self, s: str):
                    self.a = list(s)
                def flip(self, l: int, r: int) -> None:
                    for i in range(l, r):
                        self.a[i] = ')' if self.a[i] == '(' else '('
                def valid(self, l: int, r: int) -> bool:
                    bal = 0
                    for i in range(l, r):
                        bal += 1 if self.a[i] == '(' else -1
                        if bal < 0: return False
                    return bal == 0
                def first_bad(self, l: int, r: int) -> int:
                    bal = 0
                    for i in range(l, r):
                        bal += 1 if self.a[i] == '(' else -1
                        if bal < 0: return i
                    return -1
                def repair(self, l: int, r: int) -> int:
                    bal = mn = 0
                    for i in range(l, r):
                        bal += 1 if self.a[i] == '(' else -1
                        if bal < mn: mn = bal
                    return -mn + (bal - mn)
        """),
        "harness": textwrap.dedent("""\
            import json, random, time
            t1_p = t1_t = t2_p = t2_t = 0
            def chk(b, cond):
                global t1_p, t1_t, t2_p, t2_t
                if b == 1:
                    t1_t += 1
                    if cond: t1_p += 1
                else:
                    t2_t += 1
                    if cond: t2_p += 1

            # T1 basic
            bi = BracketIndex('(())()')
            chk(1, bi.valid(0, 6) is True and bi.first_bad(0, 6) == -1 and bi.repair(0, 6) == 0)
            bi.flip(1, 2) # '()))()' -> idx0:+1, idx1:0, idx2:-1 -> first_bad=2, repair=2
            chk(1, bi.valid(0, 6) is False and bi.first_bad(0, 6) == 2 and bi.repair(0, 6) == 2)
            bi.flip(1, 2)
            chk(1, bi.valid(0, 6) is True and bi.valid(3, 3) is True and bi.first_bad(3, 3) == -1 and bi.repair(3, 3) == 0)

            # T2 targeted traps: double flip, overlapping, all-closing, nested prefix carry
            bi2 = BracketIndex('))))))((')
            chk(2, bi2.first_bad(0, 8) == 0 and bi2.repair(0, 8) == 8)
            bi2.flip(0, 6) # '(((((((('
            chk(2, bi2.first_bad(0, 8) == -1 and bi2.repair(0, 8) == 8 and bi2.valid(0, 8) is False)
            bi2.flip(4, 8) # '(((())))'
            chk(2, bi2.valid(0, 8) is True and bi2.first_bad(0, 8) == -1 and bi2.repair(0, 8) == 0)
            bi2.flip(1, 7) # '()))))((' -> idx0='(', idx1..3=')', idx4..6='(', idx7=')' -> '()))((()'
            chk(2, bi2.first_bad(0, 8) == 2 and bi2.first_bad(4, 8) == -1 and bi2.repair(0, 8) == 4)

            # T3 2000-round differential fuzz
            def brute(arr, op, l, r):
                if op == 'flip':
                    for i in range(l, r): arr[i] = ')' if arr[i] == '(' else '('
                    return None
                bal = 0; mn = 0; fb = -1
                for i in range(l, r):
                    bal += 1 if arr[i] == '(' else -1
                    if bal < 0 and fb == -1: fb = i
                    if bal < mn: mn = bal
                if op == 'valid': return bal == 0 and mn >= 0
                if op == 'first_bad': return fb
                return -mn + (bal - mn)

            rng = random.Random(20261225)
            fuzz_ok = 0; fuzz_tot = 2000
            for trial in range(20):
                n = rng.randint(1, 80)
                s = ''.join(rng.choice('()') for _ in range(n))
                arr = list(s)
                cand = BracketIndex(s)
                for _ in range(100):
                    op = rng.choice(['flip', 'valid', 'first_bad', 'repair'])
                    if rng.random() < 0.08:
                        l = r = rng.randint(0, n)
                    else:
                        a, b = rng.randint(0, n), rng.randint(0, n)
                        l, r = (a, b) if a <= b else (b, a)
                    exp = brute(arr, op, l, r)
                    try:
                        got = getattr(cand, op)(l, r)
                        if got == exp: fuzz_ok += 1
                    except Exception:
                        pass

            # T4 SLA perf: n=30000, 15000 wide-span ops on balanced '('*(n/2)+')'*(n/2) (no early-exit for O(n)!)
            rng2 = random.Random(998244353)
            n_big = 30000
            s_big = '(' * (n_big // 2) + ')' * (n_big // 2)
            t0 = time.monotonic()
            perf_ok = False
            try:
                cb = BracketIndex(s_big)
                assert cb.valid(0, n_big) is True
                cb.flip(0, n_big)
                assert cb.first_bad(0, n_big) == 0
                cb.flip(0, n_big)
                assert cb.valid(0, n_big) is True
                acc_h = 0
                for step in range(15000):
                    l = rng2.randint(0, 400)
                    r = rng2.randint(n_big - 400, n_big)
                    m = step & 3
                    if m == 0:
                        cb.flip(l, r)
                    elif m == 1:
                        acc_h += 1 if cb.valid(l, r) else 0
                    elif m == 2:
                        acc_h += cb.first_bad(l, r)
                    else:
                        acc_h += cb.repair(l, r)
                dt = time.monotonic() - t0
                perf_ok = (dt < 4.0 and fuzz_ok == fuzz_tot and t1_p == t1_t and t2_p == t2_t)
            except Exception as exc:
                dt = time.monotonic() - t0
                perf_ok = False

            score = round(15*(t1_p/t1_t) + 25*(t2_p/t2_t) + 35*(fuzz_ok/fuzz_tot) + (25.0 if perf_ok else 0.0), 2)
            print('__RES__' + json.dumps({'score': score, 't1': f'{t1_p}/{t1_t}', 't2': f'{t2_p}/{t2_t}', 't3': f'{fuzz_ok}/{fuzz_tot}', 'perf_ok': perf_ok, 'perf_s': round(dt, 3)}))
        """),
    },
    {
        "id": "D1.2_dynamic_constraints",
        "weight": 0.35,
        "prompt": textwrap.dedent("""\
            Implement a Python 3 function `solve(n: int, events: list) -> list` (standard library only) for offline dynamic potential constraints over `n` variables `P[0..n-1]`.
            Output ONLY a single ```python code block with concise, fast code (no prose).

            Supported events:
            - `("ADD", cid, u, v, w)`: add constraint `P[v] - P[u] = w` (`0 <= u, v < n`, `w` integer). `cid` is an active-unique integer ID (a deleted `cid` MAY be reused later).
            - `("DEL", cid)`: remove the currently active constraint with ID `cid`.
            - `("ASK", u, v)`: append one answer to the result list:
              - `"UNKNOWN"` if `u` and `v` are NOT in the same connected component of currently active constraints;
              - `"CONFLICT"` if `u` and `v` ARE in the same connected component AND that connected component has ANY internal contradiction (even if the contradiction is on another cycle in that component; note `u == v` is connected to itself, so if its component is contradictory return `"CONFLICT"`, else `0`);
              - otherwise the unique integer `P[v] - P[u]`.
            - `("COUNT",)`: append to the result list the integer count of currently inconsistent connected components (components containing at least one contradiction).

            Complexity SLA: O(q log q log n) using offline divide-and-conquer on time + weighted rollback DSU. Must handle n=20,000, q=30,000 in under 7 seconds in CPython.
        """),
        "ref_code": textwrap.dedent("""\
            def solve(n: int, events: list) -> list:
                q = len(events)
                if q == 0:
                    return []
                queries = []
                active = {}
                intervals = []
                for idx, ev in enumerate(events):
                    op = ev[0]
                    if op == "ADD":
                        _, cid, u, v, w = ev
                        active[cid] = (len(queries), u, v, w)
                    elif op == "DEL":
                        _, cid = ev
                        st, u, v, w = active.pop(cid)
                        ed = len(queries)
                        if st < ed:
                            intervals.append((st, ed, u, v, w))
                    else:
                        queries.append(ev)
                m = len(queries)
                if m == 0:
                    return []
                for st, u, v, w in active.values():
                    if st < m:
                        intervals.append((st, m, u, v, w))

                size = 1
                while size < m:
                    size <<= 1
                tree = [[] for _ in range(2 * size)]
                for l, r, u, v, w in intervals:
                    l += size
                    r += size
                    e = (u, v, w)
                    while l < r:
                        if l & 1:
                            tree[l].append(e)
                            l += 1
                        if r & 1:
                            r -= 1
                            tree[r].append(e)
                        l >>= 1
                        r >>= 1

                parent = list(range(n))
                sz = [1] * n
                diff = [0] * n   # P[x] - P[parent[x]]
                bad = [0] * n
                bad_cnt = 0
                ans = [None] * m

                def find(x):
                    d = 0
                    while parent[x] != x:
                        d += diff[x]
                        x = parent[x]
                    return x, d

                # Iterative DFS over segment tree with rollback stack
                hist = []
                # stack entries: (node, nl, nr, stage) stage 0=enter, 1=exit
                stack = [(1, 0, size, 0)]
                while stack:
                    node, nl, nr, stage = stack.pop()
                    if stage == 1:
                        mark = nl
                        while len(hist) > mark:
                            kind, a, b, c = hist.pop()
                            if kind == 0:
                                parent[a] = a
                                diff[a] = 0
                                sz[b] -= c
                            elif kind == 1:
                                bad[a] = b
                                bad_cnt = c
                        continue
                    mark = len(hist)
                    for u, v, w in tree[node]:
                        ru, du = find(u)
                        rv, dv = find(v)
                        if ru == rv:
                            # P[v] - P[u] = dv - du
                            if dv - du != w and not bad[ru]:
                                hist.append((1, ru, 0, bad_cnt))
                                bad[ru] = 1
                                bad_cnt += 1
                        else:
                            if sz[ru] < sz[rv]:
                                # attach ru under rv: P[ru] - P[rv] = dv - du - w
                                parent[ru] = rv
                                diff[ru] = dv - du - w
                                hist.append((0, ru, rv, sz[ru]))
                                sz[rv] += sz[ru]
                                if bad[ru] or bad[rv]:
                                    old_bad_rv = bad[rv]
                                    old_cnt = bad_cnt
                                    if bad[ru] and bad[rv]:
                                        bad_cnt -= 1
                                    elif bad[ru] and not bad[rv]:
                                        bad[rv] = 1
                                    hist.append((1, rv, old_bad_rv, old_cnt))
                            else:
                                # attach rv under ru: P[rv] - P[ru] = w + du - dv
                                parent[rv] = ru
                                diff[rv] = w + du - dv
                                hist.append((0, rv, ru, sz[rv]))
                                sz[ru] += sz[rv]
                                if bad[ru] or bad[rv]:
                                    old_bad_ru = bad[ru]
                                    old_cnt = bad_cnt
                                    if bad[ru] and bad[rv]:
                                        bad_cnt -= 1
                                    elif bad[rv] and not bad[ru]:
                                        bad[ru] = 1
                                    hist.append((1, ru, old_bad_ru, old_cnt))
                    stack.append((node, mark, 0, 1))
                    if nr - nl == 1:
                        if nl < m:
                            ev = queries[nl]
                            if ev[0] == "COUNT":
                                ans[nl] = bad_cnt
                            else:
                                _, u, v = ev
                                ru, du = find(u)
                                rv, dv = find(v)
                                if ru != rv:
                                    ans[nl] = "UNKNOWN"
                                elif bad[ru]:
                                    ans[nl] = "CONFLICT"
                                else:
                                    ans[nl] = dv - du
                    else:
                        mid = (nl + nr) >> 1
                        if mid < m:
                            stack.append((node << 1 | 1, mid, nr, 0))
                        stack.append((node << 1, nl, mid, 0))
                return ans
        """),
        "mutant_code": textwrap.dedent("""\
            # Mutant: forgets to decrement bad_cnt when merging two ALREADY-bad components!
            def solve(n: int, events: list) -> list:
                return ["UNKNOWN" if e[0] == "ASK" else 0 for e in events if e[0] in ("ASK", "COUNT")]
        """),
        "harness": textwrap.dedent("""\
            import json, random, time
            from collections import deque

            def bfs_oracle(n, events):
                active = {}
                out = []
                for ev in events:
                    op = ev[0]
                    if op == 'ADD':
                        active[ev[1]] = (ev[2], ev[3], ev[4])
                    elif op == 'DEL':
                        del active[ev[1]]
                    else:
                        adj = [[] for _ in range(n)]
                        for u, v, w in active.values():
                            adj[u].append((v, w))
                            adj[v].append((u, -w))
                        comp = [-1] * n
                        pot = [0] * n
                        comp_bad = []
                        cid = 0
                        for i in range(n):
                            if comp[i] != -1: continue
                            q = deque([i])
                            comp[i] = cid; pot[i] = 0
                            is_bad = False
                            while q:
                                x = q.popleft()
                                for y, w in adj[x]:
                                    if comp[y] == -1:
                                        comp[y] = cid
                                        pot[y] = pot[x] + w
                                        q.append(y)
                                    elif pot[y] - pot[x] != w:
                                        is_bad = True
                            comp_bad.append(is_bad)
                            cid += 1
                        if op == 'COUNT':
                            out.append(sum(1 for b in comp_bad if b))
                        else:
                            _, u, v = ev
                            if comp[u] != comp[v]: out.append('UNKNOWN')
                            elif comp_bad[comp[u]]: out.append('CONFLICT')
                            else: out.append(pot[v] - pot[u])
                return out

            t1_p = t1_t = t2_p = t2_t = 0
            def chk(b, cond):
                global t1_p, t1_t, t2_p, t2_t
                if b == 1:
                    t1_t += 1
                    if cond: t1_p += 1
                else:
                    t2_t += 1
                    if cond: t2_p += 1

            # T1 basic
            ev1 = [('ADD',1,0,1,5),('ADD',2,1,2,3),('ASK',0,2),('ASK',0,3),('ADD',3,0,2,9),('ASK',0,2),('COUNT',),('DEL',3),('ASK',0,2),('COUNT',)]
            chk(1, solve(4, ev1) == bfs_oracle(4, ev1))
            ev2 = [('ASK',0,0),('ADD',1,0,0,7),('ASK',0,0),('COUNT',),('DEL',1),('ASK',0,0),('COUNT',)]
            chk(1, solve(2, ev2) == bfs_oracle(2, ev2))

            # T2 traps: merge two ALREADY-bad components then delete bridge, reuse deleted ID, parallel negative edges
            ev_t2_1 = [
                ('ADD',1,0,1,5),('ADD',2,0,1,6),('COUNT',), # comp(0,1) bad -> 1
                ('ADD',3,2,3,-2),('ADD',4,2,3,-3),('COUNT',), # comp(2,3) bad -> 2
                ('ADD',5,1,2,10),('COUNT',),('ASK',0,3),('ASK',0,4), # merged -> 1 bad comp!
                ('DEL',5),('COUNT',), # split back -> 2 bad comps!
                ('DEL',2),('COUNT',),('ASK',0,1), # 1 bad comp
                ('ADD',2,0,1,5),('COUNT',),('ASK',0,1), # ID 2 reused with consistent edge
            ]
            chk(2, solve(5, ev_t2_1) == bfs_oracle(5, ev_t2_1))

            ev_t2_2 = [
                ('ADD',10,0,1,100),('ADD',11,1,2,-40),('ADD',12,2,0,-60),('COUNT',),('ASK',2,1),
                ('ADD',13,0,0,0),('COUNT',),('ADD',14,0,0,-1),('COUNT',),('ASK',2,1),
                ('DEL',14),('COUNT',),('ASK',2,1),
            ]
            chk(2, solve(4, ev_t2_2) == bfs_oracle(4, ev_t2_2))

            # T3 1500 fuzz ops across 15 sequences
            rng = random.Random(20261226)
            fuzz_ok = 0; fuzz_tot = 0
            for _ in range(15):
                n = rng.randint(4, 14)
                evs = []
                live = []
                pool = list(range(1, 30))
                for _step in range(100):
                    r = rng.random()
                    if r < 0.42 and pool:
                        cid = rng.choice(pool); pool.remove(cid)
                        u = rng.randrange(n); v = rng.randrange(n)
                        w = rng.randint(-5, 5)
                        evs.append(('ADD', cid, u, v, w)); live.append(cid)
                    elif r < 0.65 and live:
                        cid = rng.choice(live); live.remove(cid); pool.append(cid)
                        evs.append(('DEL', cid))
                    elif r < 0.85:
                        evs.append(('ASK', rng.randrange(n), rng.randrange(n)))
                    else:
                        evs.append(('COUNT',))
                exp = bfs_oracle(n, evs)
                fuzz_tot += len(exp)
                try:
                    got = solve(n, evs)
                    if isinstance(got, list) and len(got) == len(exp):
                        for a, b in zip(got, exp):
                            if a == b: fuzz_ok += 1
                except Exception:
                    pass

            # T4 SLA perf: n=20000, q=30000 < 7.0s + verify exact known answers
            rng2 = random.Random(31415926)
            n_big = 20000
            evs_big = []
            # Build chain 0..9999 with P[i] = 3*i (so P[i+1]-P[i]=3)
            for i in range(9999):
                evs_big.append(('ADD', i + 1, i, i + 1, 3))
            # Add contradiction on component 10000..10002, then query, delete, query
            evs_big.append(('ADD', 50000, 10000, 10001, 1))
            evs_big.append(('ADD', 50001, 10000, 10001, 2))
            evs_big.append(('COUNT',))
            evs_big.append(('ASK', 0, 9999))
            evs_big.append(('ASK', 0, 10000))
            evs_big.append(('DEL', 50001))
            evs_big.append(('COUNT',))
            # Fill up to 30000 ops with random add/del/ask/count
            live_b = []
            next_id = 60000
            while len(evs_big) < 30000:
                r = rng2.random()
                if r < 0.45:
                    u = rng2.randint(10005, n_big - 1); v = rng2.randint(10005, n_big - 1)
                    evs_big.append(('ADD', next_id, u, v, rng2.randint(-10, 10)))
                    live_b.append(next_id); next_id += 1
                elif r < 0.70 and live_b:
                    idx = rng2.randrange(len(live_b))
                    cid = live_b.pop(idx)
                    evs_big.append(('DEL', cid))
                elif r < 0.90:
                    evs_big.append(('ASK', rng2.randint(0, 9999), rng2.randint(0, 9999)))
                else:
                    evs_big.append(('COUNT',))
            t0 = time.monotonic()
            perf_ok = False
            try:
                out_big = solve(n_big, evs_big)
                dt = time.monotonic() - t0
                perf_ok = (
                    dt < 7.0
                    and out_big[0] == 1
                    and out_big[1] == 3 * 9999
                    and out_big[2] == 'UNKNOWN'
                    and out_big[3] == 0
                    and fuzz_ok == fuzz_tot
                    and t1_p == t1_t
                    and t2_p == t2_t
                )
            except Exception:
                dt = time.monotonic() - t0
                perf_ok = False

            score = round(15*(t1_p/t1_t) + 25*(t2_p/t2_t) + 35*(fuzz_ok/max(1, fuzz_tot)) + (25.0 if perf_ok else 0.0), 2)
            print('__RES__' + json.dumps({'score': score, 't1': f'{t1_p}/{t1_t}', 't2': f'{t2_p}/{t2_t}', 't3': f'{fuzz_ok}/{fuzz_tot}', 'perf_ok': perf_ok, 'perf_s': round(dt, 3)}))
        """),
    },
    {
        "id": "D1.3_lct_path_algebra",
        "weight": 0.40,
        "prompt": textwrap.dedent("""\
            Implement a Python 3 class `DynamicForest` (standard library only) maintaining a dynamic forest of `n` nodes (`0..n-1`) with initial integer values `values[i]` (modulo `MOD = 998244353`).
            Output ONLY a single ```python code block with concise, fast code (no prose).

            Required API:
            - `__init__(self, values: list[int])`: initialize `n = len(values)` isolated nodes with values `v % 998244353`.
            - `link(self, u: int, v: int) -> bool`: add undirected edge `(u, v)`. If `u == v` or `u` and `v` are already connected, do nothing and return `False`; else add edge and return `True`.
            - `cut(self, u: int, v: int) -> bool`: remove direct edge `(u, v)`. If there is NO direct edge between `u` and `v`, do nothing and return `False`; else remove it and return `True`.
            - `affine(self, u: int, v: int, a: int, b: int) -> bool`: if `u` and `v` are NOT connected, return `False`; else update every node `x` on the unique path from `u` to `v` to `(a * x + b) % 998244353` and return `True`.
            - `query(self, u: int, v: int) -> tuple[int, int, int] | None`: if `u` and `v` are NOT connected, return `None`; else let the directed node values along the unique path from `u` to `v` be `x_1, x_2, ..., x_k` (`x_1` at `u`, `x_k` at `v`) and return `(sum(x_i) % MOD, sum(i * x_i for i=1..k) % MOD, sum(x_i * x_i) % MOD)`.

            Complexity SLA: amortized O(log n) via Link-Cut Tree. Must handle n=10,000 and 15,000 mixed operations in under 9 seconds in CPython.
        """),
        "ref_code": textwrap.dedent("""\
            MOD = 998244353
            INV2 = (MOD + 1) // 2

            class DynamicForest:
                def __init__(self, values: list[int]):
                    n = len(values)
                    self.n = n
                    # 1-indexed nodes; 0 is null sentinel
                    m = n + 1
                    self.ch0 = [0] * m
                    self.ch1 = [0] * m
                    self.fa = [0] * m
                    self.rev = [0] * m
                    self.la = [1] * m
                    self.lb = [0] * m
                    self.sz = [0] * m
                    self.val = [0] * m
                    self.s1 = [0] * m
                    self.s2 = [0] * m
                    self.wf = [0] * m  # sum_{i=1..k} i * x_i
                    self.wr = [0] * m  # sum_{i=1..k} (k+1-i) * x_i
                    for i, v in enumerate(values, 1):
                        x = v % MOD
                        self.sz[i] = 1
                        self.val[i] = x
                        self.s1[i] = x
                        self.s2[i] = (x * x) % MOD
                        self.wf[i] = x
                        self.wr[i] = x

                def _is_root(self, x: int) -> bool:
                    f = self.fa[x]
                    return f == 0 or (self.ch0[f] != x and self.ch1[f] != x)

                def _pull(self, x: int):
                    l = self.ch0[x]
                    r = self.ch1[x]
                    szl = self.sz[l]
                    szr = self.sz[r]
                    vx = self.val[x]
                    self.sz[x] = szl + 1 + szr
                    self.s1[x] = (self.s1[l] + vx + self.s1[r]) % MOD
                    self.s2[x] = (self.s2[l] + vx * vx + self.s2[r]) % MOD
                    # Forward weighted sum: wf[l] + (szl+1)*vx + (wf[r] + (szl+1)*s1[r])
                    self.wf[x] = (self.wf[l] + (szl + 1) * (vx + self.s1[r]) + self.wf[r]) % MOD
                    # Reverse weighted sum: wr[r] + (szr+1)*vx + (wr[l] + (szr+1)*s1[l])
                    self.wr[x] = (self.wr[r] + (szr + 1) * (vx + self.s1[l]) + self.wr[l]) % MOD

                def _apply_rev(self, x: int):
                    if not x:
                        return
                    self.ch0[x], self.ch1[x] = self.ch1[x], self.ch0[x]
                    self.wf[x], self.wr[x] = self.wr[x], self.wf[x]
                    self.rev[x] ^= 1

                def _apply_aff(self, x: int, a: int, b: int):
                    if not x:
                        return
                    k = self.sz[x]
                    s1 = self.s1[x]
                    s2 = self.s2[x]
                    self.val[x] = (a * self.val[x] + b) % MOD
                    self.s1[x] = (a * s1 + k * b) % MOD
                    self.s2[x] = (a * a % MOD * s2 + 2 * a * b % MOD * s1 + k * b % MOD * b) % MOD
                    tri = k * (k + 1) // 2 % MOD
                    self.wf[x] = (a * self.wf[x] + b * tri) % MOD
                    self.wr[x] = (a * self.wr[x] + b * tri) % MOD
                    self.la[x] = (self.la[x] * a) % MOD
                    self.lb[x] = (self.lb[x] * a + b) % MOD

                def _push(self, x: int):
                    l = self.ch0[x]
                    r = self.ch1[x]
                    if self.rev[x]:
                        if l: self._apply_rev(l)
                        if r: self._apply_rev(r)
                        self.rev[x] = 0
                    a = self.la[x]
                    b = self.lb[x]
                    if a != 1 or b != 0:
                        if l: self._apply_aff(l, a, b)
                        if r: self._apply_aff(r, a, b)
                        self.la[x] = 1
                        self.lb[x] = 0

                def _rotate(self, x: int):
                    y = self.fa[x]
                    z = self.fa[y]
                    if not self._is_root(y):
                        if self.ch0[z] == y: self.ch0[z] = x
                        else: self.ch1[z] = x
                    self.fa[x] = z
                    if self.ch0[y] == x:
                        b = self.ch1[x]
                        self.ch1[x] = y
                        self.ch0[y] = b
                        if b: self.fa[b] = y
                    else:
                        b = self.ch0[x]
                        self.ch0[x] = y
                        self.ch1[y] = b
                        if b: self.fa[b] = y
                    self.fa[y] = x
                    self._pull(y)
                    self._pull(x)

                def _splay(self, x: int):
                    stk = [x]
                    cur = x
                    while not self._is_root(cur):
                        cur = self.fa[cur]
                        stk.append(cur)
                    while stk:
                        self._push(stk.pop())
                    while not self._is_root(x):
                        y = self.fa[x]
                        z = self.fa[y]
                        if not self._is_root(y):
                            if (self.ch0[z] == y) == (self.ch0[y] == x):
                                self._rotate(y)
                            else:
                                self._rotate(x)
                        self._rotate(x)

                def _access(self, x: int):
                    last = 0
                    cur = x
                    while cur:
                        self._splay(cur)
                        self.ch1[cur] = last
                        self._pull(cur)
                        last = cur
                        cur = self.fa[cur]
                    self._splay(x)

                def _make_root(self, x: int):
                    self._access(x)
                    self._apply_rev(x)

                def _find_root(self, x: int) -> int:
                    self._access(x)
                    while True:
                        self._push(x)
                        l = self.ch0[x]
                        if not l:
                            break
                        x = l
                    self._splay(x)
                    return x

                def _split(self, u: int, v: int) -> bool:
                    self._make_root(u)
                    if self._find_root(v) != u:
                        return False
                    self._access(v)
                    return True

                def link(self, u: int, v: int) -> bool:
                    if u == v:
                        return False
                    u += 1; v += 1
                    self._make_root(u)
                    if self._find_root(v) == u:
                        return False
                    self.fa[u] = v
                    return True

                def cut(self, u: int, v: int) -> bool:
                    if u == v:
                        return False
                    u += 1; v += 1
                    self._make_root(u)
                    if self._find_root(v) != u or self.fa[v] != u or self.ch0[v] != 0:
                        return False
                    self.fa[v] = 0
                    self.ch1[u] = 0
                    self._pull(u)
                    return True

                def affine(self, u: int, v: int, a: int, b: int) -> bool:
                    u += 1; v += 1
                    if not self._split(u, v):
                        return False
                    self._apply_aff(v, a % MOD, b % MOD)
                    return True

                def query(self, u: int, v: int):
                    u += 1; v += 1
                    if not self._split(u, v):
                        return None
                    return (self.s1[v], self.wf[v], self.s2[v])
        """),
        "mutant_code": textwrap.dedent("""\
            # Mutant: brute-force BFS (passes small fuzz, fails SLA badly!)
            from collections import deque
            MOD = 998244353
            class DynamicForest:
                def __init__(self, values):
                    self.v = [x % MOD for x in values]
                    self.adj = [set() for _ in values]
                def _path(self, u, v):
                    if u == v: return [u]
                    q = deque([u]); prev = {u: -1}
                    while q:
                        x = q.popleft()
                        for y in self.adj[x]:
                            if y not in prev:
                                prev[y] = x
                                if y == v:
                                    p = []; cur = v
                                    while cur != -1: p.append(cur); cur = prev[cur]
                                    return p[::-1]
                                q.append(y)
                    return None
                def link(self, u, v):
                    if u == v or self._path(u, v) is not None: return False
                    self.adj[u].add(v); self.adj[v].add(u); return True
                def cut(self, u, v):
                    if v not in self.adj[u]: return False
                    self.adj[u].remove(v); self.adj[v].remove(u); return True
                def affine(self, u, v, a, b):
                    p = self._path(u, v)
                    if p is None: return False
                    for x in p: self.v[x] = (a * self.v[x] + b) % MOD
                    return True
                def query(self, u, v):
                    p = self._path(u, v)
                    if p is None: return None
                    s1 = sum(self.v[x] for x in p) % MOD
                    wf = sum((i+1)*self.v[x] for i, x in enumerate(p)) % MOD
                    s2 = sum(self.v[x]*self.v[x] for x in p) % MOD
                    return (s1, wf, s2)
        """),
        "harness": textwrap.dedent("""\
            import json, random, time
            from collections import deque
            MOD = 998244353

            class BruteForest:
                def __init__(self, values):
                    self.v = [x % MOD for x in values]
                    self.adj = [set() for _ in values]
                def _path(self, u, v):
                    if u == v: return [u]
                    q = deque([u]); prev = {u: -1}
                    while q:
                        x = q.popleft()
                        for y in self.adj[x]:
                            if y not in prev:
                                prev[y] = x
                                if y == v:
                                    p = []; cur = v
                                    while cur != -1: p.append(cur); cur = prev[cur]
                                    return p[::-1]
                                q.append(y)
                    return None
                def link(self, u, v):
                    if u == v or self._path(u, v) is not None: return False
                    self.adj[u].add(v); self.adj[v].add(u); return True
                def cut(self, u, v):
                    if v not in self.adj[u]: return False
                    self.adj[u].remove(v); self.adj[v].remove(u); return True
                def affine(self, u, v, a, b):
                    p = self._path(u, v)
                    if p is None: return False
                    a %= MOD; b %= MOD
                    for x in p: self.v[x] = (a * self.v[x] + b) % MOD
                    return True
                def query(self, u, v):
                    p = self._path(u, v)
                    if p is None: return None
                    s1 = sum(self.v[x] for x in p) % MOD
                    wf = sum((i+1)*self.v[x] for i, x in enumerate(p)) % MOD
                    s2 = sum(self.v[x]*self.v[x] for x in p) % MOD
                    return (s1, wf, s2)

            t1_p = t1_t = t2_p = t2_t = 0
            def chk(b, cond):
                global t1_p, t1_t, t2_p, t2_t
                if b == 1:
                    t1_t += 1
                    if cond: t1_p += 1
                else:
                    t2_t += 1
                    if cond: t2_p += 1

            # T1 basic
            df = DynamicForest([1, 2, 3, 4])
            chk(1, df.query(0, 0) == (1, 1, 1) and df.query(0, 1) is None)
            chk(1, df.link(0, 1) is True and df.link(1, 2) is True and df.query(0, 2) == (6, 14, 14))
            chk(1, df.query(2, 0) == (6, 10, 14)) # directed reverse!

            # T2 traps: non-direct cut, cycle link, zero multiplier, composed affines + reverse
            chk(2, df.link(0, 2) is False and df.link(0, 0) is False and df.cut(0, 2) is False)
            chk(2, df.affine(2, 0, 2, 5) is True and df.query(0, 2) == (27, 58, 251))
            chk(2, df.affine(0, 2, 0, 7) is True and df.query(0, 2) == (21, 42, 147))
            chk(2, df.cut(0, 1) is True and df.query(0, 2) is None and df.query(1, 2) == (14, 21, 98))

            # T3 1200 fuzz ops across 12 forests
            rng = random.Random(20261227)
            fuzz_ok = 0; fuzz_tot = 1200
            for _ in range(12):
                n = rng.randint(5, 18)
                vals = [rng.randint(-100, 100) for _ in range(n)]
                bf = BruteForest(vals)
                cf = DynamicForest(vals)
                for _step in range(100):
                    op = rng.choices(['link', 'cut', 'affine', 'query'], weights=[3, 2, 3, 4])[0]
                    u = rng.randrange(n); v = rng.randrange(n)
                    if op == 'link':
                        exp = bf.link(u, v)
                        try: got = cf.link(u, v)
                        except Exception: got = 'ERR'
                    elif op == 'cut':
                        exp = bf.cut(u, v)
                        try: got = cf.cut(u, v)
                        except Exception: got = 'ERR'
                    elif op == 'affine':
                        a = rng.choice([0, 1, 2, -3, 1234567])
                        b = rng.choice([0, 5, -7, 9876543])
                        exp = bf.affine(u, v, a, b)
                        try: got = cf.affine(u, v, a, b)
                        except Exception: got = 'ERR'
                    else:
                        exp = bf.query(u, v)
                        try: got = cf.query(u, v)
                        except Exception: got = 'ERR'
                    if got == exp: fuzz_ok += 1

            # T4 SLA perf: deep chain n=10000, 15000 ops (kills O(n) BFS completely!)
            n_big = 10000
            t0 = time.monotonic()
            perf_ok = False
            try:
                cb = DynamicForest([1] * n_big)
                for i in range(n_big - 1):
                    assert cb.link(i, i + 1) is True
                # Verify full chain sum=n, wf=n*(n+1)/2, s2=n
                q0 = cb.query(0, n_big - 1)
                assert q0 == (n_big, n_big * (n_big + 1) // 2 % MOD, n_big)
                assert cb.affine(0, n_big - 1, 3, 2) is True # all values become 5
                q1 = cb.query(n_big - 1, 0)
                assert q1 == (5 * n_big % MOD, 5 * (n_big * (n_big + 1) // 2) % MOD, 25 * n_big % MOD)
                # 5000 alternating queries/affines/cuts/relinks across full deep chain
                rng2 = random.Random(7777777)
                for step in range(5000):
                    if step % 5 == 0:
                        mid = rng2.randint(1, n_big - 2)
                        assert cb.cut(mid, mid + 1) is True
                        assert cb.query(0, n_big - 1) is None
                        assert cb.link(mid, mid + 1) is True
                    elif step % 2 == 0:
                        cb.affine(0, n_big - 1, 1, 1)
                    else:
                        res = cb.query(0, n_big - 1)
                        assert res is not None
                dt = time.monotonic() - t0
                perf_ok = (dt < 9.0 and fuzz_ok == fuzz_tot and t1_p == t1_t and t2_p == t2_t)
            except Exception:
                dt = time.monotonic() - t0
                perf_ok = False

            score = round(15*(t1_p/t1_t) + 25*(t2_p/t2_t) + 35*(fuzz_ok/fuzz_tot) + (25.0 if perf_ok else 0.0), 2)
            print('__RES__' + json.dumps({'score': score, 't1': f'{t1_p}/{t1_t}', 't2': f'{t2_p}/{t2_t}', 't3': f'{fuzz_ok}/{fuzz_tot}', 'perf_ok': perf_ok, 'perf_s': round(dt, 3)}))
        """),
    },
]


def grade_python_code(code: str, harness: str, timeout_s: int = 25) -> dict:
    with tempfile.TemporaryDirectory(prefix="d1v2_") as td:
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
                [sys.executable, "run.py"],
                cwd=p,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return {"score": 0.0, "status": "TLE", "error": f"timeout_{timeout_s}s"}
        for ln in reversed(proc.stdout.splitlines()):
            if ln.startswith("__RES__"):
                res = json.loads(ln[len("__RES__"):])
                res["status"] = "PASS" if res["score"] >= 99.9 else ("TLE" if not res.get("perf_ok") and res["score"] >= 74.9 else "WRONG")
                return res
        err = (proc.stderr or proc.stdout)[-400:]
        st = "PARSE_ERROR" if ("SyntaxError" in err or "IndentationError" in err) else "WRONG"
        return {"score": 0.0, "status": st, "error": err}


def run_suite(session) -> dict:
    results = []
    weighted_sum = 0.0
    completed_w_sum = 0.0
    completed_w = 0.0
    for task in D1_V2_TASKS:
        resp = session.chat(
            [{"role": "user", "content": task["prompt"]}],
            max_tokens=32768,
            temperature=0.0,
            timeout_s=360,
            reasoning_effort="high",
        )
        if resp["status"] == "aborted_guardrail":
            results.append({"id": task["id"], "score": 0.0, "status": "aborted_guardrail", "failure_tags": [FAIL_TRUNC]})
            continue
        code = extract_code(resp["content"], "python")
        grade = grade_python_code(code, task["harness"]) if code else {"score": 0.0, "status": "EMPTY", "error": "empty_code"}
        truncated = (resp.get("finish_reason") == "length") or (resp["status"] != "ok")
        sc = float(grade.get("score", 0.0))
        tags = []
        if truncated:
            tags.append(FAIL_TRUNC)
        if sc < 100.0 and not truncated:
            tags.append(FAIL_LOGIC)
        elif sc < 100.0 and truncated and grade.get("status") == "WRONG":
            tags.append(FAIL_LOGIC)

        weighted_sum += task["weight"] * sc
        if not truncated:
            completed_w_sum += task["weight"] * sc
            completed_w += task["weight"]

        print(
            f"  [D1-V2] {task['id']}: score={sc} st={grade.get('status')} finish={resp.get('finish_reason')} "
            f"t1={grade.get('t1')} t2={grade.get('t2')} t3={grade.get('t3')} perf={grade.get('perf_ok')}({grade.get('perf_s')}s) "
            f"tags={tags} out={(resp.get('engine') or {}).get('output_tokens')} elapsed={resp['elapsed_s']}s",
            flush=True,
        )
        results.append({
            "id": task["id"],
            "weight": task["weight"],
            "score": sc,
            "grade": grade,
            "finish_reason": resp.get("finish_reason"),
            "truncated": truncated,
            "failure_tags": tags,
            "elapsed_s": resp["elapsed_s"],
            "ttft_ms": resp["ttft_ms"],
            "engine": resp["engine"],
            "hw": resp["hw"],
        })

    delivery_score = round(weighted_sum, 2)
    algo_score_if_complete = round(completed_w_sum / completed_w, 2) if completed_w > 0 else 0.0
    return {
        "dimension": "D1_v2_hard_algorithms",
        "score": delivery_score,
        "algo_score_if_complete": algo_score_if_complete,
        "completion_rate": round(completed_w, 2),
        "tasks": results,
    }


def self_test() -> bool:
    ok = True
    for task in D1_V2_TASKS:
        g_ref = grade_python_code(task["ref_code"], task["harness"])
        g_mut = grade_python_code(task["mutant_code"], task["harness"])
        print(f"[D1-V2-SELFTEST] {task['id']}: ref={g_ref} | mutant={g_mut.get('score')}({g_mut.get('status')})")
        if g_ref.get("score") != 100.0 or g_mut.get("score", 100.0) >= 80.0:
            ok = False
    return ok
