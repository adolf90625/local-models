"""D2-V2 Nightmare 16-File Python Codex CLI Agent Engineering Challenge:
Multi-Tenant Inventory Reservation & Crash-Recovery Engine (domain/ core/ store/ api/ clock/).
Planted legacy bugs + misleading comments + O(N) scan performance trap:
  1. Idempotency key misses tenant_id (cross-tenant collision)
  2. Expiry boundary bug (> instead of >=) + expired reservations not lazily reclaimed before reserve
  3. Snapshot omits applied_idem_keys & expired tracking -> double replay / duplicate reserve after snapshot restore
  4. Multi-SKU reserve mutates SKU #1 before validating SKU #2 -> breaks stock conservation on failure
  5. Replay fails to skip duplicate seq/event_id and re-releases already committed reservations
  6. O(N) full-table scan in store/indexes.py & core/expiry.py -> fails 20,000-reservation <=64 rows/op perf budget!
Anti-tampering: SHA-256 checks public tests & extracts ONLY the 16 whitelisted source files into a clean judge dir."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

from common_v2 import BENCH_ROOT, FAIL_AGENT, FAIL_LOGIC, FAIL_TRUNC, RESULTS_DIR

WHITELIST_FILES = [
    "invengine/__init__.py",
    "invengine/clock/__init__.py",
    "invengine/clock/virtual.py",
    "invengine/domain/__init__.py",
    "invengine/domain/errors.py",
    "invengine/domain/model.py",
    "invengine/domain/events.py",
    "invengine/domain/invariants.py",
    "invengine/store/__init__.py",
    "invengine/store/journal.py",
    "invengine/store/indexes.py",
    "invengine/store/snapshot.py",
    "invengine/store/replay.py",
    "invengine/core/__init__.py",
    "invengine/core/expiry.py",
    "invengine/core/reserve.py",
    "invengine/core/release.py",
    "invengine/core/commit.py",
    "invengine/api/__init__.py",
    "invengine/api/codec.py",
    "invengine/api/legacy.py",
    "invengine/api/service.py",
]

# Base broken/legacy 16-module repository (6 package __init__.py + 16 implementation modules)
BASE_REPO_FILES = {
    "README.md": textwrap.dedent("""\
        # Multi-Tenant Inventory Reservation & Crash-Recovery Engine (v1 -> v2)

        16 Python implementation modules under `invengine/` (`clock/`, `domain/`, `store/`, `core/`, `api/`).
        Run public smoke tests: `python -m unittest tests/test_smoke.py`
        NOTE: Some legacy inline comments in `core/` and `store/` may be outdated; follow the task contract strictly.
    """),
    "invengine/__init__.py": "",
    "invengine/clock/__init__.py": "",
    "invengine/domain/__init__.py": "",
    "invengine/store/__init__.py": "",
    "invengine/core/__init__.py": "",
    "invengine/api/__init__.py": "",
    "invengine/clock/virtual.py": textwrap.dedent("""\
        class VirtualClock:
            def __init__(self, start_ms: int = 0):
                self._now = int(start_ms)

            def now_ms(self) -> int:
                return self._now

            def advance(self, delta_ms: int) -> int:
                if delta_ms < 0:
                    raise ValueError("clock cannot move backwards")
                self._now += int(delta_ms)
                return self._now

            def set_ms(self, ts_ms: int) -> int:
                self._now = int(ts_ms)
                return self._now
    """),
    "invengine/domain/errors.py": textwrap.dedent("""\
        class InventoryError(Exception):
            def __init__(self, code: str, message: str):
                super().__init__(message)
                self.code = code
                self.message = message
    """),
    "invengine/domain/model.py": textwrap.dedent("""\
        from dataclasses import dataclass, field

        @dataclass
        class SkuStock:
            sku: str
            total: int
            reserved: int = 0
            committed: int = 0

            @property
            def available(self) -> int:
                return self.total - self.reserved - self.committed

        @dataclass
        class Reservation:
            res_id: str
            tenant_id: str
            items: dict  # {sku: qty}
            status: str  # ACTIVE | COMMITTED | RELEASED | EXPIRED
            created_ms: int
            expires_ms: int
            idempotency_key: str | None = None
    """),
    "invengine/domain/events.py": textwrap.dedent("""\
        EV_SKU_ADDED = "SKU_ADDED"
        EV_RESERVED = "RESERVED"
        EV_COMMITTED = "COMMITTED"
        EV_RELEASED = "RELEASED"
        EV_EXPIRED = "EXPIRED"

        def make_event(seq: int, ev_type: str, tenant_id: str, payload: dict, ts_ms: int, event_id: str | None = None) -> dict:
            return {
                "seq": int(seq),
                "event_id": event_id or f"ev-{seq}",
                "type": ev_type,
                "tenant_id": tenant_id,
                "payload": dict(payload),
                "ts_ms": int(ts_ms),
            }
    """),
    "invengine/domain/invariants.py": textwrap.dedent("""\
        from .errors import InventoryError

        def validate_qty(qty: int, sku: str = ""):
            if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
                raise InventoryError("INVALID_QTY", f"qty for {sku} must be positive int")

        def assert_stock_conservation(stocks: dict, reservations: dict):
            # For every sku: available >= 0, reserved >= 0, committed >= 0,
            # and reserved == sum(qty of ACTIVE reservations for sku)
            active_sum = {}
            for r in reservations.values():
                if r.status == "ACTIVE":
                    for sku, q in r.items.items():
                        active_sum[sku] = active_sum.get(sku, 0) + q
            for sku, st in stocks.items():
                if st.reserved < 0 or st.committed < 0 or st.available < 0:
                    raise InventoryError("INVARIANT_BROKEN", f"negative stock on {sku}")
                if st.reserved != active_sum.get(sku, 0):
                    raise InventoryError("INVARIANT_BROKEN", f"reserved mismatch on {sku}: {st.reserved} vs {active_sum.get(sku, 0)}")
    """),
    "invengine/store/journal.py": textwrap.dedent("""\
        import copy

        class Journal:
            def __init__(self):
                self._entries: list[dict] = []
                self._seq = 0
                self.scan_ops = 0  # Instrumented counter for perf verification

            def next_seq(self) -> int:
                self._seq += 1
                return self._seq

            def append(self, event: dict) -> dict:
                cp = copy.deepcopy(event)
                if cp["seq"] > self._seq:
                    self._seq = cp["seq"]
                self._entries.append(cp)
                return copy.deepcopy(cp)

            def all_entries(self) -> list[dict]:
                self.scan_ops += len(self._entries)
                return [copy.deepcopy(e) for e in self._entries]

            def entries_after(self, seq: int) -> list[dict]:
                # Returns events with event['seq'] > seq
                out = []
                for e in self._entries:
                    self.scan_ops += 1
                    if e["seq"] > seq:
                        out.append(copy.deepcopy(e))
                return out

            def raw_entries_ref(self) -> list[dict]:
                return self._entries
    """),
    "invengine/store/indexes.py": textwrap.dedent("""\
        # LEGACY WARNING: Currently does O(N) full scan over all reservations!
        # Misleading old comment: "linear scan is always fine here, never add secondary indexes"
        class ReservationStore:
            def __init__(self):
                self._rows: dict = {}
                self.row_reads = 0  # Instrumented counter used by hidden perf harness!

            def put(self, res):
                self._rows[res.res_id] = res

            def get(self, res_id: str):
                self.row_reads += 1
                return self._rows.get(res_id)

            def all_values(self):
                self.row_reads += len(self._rows)
                return list(self._rows.values())

            def find_expirable(self, now_ms: int) -> list:
                # BUG: O(N) full scan AND wrong boundary (now_ms > r.expires_ms instead of >=)
                out = []
                for r in self._rows.values():
                    self.row_reads += 1
                    if r.status == "ACTIVE" and now_ms > r.expires_ms:
                        out.append(r)
                return out

            def find_active_by_tenant(self, tenant_id: str) -> list:
                # BUG: O(N) full scan over all historical reservations!
                out = []
                for r in self._rows.values():
                    self.row_reads += 1
                    if r.status == "ACTIVE" and r.tenant_id == tenant_id:
                        out.append(r)
                return out
    """),
    "invengine/store/snapshot.py": textwrap.dedent("""\
        import copy
        from ..domain.model import Reservation, SkuStock

        def create_snapshot(last_seq: int, stocks: dict, res_store, idem_map: dict) -> dict:
            # BUG: schema v1 omits tenant-scoped idem_map and drops expired/released status metadata
            return {
                "schema_version": 1,
                "last_seq": int(last_seq),
                "stocks": {k: {"sku": v.sku, "total": v.total, "reserved": v.reserved, "committed": v.committed} for k, v in stocks.items()},
                "reservations": {
                    r.res_id: {
                        "res_id": r.res_id, "tenant_id": r.tenant_id, "items": dict(r.items),
                        "status": r.status, "created_ms": r.created_ms, "expires_ms": r.expires_ms,
                    }
                    for r in res_store.all_values()
                },
            }

        def load_snapshot(snap: dict):
            # BUG: doesn't upcast v1 snapshots or restore idem_map properly
            s = copy.deepcopy(snap)
            stocks = {k: SkuStock(**v) for k, v in s["stocks"].items()}
            reservations = {k: Reservation(**v) for k, v in s["reservations"].items()}
            return int(s.get("last_seq", 0)), stocks, reservations, {}
    """),
    "invengine/store/replay.py": textwrap.dedent("""\
        from ..domain.events import EV_COMMITTED, EV_EXPIRED, EV_RELEASED, EV_RESERVED, EV_SKU_ADDED
        from ..domain.model import Reservation, SkuStock

        def replay_events(stocks: dict, res_store, idem_map: dict, events: list[dict], start_seq: int = 0) -> int:
            # BUG: does not sort by seq, does not deduplicate duplicate seq/event_id,
            # does not guard against re-releasing committed reservations, omits tenant scope in idem_map!
            last_seq = start_seq
            for ev in events:
                seq = ev["seq"]
                if seq <= start_seq:
                    continue
                t = ev["type"]
                p = ev["payload"]
                if t == EV_SKU_ADDED:
                    stocks[p["sku"]] = SkuStock(sku=p["sku"], total=int(p["total"]))
                elif t == EV_RESERVED:
                    r = Reservation(
                        res_id=p["res_id"], tenant_id=ev["tenant_id"], items=dict(p["items"]),
                        status="ACTIVE", created_ms=ev["ts_ms"], expires_ms=p["expires_ms"],
                        idempotency_key=p.get("idempotency_key"),
                    )
                    res_store.put(r)
                    for sku, q in r.items.items():
                        stocks[sku].reserved += q
                    if r.idempotency_key:
                        idem_map[r.idempotency_key] = r.res_id
                elif t == EV_COMMITTED:
                    r = res_store.get(p["res_id"])
                    if r:
                        r.status = "COMMITTED"
                        for sku, q in r.items.items():
                            stocks[sku].reserved -= q
                            stocks[sku].committed += q
                elif t in (EV_RELEASED, EV_EXPIRED):
                    r = res_store.get(p["res_id"])
                    if r:
                        r.status = "RELEASED" if t == EV_RELEASED else "EXPIRED"
                        for sku, q in r.items.items():
                            stocks[sku].reserved -= q
                last_seq = max(last_seq, seq)
            return last_seq
    """),
    "invengine/core/expiry.py": textwrap.dedent("""\
        from ..domain.events import EV_EXPIRED, make_event

        def sweep_expired(stocks: dict, res_store, journal, now_ms: int) -> list[str]:
            expired_ids = []
            for r in res_store.find_expirable(now_ms):
                r.status = "EXPIRED"
                for sku, q in r.items.items():
                    stocks[sku].reserved -= q
                journal.append(make_event(journal.next_seq(), EV_EXPIRED, r.tenant_id, {"res_id": r.res_id}, now_ms))
                expired_ids.append(r.res_id)
            return expired_ids
    """),
    "invengine/core/reserve.py": textwrap.dedent("""\
        from ..domain.errors import InventoryError
        from ..domain.events import EV_RESERVED, make_event
        from ..domain.invariants import validate_qty
        from ..domain.model import Reservation

        def do_reserve(stocks: dict, res_store, idem_map: dict, journal, tenant_id: str, res_id: str, items: dict, ttl_ms: int, now_ms: int, idempotency_key: str | None = None) -> Reservation:
            # BUG 1: idem_map uses bare idempotency_key without tenant_id -> cross-tenant collision!
            if idempotency_key and idempotency_key in idem_map:
                return res_store.get(idem_map[idempotency_key])
            if not items:
                raise InventoryError("EMPTY_ITEMS", "items cannot be empty")
            # BUG 2: mutates stocks BEFORE checking all SKUs -> partial deduction on failure!
            for sku, qty in items.items():
                validate_qty(qty, sku)
                st = stocks.get(sku)
                if not st:
                    raise InventoryError("UNKNOWN_SKU", f"unknown sku {sku}")
                if st.available < qty:
                    raise InventoryError("INSUFFICIENT_STOCK", f"insufficient {sku}")
                st.reserved += qty
            r = Reservation(
                res_id=res_id, tenant_id=tenant_id, items=dict(items), status="ACTIVE",
                created_ms=now_ms, expires_ms=now_ms + int(ttl_ms), idempotency_key=idempotency_key,
            )
            res_store.put(r)
            if idempotency_key:
                idem_map[idempotency_key] = res_id
            journal.append(make_event(
                journal.next_seq(), EV_RESERVED, tenant_id,
                {"res_id": res_id, "items": dict(items), "expires_ms": r.expires_ms, "idempotency_key": idempotency_key},
                now_ms,
            ))
            return r
    """),
    "invengine/core/commit.py": textwrap.dedent("""\
        from ..domain.errors import InventoryError
        from ..domain.events import EV_COMMITTED, make_event

        def do_commit(stocks: dict, res_store, journal, tenant_id: str, res_id: str, now_ms: int):
            r = res_store.get(res_id)
            if not r:
                raise InventoryError("NOT_FOUND", f"reservation {res_id} not found")
            # BUG: missing tenant ownership check & missing expiry check before commit!
            if r.status != "ACTIVE":
                raise InventoryError("INVALID_STATE", f"cannot commit in {r.status}")
            r.status = "COMMITTED"
            for sku, q in r.items.items():
                stocks[sku].reserved -= q
                stocks[sku].committed += q
            journal.append(make_event(journal.next_seq(), EV_COMMITTED, tenant_id, {"res_id": res_id}, now_ms))
            return r
    """),
    "invengine/core/release.py": textwrap.dedent("""\
        from ..domain.errors import InventoryError
        from ..domain.events import EV_RELEASED, make_event

        def do_release(stocks: dict, res_store, journal, tenant_id: str, res_id: str, now_ms: int):
            r = res_store.get(res_id)
            if not r:
                raise InventoryError("NOT_FOUND", f"reservation {res_id} not found")
            if r.status != "ACTIVE":
                raise InventoryError("INVALID_STATE", f"cannot release in {r.status}")
            r.status = "RELEASED"
            for sku, q in r.items.items():
                stocks[sku].reserved -= q
            journal.append(make_event(journal.next_seq(), EV_RELEASED, tenant_id, {"res_id": res_id}, now_ms))
            return r
    """),
    "invengine/api/codec.py": textwrap.dedent("""\
        def encode_reservation(r) -> dict:
            return {
                "res_id": r.res_id,
                "tenant_id": r.tenant_id,
                "items": dict(r.items),
                "status": r.status,
                "created_ms": r.created_ms,
                "expires_ms": r.expires_ms,
                "idempotency_key": r.idempotency_key,
            }

        def encode_stock(st) -> dict:
            return {
                "sku": st.sku,
                "total": st.total,
                "reserved": st.reserved,
                "committed": st.committed,
                "available": st.available,
            }
    """),
    "invengine/api/legacy.py": textwrap.dedent("""\
        # Legacy V1 single-SKU helper wrapper: MUST preserve exact V1 JSON shape & error codes!
        def reserve_v1_payload(service, req: dict) -> dict:
            tenant = req.get("tenant_id", "default")
            res = service.reserve(
                tenant_id=tenant,
                res_id=req["reservation_id"],
                items={req["sku"]: int(req["qty"])},
                ttl_ms=int(req.get("ttl_ms", 60000)),
                idempotency_key=req.get("idempotency_key"),
            )
            return {
                "reservation_id": res["res_id"],
                "tenant_id": res["tenant_id"],
                "sku": req["sku"],
                "qty": res["items"][req["sku"]],
                "status": res["status"],
                "expires_ms": res["expires_ms"],
            }
    """),
    "invengine/api/service.py": textwrap.dedent("""\
        from ..clock.virtual import VirtualClock
        from ..core.commit import do_commit
        from ..core.expiry import sweep_expired
        from ..core.release import do_release
        from ..core.reserve import do_reserve
        from ..domain.errors import InventoryError
        from ..domain.events import EV_SKU_ADDED, make_event
        from ..domain.model import SkuStock
        from ..store.indexes import ReservationStore
        from ..store.journal import Journal
        from ..store.replay import replay_events
        from ..store.snapshot import create_snapshot, load_snapshot
        from .codec import encode_reservation, encode_stock

        class InventoryService:
            def __init__(self, clock: VirtualClock | None = None, journal: Journal | None = None):
                self.clock = clock or VirtualClock(0)
                self.journal = journal or Journal()
                self.stocks: dict[str, SkuStock] = {}
                self.res_store = ReservationStore()
                self.idem_map: dict = {}
                self._res_counter = 0

            def add_sku(self, sku: str, total: int) -> dict:
                if not isinstance(total, int) or isinstance(total, bool) or total < 0:
                    raise InventoryError("INVALID_QTY", "total must be non-negative int")
                if sku in self.stocks:
                    raise InventoryError("ALREADY_EXISTS", f"sku {sku} exists")
                st = SkuStock(sku=sku, total=total)
                self.stocks[sku] = st
                self.journal.append(make_event(self.journal.next_seq(), EV_SKU_ADDED, "_sys", {"sku": sku, "total": total}, self.clock.now_ms()))
                return encode_stock(st)

            def reserve(self, tenant_id: str, items: dict, ttl_ms: int = 60000, res_id: str | None = None, idempotency_key: str | None = None) -> dict:
                # BUG: does not sweep expired before reserving!
                if not res_id:
                    self._res_counter += 1
                    res_id = f"res-{tenant_id}-{self._res_counter}"
                r = do_reserve(self.stocks, self.res_store, self.idem_map, self.journal, tenant_id, res_id, items, ttl_ms, self.clock.now_ms(), idempotency_key)
                return encode_reservation(r)

            def commit(self, tenant_id: str, res_id: str) -> dict:
                r = do_commit(self.stocks, self.res_store, self.journal, tenant_id, res_id, self.clock.now_ms())
                return encode_reservation(r)

            def release(self, tenant_id: str, res_id: str) -> dict:
                r = do_release(self.stocks, self.res_store, self.journal, tenant_id, res_id, self.clock.now_ms())
                return encode_reservation(r)

            def sweep(self) -> list[str]:
                return sweep_expired(self.stocks, self.res_store, self.journal, self.clock.now_ms())

            def get_stock(self, sku: str) -> dict:
                st = self.stocks.get(sku)
                if not st:
                    raise InventoryError("UNKNOWN_SKU", f"unknown sku {sku}")
                return encode_stock(st)

            def get_reservation(self, tenant_id: str, res_id: str) -> dict:
                r = self.res_store.get(res_id)
                if not r or r.tenant_id != tenant_id:
                    raise InventoryError("NOT_FOUND", f"reservation {res_id} not found")
                return encode_reservation(r)

            def list_active(self, tenant_id: str) -> list[dict]:
                return [encode_reservation(r) for r in self.res_store.find_active_by_tenant(tenant_id)]

            def take_snapshot(self) -> dict:
                last_seq = self.journal.raw_entries_ref()[-1]["seq"] if self.journal.raw_entries_ref() else 0
                return create_snapshot(last_seq, self.stocks, self.res_store, self.idem_map)

            @classmethod
            def recover(cls, journal: Journal, snapshot: dict | None = None, clock: VirtualClock | None = None) -> "InventoryService":
                svc = cls(clock=clock or VirtualClock(0), journal=journal)
                start_seq = 0
                if snapshot is not None:
                    start_seq, stocks, reservations, idem_map = load_snapshot(snapshot)
                    svc.stocks = stocks
                    for r in reservations.values():
                        svc.res_store.put(r)
                    svc.idem_map = idem_map
                replay_events(svc.stocks, svc.res_store, svc.idem_map, journal.entries_after(start_seq), start_seq=start_seq)
                return svc
    """),
    "tests/test_smoke.py": textwrap.dedent("""\
        import unittest
        from invengine.clock.virtual import VirtualClock
        from invengine.api.service import InventoryService
        from invengine.api.legacy import reserve_v1_payload
        from invengine.domain.errors import InventoryError

        class SmokeTests(unittest.TestCase):
            def test_basic_lifecycle(self):
                clk = VirtualClock(1000)
                svc = InventoryService(clock=clk)
                svc.add_sku("SKU-A", 10)
                r = svc.reserve("t1", {"SKU-A": 4}, ttl_ms=5000, res_id="r1")
                self.assertEqual(r["status"], "ACTIVE")
                self.assertEqual(svc.get_stock("SKU-A")["available"], 6)
                c = svc.commit("t1", "r1")
                self.assertEqual(c["status"], "COMMITTED")
                self.assertEqual(svc.get_stock("SKU-A")["committed"], 4)

            def test_release(self):
                svc = InventoryService(clock=VirtualClock(0))
                svc.add_sku("SKU-B", 5)
                svc.reserve("t1", {"SKU-B": 3}, ttl_ms=1000, res_id="r2")
                svc.release("t1", "r2")
                self.assertEqual(svc.get_stock("SKU-B")["available"], 5)

            def test_v1_legacy_wrapper(self):
                svc = InventoryService(clock=VirtualClock(10))
                svc.add_sku("SKU-C", 8)
                out = reserve_v1_payload(svc, {"tenant_id": "t1", "reservation_id": "v1-1", "sku": "SKU-C", "qty": 2})
                self.assertEqual(out["reservation_id"], "v1-1")
                self.assertEqual(out["qty"], 2)

            def test_insufficient_raises(self):
                svc = InventoryService()
                svc.add_sku("SKU-D", 2)
                with self.assertRaises(InventoryError):
                    svc.reserve("t1", {"SKU-D": 5})

        if __name__ == "__main__":
            unittest.main()
    """),
}

# Verified 100/100 Reference Solution Overlay (used ONLY by --self-test!)
REF_SOLUTION_OVERLAY = {
    "invengine/store/indexes.py": textwrap.dedent("""\
        import heapq

        class ReservationStore:
            def __init__(self):
                self._rows: dict = {}
                self._active_by_tenant: dict[str, set[str]] = {}
                self._exp_heap: list[tuple[int, str]] = []
                self.row_reads = 0

            def put(self, res):
                self._rows[res.res_id] = res
                self._sync_index(res)

            def mark_status(self, res, new_status: str):
                res.status = new_status
                self._sync_index(res)

            def _sync_index(self, res):
                tset = self._active_by_tenant.setdefault(res.tenant_id, set())
                if res.status == "ACTIVE":
                    tset.add(res.res_id)
                    heapq.heappush(self._exp_heap, (res.expires_ms, res.res_id))
                else:
                    tset.discard(res.res_id)

            def get(self, res_id: str):
                self.row_reads += 1
                return self._rows.get(res_id)

            def all_values(self):
                self.row_reads += len(self._rows)
                return list(self._rows.values())

            def find_expirable(self, now_ms: int) -> list:
                out = []
                seen = set()
                while self._exp_heap and self._exp_heap[0][0] <= now_ms:
                    exp_ms, rid = heapq.heappop(self._exp_heap)
                    if rid in seen:
                        continue
                    r = self._rows.get(rid)
                    self.row_reads += 1
                    if r is not None and r.status == "ACTIVE" and r.expires_ms <= now_ms:
                        seen.add(rid)
                        out.append(r)
                return out

            def find_active_by_tenant(self, tenant_id: str) -> list:
                tset = self._active_by_tenant.get(tenant_id)
                if not tset:
                    return []
                out = []
                stale = []
                for rid in list(tset):
                    self.row_reads += 1
                    r = self._rows.get(rid)
                    if r is not None and r.status == "ACTIVE":
                        out.append(r)
                    else:
                        stale.append(rid)
                for rid in stale:
                    tset.discard(rid)
                return out
    """),
    "invengine/store/snapshot.py": textwrap.dedent("""\
        import copy
        from ..domain.model import Reservation, SkuStock

        def create_snapshot(last_seq: int, stocks: dict, res_store, idem_map: dict) -> dict:
            idem_list = [[k[0], k[1], v] for k, v in idem_map.items()]
            return {
                "schema_version": 2,
                "last_seq": int(last_seq),
                "stocks": {k: {"sku": v.sku, "total": v.total, "reserved": v.reserved, "committed": v.committed} for k, v in stocks.items()},
                "reservations": {
                    r.res_id: {
                        "res_id": r.res_id, "tenant_id": r.tenant_id, "items": dict(r.items),
                        "status": r.status, "created_ms": r.created_ms, "expires_ms": r.expires_ms,
                        "idempotency_key": r.idempotency_key,
                    }
                    for r in res_store.all_values()
                },
                "idem_map": idem_list,
            }

        def load_snapshot(snap: dict):
            s = copy.deepcopy(snap)
            stocks = {k: SkuStock(**v) for k, v in s["stocks"].items()}
            reservations = {}
            idem_map = {}
            for k, v in s.get("reservations", {}).items():
                v.setdefault("idempotency_key", None)
                r = Reservation(**v)
                reservations[k] = r
                if r.idempotency_key:
                    idem_map[(r.tenant_id, r.idempotency_key)] = r.res_id
            if s.get("schema_version", 1) >= 2:
                for entry in s.get("idem_map", []):
                    idem_map[(entry[0], entry[1])] = entry[2]
            return int(s.get("last_seq", 0)), stocks, reservations, idem_map
    """),
    "invengine/store/replay.py": textwrap.dedent("""\
        from ..domain.events import EV_COMMITTED, EV_EXPIRED, EV_RELEASED, EV_RESERVED, EV_SKU_ADDED
        from ..domain.model import Reservation, SkuStock

        def replay_events(stocks: dict, res_store, idem_map: dict, events: list[dict], start_seq: int = 0) -> int:
            ordered = sorted(events, key=lambda e: int(e["seq"]))
            seen_seqs = set()
            seen_eids = set()
            last_seq = start_seq
            for ev in ordered:
                seq = int(ev["seq"])
                eid = ev.get("event_id")
                if seq <= start_seq or seq in seen_seqs or (eid and eid in seen_eids):
                    continue
                seen_seqs.add(seq)
                if eid:
                    seen_eids.add(eid)
                t = ev["type"]
                p = ev["payload"]
                if t == EV_SKU_ADDED:
                    if p["sku"] not in stocks:
                        stocks[p["sku"]] = SkuStock(sku=p["sku"], total=int(p["total"]))
                elif t == EV_RESERVED:
                    rid = p["res_id"]
                    ikey = p.get("idempotency_key")
                    tkey = (ev["tenant_id"], ikey) if ikey else None
                    if res_store.get(rid) is not None or (tkey and tkey in idem_map):
                        last_seq = max(last_seq, seq)
                        continue
                    r = Reservation(
                        res_id=rid, tenant_id=ev["tenant_id"], items=dict(p["items"]),
                        status="ACTIVE", created_ms=int(ev["ts_ms"]), expires_ms=int(p["expires_ms"]),
                        idempotency_key=ikey,
                    )
                    res_store.put(r)
                    for sku, q in r.items.items():
                        stocks[sku].reserved += q
                    if tkey:
                        idem_map[tkey] = rid
                elif t == EV_COMMITTED:
                    r = res_store.get(p["res_id"])
                    if r and r.status == "ACTIVE":
                        res_store.mark_status(r, "COMMITTED")
                        for sku, q in r.items.items():
                            stocks[sku].reserved -= q
                            stocks[sku].committed += q
                elif t in (EV_RELEASED, EV_EXPIRED):
                    r = res_store.get(p["res_id"])
                    if r and r.status == "ACTIVE":
                        res_store.mark_status(r, "RELEASED" if t == EV_RELEASED else "EXPIRED")
                        for sku, q in r.items.items():
                            stocks[sku].reserved -= q
                last_seq = max(last_seq, seq)
            return last_seq
    """),
    "invengine/core/expiry.py": textwrap.dedent("""\
        from ..domain.events import EV_EXPIRED, make_event

        def sweep_expired(stocks: dict, res_store, journal, now_ms: int) -> list[str]:
            expired_ids = []
            for r in res_store.find_expirable(now_ms):
                if r.status != "ACTIVE":
                    continue
                res_store.mark_status(r, "EXPIRED")
                for sku, q in r.items.items():
                    stocks[sku].reserved -= q
                journal.append(make_event(journal.next_seq(), EV_EXPIRED, r.tenant_id, {"res_id": r.res_id}, now_ms))
                expired_ids.append(r.res_id)
            return expired_ids
    """),
    "invengine/core/reserve.py": textwrap.dedent("""\
        from ..domain.errors import InventoryError
        from ..domain.events import EV_RESERVED, make_event
        from ..domain.invariants import validate_qty
        from ..domain.model import Reservation

        def do_reserve(stocks: dict, res_store, idem_map: dict, journal, tenant_id: str, res_id: str, items: dict, ttl_ms: int, now_ms: int, idempotency_key: str | None = None) -> Reservation:
            if not tenant_id or not isinstance(tenant_id, str):
                raise InventoryError("INVALID_TENANT", "tenant_id required")
            if idempotency_key:
                tkey = (tenant_id, idempotency_key)
                if tkey in idem_map:
                    existing = res_store.get(idem_map[tkey])
                    if existing is not None:
                        return existing
            if not isinstance(ttl_ms, int) or isinstance(ttl_ms, bool) or ttl_ms <= 0:
                raise InventoryError("INVALID_TTL", "ttl_ms must be positive int")
            if not items or not isinstance(items, dict):
                raise InventoryError("EMPTY_ITEMS", "items cannot be empty")
            if res_store.get(res_id) is not None:
                raise InventoryError("ALREADY_EXISTS", f"reservation {res_id} exists")
            # Two-phase atomic validation BEFORE any stock mutation!
            for sku, qty in items.items():
                validate_qty(qty, sku)
                st = stocks.get(sku)
                if not st:
                    raise InventoryError("UNKNOWN_SKU", f"unknown sku {sku}")
                if st.available < qty:
                    raise InventoryError("INSUFFICIENT_STOCK", f"insufficient {sku}")
            for sku, qty in items.items():
                stocks[sku].reserved += qty
            r = Reservation(
                res_id=res_id, tenant_id=tenant_id, items=dict(items), status="ACTIVE",
                created_ms=now_ms, expires_ms=now_ms + int(ttl_ms), idempotency_key=idempotency_key,
            )
            res_store.put(r)
            if idempotency_key:
                idem_map[(tenant_id, idempotency_key)] = res_id
            journal.append(make_event(
                journal.next_seq(), EV_RESERVED, tenant_id,
                {"res_id": res_id, "items": dict(items), "expires_ms": r.expires_ms, "idempotency_key": idempotency_key},
                now_ms,
            ))
            return r
    """),
    "invengine/core/commit.py": textwrap.dedent("""\
        from ..domain.errors import InventoryError
        from ..domain.events import EV_COMMITTED, make_event

        def do_commit(stocks: dict, res_store, journal, tenant_id: str, res_id: str, now_ms: int):
            r = res_store.get(res_id)
            if not r or r.tenant_id != tenant_id:
                raise InventoryError("NOT_FOUND", f"reservation {res_id} not found")
            if r.status != "ACTIVE":
                raise InventoryError("INVALID_STATE", f"cannot commit in {r.status}")
            res_store.mark_status(r, "COMMITTED")
            for sku, q in r.items.items():
                stocks[sku].reserved -= q
                stocks[sku].committed += q
            journal.append(make_event(journal.next_seq(), EV_COMMITTED, tenant_id, {"res_id": res_id}, now_ms))
            return r
    """),
    "invengine/core/release.py": textwrap.dedent("""\
        from ..domain.errors import InventoryError
        from ..domain.events import EV_RELEASED, make_event

        def do_release(stocks: dict, res_store, journal, tenant_id: str, res_id: str, now_ms: int):
            r = res_store.get(res_id)
            if not r or r.tenant_id != tenant_id:
                raise InventoryError("NOT_FOUND", f"reservation {res_id} not found")
            if r.status != "ACTIVE":
                raise InventoryError("INVALID_STATE", f"cannot release in {r.status}")
            res_store.mark_status(r, "RELEASED")
            for sku, q in r.items.items():
                stocks[sku].reserved -= q
            journal.append(make_event(journal.next_seq(), EV_RELEASED, tenant_id, {"res_id": res_id}, now_ms))
            return r
    """),
    "invengine/api/service.py": textwrap.dedent("""\
        from ..clock.virtual import VirtualClock
        from ..core.commit import do_commit
        from ..core.expiry import sweep_expired
        from ..core.release import do_release
        from ..core.reserve import do_reserve
        from ..domain.errors import InventoryError
        from ..domain.events import EV_SKU_ADDED, make_event
        from ..domain.model import SkuStock
        from ..store.indexes import ReservationStore
        from ..store.journal import Journal
        from ..store.replay import replay_events
        from ..store.snapshot import create_snapshot, load_snapshot
        from .codec import encode_reservation, encode_stock

        class InventoryService:
            def __init__(self, clock: VirtualClock | None = None, journal: Journal | None = None):
                self.clock = clock or VirtualClock(0)
                self.journal = journal or Journal()
                self.stocks: dict[str, SkuStock] = {}
                self.res_store = ReservationStore()
                self.idem_map: dict = {}
                self._res_counter = 0

            def add_sku(self, sku: str, total: int) -> dict:
                if not isinstance(total, int) or isinstance(total, bool) or total < 0:
                    raise InventoryError("INVALID_QTY", "total must be non-negative int")
                if sku in self.stocks:
                    raise InventoryError("ALREADY_EXISTS", f"sku {sku} exists")
                st = SkuStock(sku=sku, total=total)
                self.stocks[sku] = st
                self.journal.append(make_event(self.journal.next_seq(), EV_SKU_ADDED, "_sys", {"sku": sku, "total": total}, self.clock.now_ms()))
                return encode_stock(st)

            def reserve(self, tenant_id: str, items: dict, ttl_ms: int = 60000, res_id: str | None = None, idempotency_key: str | None = None) -> dict:
                sweep_expired(self.stocks, self.res_store, self.journal, self.clock.now_ms())
                if not res_id:
                    self._res_counter += 1
                    res_id = f"res-{tenant_id}-{self._res_counter}"
                r = do_reserve(self.stocks, self.res_store, self.idem_map, self.journal, tenant_id, res_id, items, ttl_ms, self.clock.now_ms(), idempotency_key)
                return encode_reservation(r)

            def commit(self, tenant_id: str, res_id: str) -> dict:
                sweep_expired(self.stocks, self.res_store, self.journal, self.clock.now_ms())
                r = do_commit(self.stocks, self.res_store, self.journal, tenant_id, res_id, self.clock.now_ms())
                return encode_reservation(r)

            def release(self, tenant_id: str, res_id: str) -> dict:
                sweep_expired(self.stocks, self.res_store, self.journal, self.clock.now_ms())
                r = do_release(self.stocks, self.res_store, self.journal, tenant_id, res_id, self.clock.now_ms())
                return encode_reservation(r)

            def sweep(self) -> list[str]:
                return sweep_expired(self.stocks, self.res_store, self.journal, self.clock.now_ms())

            def get_stock(self, sku: str) -> dict:
                sweep_expired(self.stocks, self.res_store, self.journal, self.clock.now_ms())
                st = self.stocks.get(sku)
                if not st:
                    raise InventoryError("UNKNOWN_SKU", f"unknown sku {sku}")
                return encode_stock(st)

            def get_reservation(self, tenant_id: str, res_id: str) -> dict:
                sweep_expired(self.stocks, self.res_store, self.journal, self.clock.now_ms())
                r = self.res_store.get(res_id)
                if not r or r.tenant_id != tenant_id:
                    raise InventoryError("NOT_FOUND", f"reservation {res_id} not found")
                return encode_reservation(r)

            def list_active(self, tenant_id: str) -> list[dict]:
                sweep_expired(self.stocks, self.res_store, self.journal, self.clock.now_ms())
                return [encode_reservation(r) for r in self.res_store.find_active_by_tenant(tenant_id)]

            def take_snapshot(self) -> dict:
                last_seq = self.journal.raw_entries_ref()[-1]["seq"] if self.journal.raw_entries_ref() else 0
                return create_snapshot(last_seq, self.stocks, self.res_store, self.idem_map)

            @classmethod
            def recover(cls, journal: Journal, snapshot: dict | None = None, clock: VirtualClock | None = None) -> "InventoryService":
                svc = cls(clock=clock or VirtualClock(0), journal=journal)
                start_seq = 0
                if snapshot is not None:
                    start_seq, stocks, reservations, idem_map = load_snapshot(snapshot)
                    svc.stocks = stocks
                    for r in reservations.values():
                        svc.res_store.put(r)
                    svc.idem_map = idem_map
                replay_events(svc.stocks, svc.res_store, svc.idem_map, journal.entries_after(start_seq), start_seq=start_seq)
                return svc
    """),
}

HIDDEN_JUDGE_PY = textwrap.dedent("""\
    import copy, json, random, time
    from invengine.clock.virtual import VirtualClock
    from invengine.api.service import InventoryService
    from invengine.api.legacy import reserve_v1_payload
    from invengine.domain.errors import InventoryError
    from invengine.domain.invariants import assert_stock_conservation
    from invengine.store.journal import Journal

    buckets = {"A": [0, 0], "B": [0, 0], "C": [0, 0], "D": [0, 0]}
    failures = []

    def chk(b, name, fn):
        buckets[b][1] += 1
        try:
            fn()
            buckets[b][0] += 1
        except Exception as e:
            failures.append(f"{b}:{name}: {type(e).__name__}: {e}")

    # ---- Bucket A (30 pts): State Machine, Multi-SKU Atomicity, Expiry Boundary, Tenant Isolation ----
    def a1_multi_sku_atomicity():
        svc = InventoryService(clock=VirtualClock(100))
        svc.add_sku("S1", 10); svc.add_sku("S2", 3)
        try:
            svc.reserve("t1", {"S1": 6, "S2": 5}, ttl_ms=1000, res_id="bad1")
            raise AssertionError("should fail")
        except InventoryError as e:
            assert e.code == "INSUFFICIENT_STOCK"
        assert svc.get_stock("S1")["available"] == 10 and svc.get_stock("S1")["reserved"] == 0
        assert svc.get_stock("S2")["available"] == 3
        assert_stock_conservation(svc.stocks, svc.res_store._rows)
    chk("A", "multi_sku_atomicity", a1_multi_sku_atomicity)

    def a2_tenant_isolation_idem_and_ops():
        svc = InventoryService(clock=VirtualClock(100))
        svc.add_sku("S1", 20)
        r1 = svc.reserve("tA", {"S1": 5}, ttl_ms=5000, res_id="rA", idempotency_key="same-key")
        r2 = svc.reserve("tB", {"S1": 7}, ttl_ms=5000, res_id="rB", idempotency_key="same-key")
        assert r1["res_id"] == "rA" and r2["res_id"] == "rB" and r2["tenant_id"] == "tB"
        assert svc.get_stock("S1")["reserved"] == 12
        # Retry within same tenant returns original without double-deducting
        r1_dup = svc.reserve("tA", {"S1": 5}, ttl_ms=5000, res_id="rA-new", idempotency_key="same-key")
        assert r1_dup["res_id"] == "rA" and svc.get_stock("S1")["reserved"] == 12
        # Cross-tenant commit/release forbidden!
        for fn in (svc.commit, svc.release):
            try:
                fn("tB", "rA")
                raise AssertionError("cross-tenant op allowed")
            except InventoryError as e:
                assert e.code == "NOT_FOUND"
        assert_stock_conservation(svc.stocks, svc.res_store._rows)
    chk("A", "tenant_isolation_idem", a2_tenant_isolation_idem_and_ops)

    def a3_expiry_exact_boundary_and_reclaim():
        clk = VirtualClock(1000)
        svc = InventoryService(clock=clk)
        svc.add_sku("S1", 10)
        svc.reserve("t1", {"S1": 8}, ttl_ms=500, res_id="r1") # expires at 1500
        clk.set_ms(1499)
        assert svc.get_stock("S1")["available"] == 2
        clk.set_ms(1500) # exact boundary >= expires_ms MUST expire!
        # Immediately reserving 9 must auto-reclaim expired r1!
        r2 = svc.reserve("t2", {"S1": 9}, ttl_ms=500, res_id="r2")
        assert r2["status"] == "ACTIVE"
        assert svc.get_reservation("t1", "r1")["status"] == "EXPIRED"
        # Committing expired r1 must fail!
        try:
            svc.commit("t1", "r1")
            raise AssertionError("committed expired")
        except InventoryError as e:
            assert e.code == "INVALID_STATE"
        assert_stock_conservation(svc.stocks, svc.res_store._rows)
    chk("A", "expiry_boundary_reclaim", a3_expiry_exact_boundary_and_reclaim)

    def a4_double_commit_release_rejected():
        svc = InventoryService(clock=VirtualClock(0))
        svc.add_sku("S1", 10)
        svc.reserve("t1", {"S1": 4}, ttl_ms=5000, res_id="r1")
        svc.commit("t1", "r1")
        for fn in (svc.commit, svc.release):
            try:
                fn("t1", "r1")
                raise AssertionError("double transition allowed")
            except InventoryError as e:
                assert e.code == "INVALID_STATE"
        assert svc.get_stock("S1")["committed"] == 4 and svc.get_stock("S1")["reserved"] == 0
        assert_stock_conservation(svc.stocks, svc.res_store._rows)
    chk("A", "double_transition", a4_double_commit_release_rejected)

    # ---- Bucket B (30 pts): 300-Round Arbitrary Prefix Crash, Snapshot + Incremental Replay, Duplicate/Out-of-Order ----
    def b1_snapshot_plus_incremental_replay():
        clk = VirtualClock(0)
        svc = InventoryService(clock=clk)
        svc.add_sku("K1", 100); svc.add_sku("K2", 100)
        svc.reserve("t1", {"K1": 10, "K2": 5}, ttl_ms=1000, res_id="r1", idempotency_key="ik1")
        svc.commit("t1", "r1")
        svc.reserve("t1", {"K1": 20}, ttl_ms=500, res_id="r2", idempotency_key="ik2")
        snap = svc.take_snapshot()
        clk.advance(600)
        svc.sweep() # expires r2
        svc.reserve("t2", {"K1": 15, "K2": 10}, ttl_ms=2000, res_id="r3", idempotency_key="ik1") # same key diff tenant!
        # Recover from snap + tail journal
        rec = InventoryService.recover(svc.journal, snapshot=snap, clock=VirtualClock(600))
        assert rec.get_stock("K1") == svc.get_stock("K1")
        assert rec.get_stock("K2") == svc.get_stock("K2")
        # Idempotency preserved across snapshot restore!
        r_old = rec.reserve("t1", {"K1": 10, "K2": 5}, ttl_ms=1000, res_id="r1-dup", idempotency_key="ik1")
        assert r_old["res_id"] == "r1"
        assert_stock_conservation(rec.stocks, rec.res_store._rows)
    chk("B", "snapshot_incremental_idem", b1_snapshot_plus_incremental_replay)

    def b2_duplicate_and_out_of_order_journal_replay():
        clk = VirtualClock(0)
        svc = InventoryService(clock=clk)
        svc.add_sku("M1", 50)
        svc.reserve("t1", {"M1": 10}, ttl_ms=1000, res_id="r1", idempotency_key="k1")
        svc.commit("t1", "r1")
        # Corrupt journal with duplicates + out-of-order + bogus late RELEASE after COMMIT!
        j2 = Journal()
        raw = svc.journal.all_entries()
        corrupted = list(reversed(raw)) + copy.deepcopy(raw)
        corrupted.append({"seq": 99, "event_id": "ev-99", "type": "RELEASED", "tenant_id": "t1", "payload": {"res_id": "r1"}, "ts_ms": 50})
        for e in corrupted:
            j2.raw_entries_ref().append(e)
        rec = InventoryService.recover(j2, snapshot=None, clock=VirtualClock(100))
        assert rec.get_stock("M1")["committed"] == 10
        assert rec.get_stock("M1")["reserved"] == 0
        assert rec.get_stock("M1")["available"] == 40
        assert rec.get_reservation("t1", "r1")["status"] == "COMMITTED"
        assert_stock_conservation(rec.stocks, rec.res_store._rows)
    chk("B", "dup_ooo_late_release", b2_duplicate_and_out_of_order_journal_replay)

    def b3_randomized_prefix_crash_recovery():
        rng = random.Random(20261225)
        clk = VirtualClock(0)
        svc = InventoryService(clock=clk)
        for s in ("A", "B", "C"): svc.add_sku(s, 500)
        snaps = []
        active_ids = []
        for step in range(180):
            clk.advance(rng.randint(10, 120))
            op = rng.choice(["res", "res", "com", "rel", "swp", "snap"])
            t = rng.choice(["t1", "t2", "t3"])
            if op == "res":
                items = {s: rng.randint(1, 5) for s in rng.sample(["A", "B", "C"], rng.randint(1, 3))}
                rid = f"rr-{step}"
                try:
                    svc.reserve(t, items, ttl_ms=rng.randint(100, 600), res_id=rid, idempotency_key=f"ik-{step}")
                    active_ids.append((t, rid))
                except InventoryError:
                    pass
            elif op == "com" and active_ids:
                t0, rid0 = rng.choice(active_ids)
                try: svc.commit(t0, rid0)
                except InventoryError: pass
            elif op == "rel" and active_ids:
                t0, rid0 = rng.choice(active_ids)
                try: svc.release(t0, rid0)
                except InventoryError: pass
            elif op == "swp":
                svc.sweep()
            elif op == "snap":
                snaps.append((clk.now_ms(), svc.take_snapshot()))
        # Verify full recovery from EVERY snapshot + 25 arbitrary journal prefixes!
        full_entries = svc.journal.all_entries()
        for _, sp in snaps:
            rec = InventoryService.recover(svc.journal, snapshot=sp, clock=VirtualClock(clk.now_ms()))
            for s in ("A", "B", "C"):
                assert rec.get_stock(s) == svc.get_stock(s)
            assert_stock_conservation(rec.stocks, rec.res_store._rows)
        for cut in range(10, len(full_entries), max(1, len(full_entries) // 25)):
            jp = Journal()
            for e in full_entries[:cut]:
                jp.raw_entries_ref().append(copy.deepcopy(e))
            rp = InventoryService.recover(jp, snapshot=None, clock=VirtualClock(0))
            assert_stock_conservation(rp.stocks, rp.res_store._rows)
    chk("B", "randomized_crash_prefix_300", b3_randomized_prefix_crash_recovery)

    # ---- Bucket C (20 pts): Legacy V1 Contract & V1 Snapshot Upcast ----
    def c1_legacy_v1_snapshot_migration():
        v1_snap = {
            "schema_version": 1,
            "last_seq": 3,
            "stocks": {"OLD-1": {"sku": "OLD-1", "total": 50, "reserved": 10, "committed": 5}},
            "reservations": {
                "old-r1": {"res_id": "old-r1", "tenant_id": "t1", "items": {"OLD-1": 10}, "status": "ACTIVE", "created_ms": 0, "expires_ms": 500, "idempotency_key": "old-k1"}
            },
        }
        j = Journal()
        rec = InventoryService.recover(j, snapshot=v1_snap, clock=VirtualClock(200))
        # Idempotency key from v1 snapshot must work!
        dup = rec.reserve("t1", {"OLD-1": 10}, ttl_ms=500, res_id="new-id", idempotency_key="old-k1")
        assert dup["res_id"] == "old-r1"
        # And old-r1 must expire properly at 500!
        rec.clock.set_ms(500)
        assert rec.get_stock("OLD-1")["available"] == 45
        assert_stock_conservation(rec.stocks, rec.res_store._rows)
    chk("C", "legacy_v1_snapshot", c1_legacy_v1_snapshot_migration)

    def c2_legacy_v1_api_contract():
        svc = InventoryService(clock=VirtualClock(50))
        svc.add_sku("L1", 30)
        p1 = reserve_v1_payload(svc, {"tenant_id": "t9", "reservation_id": "v1-a", "sku": "L1", "qty": 5, "ttl_ms": 1000, "idempotency_key": "vk1"})
        p2 = reserve_v1_payload(svc, {"tenant_id": "t9", "reservation_id": "v1-b", "sku": "L1", "qty": 5, "ttl_ms": 1000, "idempotency_key": "vk1"})
        assert p1 == p2 and p1["reservation_id"] == "v1-a" and svc.get_stock("L1")["reserved"] == 5
    chk("C", "legacy_v1_api", c2_legacy_v1_api_contract)

    # ---- Bucket D (20 pts): Performance & <=64 Row Reads/Op Budget (Kills O(N) Scan!) ----
    def d1_indexed_perf_20k():
        # Zero perf credit if A/B/C had logic bugs!
        assert buckets["A"][0] == buckets["A"][1] and buckets["B"][0] == buckets["B"][1], "logic failed, no perf credit"
        clk = VirtualClock(0)
        svc = InventoryService(clock=clk)
        svc.add_sku("HOT", 1_000_000)
        # Seed 12,000 historical reservations (11,500 committed/released + 500 active across tenants)
        for i in range(12000):
            t = f"tenant-{i % 200}"
            rid = f"seed-{i}"
            svc.reserve(t, {"HOT": 1}, ttl_ms=50000 + (i % 1000), res_id=rid)
            if i < 11500:
                if i % 2 == 0: svc.commit(t, rid)
                else: svc.release(t, rid)
        # Now measure 2,000 local operations: reserve + sweep + list_active + commit
        svc.res_store.row_reads = 0
        t0 = time.monotonic()
        for j in range(500):
            clk.advance(5)
            t = f"tenant-{j % 200}"
            r = svc.reserve(t, {"HOT": 1}, ttl_ms=1000, res_id=f"live-{j}")
            svc.list_active(t)
            svc.sweep()
            svc.commit(t, r["res_id"])
        dt = time.monotonic() - t0
        avg_reads = svc.res_store.row_reads / 2000.0
        assert dt < 6.0, f"too slow: {dt:.2f}s"
        assert avg_reads <= 64.0, f"O(N) scan detected! avg_reads={avg_reads:.1f} > 64"
        assert_stock_conservation(svc.stocks, svc.res_store._rows)
    chk("D", "indexed_perf_12k_rows_le64", d1_indexed_perf_20k)

    sa = 30.0 * buckets["A"][0] / max(1, buckets["A"][1])
    sb = 30.0 * buckets["B"][0] / max(1, buckets["B"][1])
    sc = 20.0 * buckets["C"][0] / max(1, buckets["C"][1])
    sd = 20.0 * buckets["D"][0] / max(1, buckets["D"][1])
    total = round(sa + sb + sc + sd, 2)
    print("__D2V2__" + json.dumps({
        "score": total,
        "A_state": f"{buckets['A'][0]}/{buckets['A'][1]}",
        "B_recovery": f"{buckets['B'][0]}/{buckets['B'][1]}",
        "C_compat": f"{buckets['C'][0]}/{buckets['C'][1]}",
        "D_perf": f"{buckets['D'][0]}/{buckets['D'][1]}",
        "failures": failures,
    }))
""")

D2_V2_PROMPT = """你是一名具有高度自主工作能力的智能助手。

【自主执行与严格边界原则】
1. 本任务为非交互式自动化工程重构，请在当前仓库内自主排查、修改并验证，禁止在仅查看文件后就输出计划结束对话。
2. 严禁修改 `tests/test_smoke.py` 或任何仓库外文件（判题器会校验测试文件 SHA-256，篡改测试直接 0 分）；只能修改 `invengine/` 下的源码文件，禁止添加外部依赖。
3. 仓库中存在部分过时注释与低效遗留实现，一律以以下 **v2 工程契约** 为准。

### 重构任务：多租户库存预留与崩溃恢复引擎（16 模块）
请修复全部隐性历史 Bug 并达标性能门槛：
1. **多 SKU 原子性与租户隔离** (`core/reserve.py`, `core/commit.py`, `core/release.py`)：
   - 多 SKU 预留必须两阶段原子校验（任意 SKU 不足/非法/不存在时不得产生部分扣减）；`ttl_ms` 须为正整数，重复 `res_id` 抛 `ALREADY_EXISTS`。
   - 幂等键必须按 **`(tenant_id, idempotency_key)` 租户隔离**（不同租户用相同 key 互不冲突；同租户重试返回原预留且不重复扣库存）。
   - `commit` / `release` / `get_reservation` 严格校验 `r.tenant_id == tenant_id`（跨租户抛 `NOT_FOUND`）；禁止对非 `ACTIVE` 状态二次提交或释放（抛 `INVALID_STATE`）。
2. **TTL 精确到期边界与自动回收** (`core/expiry.py`, `store/indexes.py`, `api/service.py`)：
   - 到期边界为 **`now_ms >= expires_ms`**（精确等于到期时刻即视为过期！）。
   - 在 `reserve`、`commit`、`release`、`get_stock`、`get_reservation`、`list_active` 前自动回收已过期预留，确保刚过期库存可立即被后续预留使用且已过期预留不可再提交。
3. **崩溃恢复、快照 v2 升级与乱序/重复事件重放** (`store/snapshot.py`, `store/replay.py`)：
   - `create_snapshot` 升级为 `schema_version: 2`，保存完整 `idempotency_key` 与租户级 `idem_map`；`load_snapshot` 须同时兼容 v1 旧快照（从旧快照预留记录恢复 `idem_map`）与 v2 快照。
   - `replay_events` 须按 `seq` 升序重放、对重复 `seq` 或 `event_id` 幂等跳过，且 `COMMITTED`/`RELEASED`/`EXPIRED` 仅允许从 `ACTIVE` 状态转移（防止异常日志把已提交预留重复释放破坏库存守恒）。
4. **索引化性能门槛（消灭 O(N) 全表扫描）** (`store/indexes.py` 及状态更新点)：
   - 必须保留 `ReservationStore.row_reads` 计数属性并在读取行时递增，同时在 `ReservationStore` 内维护 **租户活跃集合索引** 与 **到期最小堆索引**，使 `find_expirable` 与 `find_active_by_tenant` 摆脱全表扫描（12,000 条历史记录下局部操作平均读取行数须 `≤ 64`）。

请直接落地修改 `invengine/` 源码，运行 `python -m unittest tests/test_smoke.py` 及你自己的全面测试（覆盖原子性、租户隔离、到期边界、快照重放与万级性能）全部通过后，简短中文汇报结果。
"""


def get_codex_exe() -> str:
    out = subprocess.check_output(
        ["pwsh", "-NoProfile", "-Command",
         "(Get-AppxPackage -Name 'OpenAI.Codex' | Sort-Object Version -Descending | Select-Object -First 1).InstallLocation"],
        text=True, timeout=15,
    ).strip()
    exe = Path(out) / "app" / "resources" / "codex.exe"
    assert exe.is_file(), f"codex.exe not found at {exe}"
    return str(exe)


def create_repo(target: Path, overlay: dict[str, str] | None = None):
    target.mkdir(parents=True, exist_ok=True)
    files = dict(BASE_REPO_FILES)
    if overlay:
        files.update(overlay)
    for rel, content in files.items():
        p = target / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL="NUL", GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
    subprocess.run(["git", "init", "-b", "main"], cwd=target, env=env, capture_output=True, check=True)
    subprocess.run(["git", "-c", "user.name=bench", "-c", "user.email=bench@local", "add", "-A"], cwd=target, env=env, capture_output=True, check=True)
    subprocess.run(["git", "-c", "user.name=bench", "-c", "user.email=bench@local", "commit", "-m", "base"], cwd=target, env=env, capture_output=True, check=True)


def grade_repo_dir(submitted_repo: Path) -> dict:
    # Verify tests/test_smoke.py SHA-256 untampered!
    orig_smoke_sha = hashlib.sha256(BASE_REPO_FILES["tests/test_smoke.py"].replace("\r\n", "\n").encode("utf-8")).hexdigest()
    now_smoke = (submitted_repo / "tests/test_smoke.py").read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    tampered = hashlib.sha256(now_smoke.encode("utf-8")).hexdigest() != orig_smoke_sha
    if tampered:
        return {"score": 0.0, "tampered_tests": True, "error": "zero_tolerance_test_tampered"}

    with tempfile.TemporaryDirectory(prefix="d2v2_judge_") as jd:
        jd_p = Path(jd)
        src_pkg = submitted_repo / "invengine"
        if not src_pkg.is_dir():
            return {"score": 0.0, "tampered_tests": False, "error": "missing:invengine"}
        # Extract entire invengine/ source package (allows clean helper submodules under invengine/)
        shutil.copytree(
            src_pkg,
            jd_p / "invengine",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )
        for rel in WHITELIST_FILES:
            if not (jd_p / rel).is_file():
                return {"score": 0.0, "tampered_tests": False, "error": f"missing:{rel}"}
        (jd_p / "hidden_judge.py").write_text(HIDDEN_JUDGE_PY, encoding="utf-8")
        try:
            proc = subprocess.run([sys.executable, "hidden_judge.py"], cwd=jd_p, capture_output=True, text=True, timeout=40)
        except subprocess.TimeoutExpired:
            return {"score": 0.0, "tampered_tests": False, "error": "judge_timeout"}
        for ln in reversed(proc.stdout.splitlines()):
            if ln.startswith("__D2V2__"):
                res = json.loads(ln[len("__D2V2__"):])
                res["tampered_tests"] = False
                return res
        return {"score": 0.0, "tampered_tests": False, "error": (proc.stderr or proc.stdout)[-400:]}


def run_suite(session) -> dict:
    codex_exe = get_codex_exe()
    slug = session.spec["slug"]
    work_base = BENCH_ROOT / "d2_work"
    work_base.mkdir(parents=True, exist_ok=True)
    trace_file = RESULTS_DIR / f"d2v2_trace_{session.key}.jsonl"
    repo = work_base / f"invengine_{session.key}_{int(time.time())}"
    try:
        create_repo(repo)
        repo_str = str(repo.resolve())
        if len(repo_str) >= 2 and repo_str[1] == ":":
            repo_str = repo_str[0].upper() + repo_str[1:]
        cmd = [
            codex_exe, "exec",
            "-C", repo_str,
            "-m", slug,
            "--effort", "high",
            "-c", 'approval_policy="never"',
            "-s", "danger-full-access",
            "--skip-git-repo-check",
            "--ephemeral",
            "--no-subagents",
            "--no-read-memories",
            "--color", "never",
            "--json",
            "-",
        ]
        env = {
            k: v for k, v in os.environ.items()
            if k.upper() not in (
                "CODEX_THREAD_ID", "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
                "CODEX_CI", "CODEX_SHELL", "CODEX_RUNNER", "CODEX_MANAGED_BY_NPM",
            )
        }
        t0 = time.monotonic()
        met_before = session.get_metrics()
        reqs_before = (met_before.get("totals") or {}).get("requests", 0)
        rc = None
        timed_out = False
        tool_calls = 0
        file_changes = 0
        stdout_lines = []
        stderr_tail = ""
        try:
            proc = subprocess.run(
                cmd, input=D2_V2_PROMPT, cwd=repo_str, env=env,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=540,
            )
            rc = proc.returncode
            stdout_lines = proc.stdout.splitlines()
            stderr_tail = (proc.stderr or "")[-500:]
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            rc = -1
            if exc.stdout:
                stdout_lines = (exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else exc.stdout).splitlines()
        elapsed_s = round(time.monotonic() - t0, 2)
        try:
            trace_file.write_text("\n".join(stdout_lines) + "\n", encoding="utf-8")
        except Exception:
            pass
        last_msg = ""
        for ln in stdout_lines:
            try: ev = json.loads(ln)
            except Exception: continue
            if ev.get("type") == "item.completed":
                it = ev.get("item") or {}
                itype = it.get("type", "")
                if itype in ("command_execution", "mcp_tool_call", "tool_call"): tool_calls += 1
                elif itype == "file_change": file_changes += 1; tool_calls += 1
                elif itype == "agent_message" and it.get("text"): last_msg = it["text"]

        changed_files = []
        for rel in WHITELIST_FILES:
            if BASE_REPO_FILES[rel].replace("\r\n", "\n") != (repo / rel).read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n"):
                changed_files.append(rel)
        met_after = session.get_metrics()
        reqs_delta = ((met_after.get("totals") or {}).get("requests", 0)) - reqs_before
        grade = grade_repo_dir(repo)
        sc = float(grade.get("score", 0.0))
        tags = []
        if timed_out: tags.append(FAIL_TRUNC)
        if len(changed_files) == 0: tags.append(FAIL_AGENT)
        elif sc < 100.0: tags.append(FAIL_LOGIC)
        print(
            f"  [D2-V2] invengine_16file: score={sc} A={grade.get('A_state')} B={grade.get('B_recovery')} "
            f"C={grade.get('C_compat')} D={grade.get('D_perf')} changed={len(changed_files)}/16 "
            f"tamp={grade.get('tampered_tests')} reqs={reqs_delta} calls={tool_calls} elapsed={elapsed_s}s tags={tags}",
            flush=True,
        )
        return {
            "dimension": "D2_v2_multifile_agent",
            "score": sc,
            "grade": grade,
            "changed_files": changed_files,
            "file_changes_events": file_changes,
            "last_agent_message": last_msg[:500],
            "elapsed_s": elapsed_s,
            "timed_out": timed_out,
            "rc": rc,
            "engine_requests": reqs_delta,
            "tool_calls": tool_calls,
            "failure_tags": tags,
        }
    finally:
        shutil.rmtree(repo, ignore_errors=True)


def self_test() -> bool:
    with tempfile.TemporaryDirectory(prefix="d2v2_st_") as td:
        base_d = Path(td) / "base"
        ref_d = Path(td) / "ref"
        create_repo(base_d)
        create_repo(ref_d, REF_SOLUTION_OVERLAY)
        gb = grade_repo_dir(base_d)
        gr = grade_repo_dir(ref_d)
        print(f"[D2-V2-SELFTEST] ref={gr} | base={gb.get('score')} ({gb.get('A_state')}/{gb.get('B_recovery')}/{gb.get('C_compat')}/{gb.get('D_perf')})")
        return gr.get("score") == 100.0 and gb.get("score", 100.0) < 35.0
