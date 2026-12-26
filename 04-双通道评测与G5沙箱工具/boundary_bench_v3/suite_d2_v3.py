"""D2-V3 Apex 24-File 5-Layer Codex CLI Engineering Challenge:
`LedgerFlow` — Distributed Incremental Materialized-View & Crash-Recovery Engine
Packages (24 implementation modules + 6 __init__.py = 30 files):
  protocol/    : types.py, clock.py, envelope.py, errors.py
  replication/ : vector_clock.py, dedup.py, log.py, anti_entropy.py, quorum.py
  storage/     : wal.py, memtable.py, compactor.py, snapshot.py, secondary_index.py
  query/       : ast_nodes.py, planner.py, evaluator.py, materialized_view.py, incremental.py
  runtime/     : router.py, coordinator.py, recovery.py, legacy_v1.py, node.py

9 cross-module hidden bugs with ZERO TODO/FIXME hints + 12 frozen legacy contracts (SHA-256 verified!):
  1. Concurrent LWW tie-break ignores (lamport, node_id, event_id) -> replica divergence
  2. Cross-tenant dedup collision (keys by event_id only instead of (tenant_id, event_id))
  3. Anti-entropy skips tombstones -> deleted records resurrect after partition heal
  4. WAL recovery crashes on truncated/corrupted tail instead of CRC32-verifying & truncating cleanly
  5. Compactor drops tombstones regardless of min_safe_lamport watermark
  6. Snapshot omits vector_clock & dedup_keys + recovery replays WAL from seq 0 -> double-counted views
  7. Incremental materialized view fails on UPDATE (forgets to subtract old bucket) & DELETE tombstones
  8. SecondaryIndex does O(N) full-table scan (fails 15k-row <=20 reads/query SLA!) & stale pointers
  9. put_batch lacks atomic pre-validation & quorum_read fails to read R=N//2+1 replicas + read-repair"""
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

from common_v3 import BENCH_ROOT, FAIL_AGENT, FAIL_LOGIC, FAIL_TRUNC, RESULTS_DIR

REQUIRED_FILES = [
    "ledgerflow/__init__.py",
    "ledgerflow/protocol/__init__.py",
    "ledgerflow/protocol/types.py",
    "ledgerflow/protocol/clock.py",
    "ledgerflow/protocol/envelope.py",
    "ledgerflow/protocol/errors.py",
    "ledgerflow/replication/__init__.py",
    "ledgerflow/replication/vector_clock.py",
    "ledgerflow/replication/dedup.py",
    "ledgerflow/replication/log.py",
    "ledgerflow/replication/anti_entropy.py",
    "ledgerflow/replication/quorum.py",
    "ledgerflow/storage/__init__.py",
    "ledgerflow/storage/wal.py",
    "ledgerflow/storage/memtable.py",
    "ledgerflow/storage/compactor.py",
    "ledgerflow/storage/snapshot.py",
    "ledgerflow/storage/secondary_index.py",
    "ledgerflow/query/__init__.py",
    "ledgerflow/query/ast_nodes.py",
    "ledgerflow/query/planner.py",
    "ledgerflow/query/evaluator.py",
    "ledgerflow/query/materialized_view.py",
    "ledgerflow/query/incremental.py",
    "ledgerflow/runtime/__init__.py",
    "ledgerflow/runtime/router.py",
    "ledgerflow/runtime/coordinator.py",
    "ledgerflow/runtime/recovery.py",
    "ledgerflow/runtime/legacy_v1.py",
    "ledgerflow/runtime/node.py",
]

BASE_REPO_FILES = {
    "README.md": textwrap.dedent("""\
        # LedgerFlow — Distributed Incremental Materialized-View Engine

        24 Python modules across 5 layers (`protocol/`, `replication/`, `storage/`, `query/`, `runtime/`).
        Run legacy contract tests: `python -m unittest tests/test_legacy_contracts.py`
        Do NOT modify `tests/test_legacy_contracts.py`.
    """),
    "ledgerflow/__init__.py": "",
    "ledgerflow/protocol/__init__.py": "",
    "ledgerflow/replication/__init__.py": "",
    "ledgerflow/storage/__init__.py": "",
    "ledgerflow/query/__init__.py": "",
    "ledgerflow/runtime/__init__.py": "",

    # ---- Layer 1: protocol/ ----
    "ledgerflow/protocol/errors.py": textwrap.dedent("""\
        class LedgerFlowError(Exception):
            pass

        class ValidationError(LedgerFlowError):
            pass

        class QuorumError(LedgerFlowError):
            pass

        class StorageCorruptionError(LedgerFlowError):
            pass
    """),
    "ledgerflow/protocol/clock.py": textwrap.dedent("""\
        class LamportClock:
            def __init__(self, initial: int = 0):
                self._t = int(initial)

            def now(self) -> int:
                return self._t

            def tick(self) -> int:
                self._t += 1
                return self._t

            def witness(self, remote_t: int) -> int:
                self._t = max(self._t, int(remote_t)) + 1
                return self._t

            def set_value(self, v: int) -> None:
                self._t = int(v)
    """),
    "ledgerflow/protocol/types.py": textwrap.dedent("""\
        from dataclasses import dataclass, field

        @dataclass
        class Record:
            tenant_id: str
            key: str
            category: str
            amount: int
            lamport: int
            node_id: str
            event_id: str
            vclock: dict = field(default_factory=dict)
            tombstone: bool = False

            def storage_key(self) -> tuple[str, str]:
                return (self.tenant_id, self.key)

            def to_dict(self) -> dict:
                return {
                    "tenant_id": self.tenant_id,
                    "key": self.key,
                    "category": self.category,
                    "amount": int(self.amount),
                    "lamport": int(self.lamport),
                    "node_id": self.node_id,
                    "event_id": self.event_id,
                    "vclock": {str(k): int(v) for k, v in self.vclock.items()},
                    "tombstone": bool(self.tombstone),
                }

            @classmethod
            def from_dict(cls, d: dict) -> "Record":
                return cls(
                    tenant_id=str(d["tenant_id"]),
                    key=str(d["key"]),
                    category=str(d.get("category", "")),
                    amount=int(d.get("amount", 0)),
                    lamport=int(d["lamport"]),
                    node_id=str(d["node_id"]),
                    event_id=str(d["event_id"]),
                    vclock={str(k): int(v) for k, v in (d.get("vclock") or {}).items()},
                    tombstone=bool(d.get("tombstone", False)),
                )
    """),
    "ledgerflow/protocol/envelope.py": textwrap.dedent("""\
        from .types import Record

        def make_wal_entry(seq: int, rec: Record) -> dict:
            return {"seq": int(seq), "record": rec.to_dict()}

        def parse_wal_entry(obj: dict) -> tuple[int, Record]:
            return int(obj["seq"]), Record.from_dict(obj["record"])
    """),

    # ---- Layer 2: replication/ ----
    "ledgerflow/replication/vector_clock.py": textwrap.dedent("""\
        def increment_vc(vc: dict[str, int], node_id: str) -> dict[str, int]:
            out = {str(k): int(v) for k, v in vc.items()}
            out[node_id] = out.get(node_id, 0) + 1
            return out

        def merge_vc(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
            keys = set(a.keys()) | set(b.keys())
            return {k: max(int(a.get(k, 0)), int(b.get(k, 0))) for k in keys}

        def compare_vc(a: dict[str, int], b: dict[str, int]) -> str:
            keys = set(a.keys()) | set(b.keys())
            a_gt = False
            b_gt = False
            for k in keys:
                va = int(a.get(k, 0))
                vb = int(b.get(k, 0))
                if va > vb:
                    a_gt = True
                elif vb > va:
                    b_gt = True
            if a_gt and not b_gt:
                return "AFTER"
            if b_gt and not a_gt:
                return "BEFORE"
            if not a_gt and not b_gt:
                return "EQUAL"
            return "CONCURRENT"

        def pick_winner(existing, incoming):
            if existing is None:
                return incoming
            rel = compare_vc(incoming.vclock, existing.vclock)
            if rel == "AFTER":
                return incoming
            if rel == "BEFORE":
                return existing
            if incoming.lamport > existing.lamport:
                return incoming
            return existing
    """),
    "ledgerflow/replication/dedup.py": textwrap.dedent("""\
        class DedupCache:
            def __init__(self):
                self._seen: set = set()

            def has(self, tenant_id: str, event_id: str) -> bool:
                return event_id in self._seen

            def mark(self, tenant_id: str, event_id: str) -> None:
                self._seen.add(event_id)

            def export_keys(self) -> list:
                return sorted(self._seen)

            def load_keys(self, items: list) -> None:
                self._seen = set(items or [])
    """),
    "ledgerflow/replication/log.py": textwrap.dedent("""\
        from ..protocol.types import Record

        class ReplicationLog:
            def __init__(self):
                self._entries: list[Record] = []

            def append(self, rec: Record) -> None:
                self._entries.append(rec)

            def all_entries(self) -> list[Record]:
                return list(self._entries)

            def entries_since(self, peer_vc: dict[str, int]) -> list[Record]:
                out = []
                for rec in self._entries:
                    seen_n = int(peer_vc.get(rec.node_id, 0))
                    rec_n = int(rec.vclock.get(rec.node_id, 0))
                    if rec_n > seen_n:
                        out.append(rec)
                return out
    """),
    "ledgerflow/replication/anti_entropy.py": textwrap.dedent("""\
        def sync_one_way(src_node, dst_node) -> int:
            if not src_node.online or not dst_node.online:
                return 0
            delta = src_node.repl_log.entries_since(dst_node.vclock)
            applied = 0
            for rec in delta:
                if rec.tombstone:
                    continue
                if dst_node.apply_replicated(rec):
                    applied += 1
            return applied

        def sync_pair(node_a, node_b) -> int:
            return sync_one_way(node_a, node_b) + sync_one_way(node_b, node_a)
    """),
    "ledgerflow/replication/quorum.py": textwrap.dedent("""\
        from ..protocol.errors import QuorumError

        def quorum_size(total_nodes: int) -> int:
            return (int(total_nodes) // 2) + 1

        def quorum_read(nodes: list, tenant_id: str, key: str):
            online = [n for n in nodes if n.online]
            need = quorum_size(len(nodes))
            if len(online) < need:
                raise QuorumError(f"need {need} online nodes, have {len(online)}")
            rec = online[0].get_raw(tenant_id, key)
            if rec is None or rec.tombstone:
                return None
            return rec
    """),

    # ---- Layer 3: storage/ ----
    "ledgerflow/storage/wal.py": textwrap.dedent("""\
        import json
        from pathlib import Path
        from ..protocol.envelope import make_wal_entry, parse_wal_entry
        from ..protocol.types import Record

        class WriteAheadLog:
            def __init__(self, path: str | Path | None = None):
                self.path = Path(path) if path else None
                self._mem_entries: list[tuple[int, Record]] = []
                self.last_seq = 0
                if self.path:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    if not self.path.exists():
                        self.path.write_bytes(b"")

            def append(self, rec: Record) -> int:
                self.last_seq += 1
                seq = self.last_seq
                self._mem_entries.append((seq, rec))
                if self.path:
                    line = json.dumps(make_wal_entry(seq, rec), sort_keys=True) + "\\n"
                    with open(self.path, "ab") as fh:
                        fh.write(line.encode("utf-8"))
                        fh.flush()
                return seq

            def read_all(self) -> list[tuple[int, Record]]:
                if not self.path:
                    return list(self._mem_entries)
                out = []
                raw = self.path.read_text(encoding="utf-8")
                for ln in raw.splitlines():
                    if not ln.strip():
                        continue
                    obj = json.loads(ln)
                    seq, rec = parse_wal_entry(obj)
                    out.append((seq, rec))
                    if seq > self.last_seq:
                        self.last_seq = seq
                return out
    """),
    "ledgerflow/storage/memtable.py": textwrap.dedent("""\
        from ..protocol.types import Record

        class MemTable:
            def __init__(self):
                self._rows: dict[tuple[str, str], Record] = {}

            def get(self, tenant_id: str, key: str) -> Record | None:
                return self._rows.get((tenant_id, key))

            def put(self, rec: Record) -> Record | None:
                sk = rec.storage_key()
                prev = self._rows.get(sk)
                self._rows[sk] = rec
                return prev

            def delete_raw(self, tenant_id: str, key: str) -> None:
                self._rows.pop((tenant_id, key), None)

            def all_records(self) -> list[Record]:
                return list(self._rows.values())

            def live_records(self) -> list[Record]:
                return [r for r in self._rows.values() if not r.tombstone]

            def load_records(self, recs: list[Record]) -> None:
                self._rows = {r.storage_key(): r for r in recs}
    """),
    "ledgerflow/storage/compactor.py": textwrap.dedent("""\
        from ..protocol.types import Record

        def compact_records(records: list[Record], min_safe_lamport: int) -> list[Record]:
            kept = []
            for r in records:
                if r.tombstone:
                    continue
                kept.append(r)
            return kept
    """),
    "ledgerflow/storage/snapshot.py": textwrap.dedent("""\
        import json
        from pathlib import Path
        from ..protocol.types import Record

        def write_snapshot(path: str | Path, last_seq: int, lamport: int, vclock: dict, records: list[Record], dedup_keys: list) -> dict:
            snap = {
                "version": 1,
                "last_seq": int(last_seq),
                "lamport": int(lamport),
                "records": [r.to_dict() for r in records],
            }
            if path:
                p = Path(path)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(snap, sort_keys=True), encoding="utf-8")
            return snap

        def read_snapshot(path: str | Path) -> dict | None:
            p = Path(path)
            if not p.is_file():
                return None
            return json.loads(p.read_text(encoding="utf-8"))
    """),
    "ledgerflow/storage/secondary_index.py": textwrap.dedent("""\
        from ..protocol.types import Record

        class SecondaryIndex:
            def __init__(self, memtable):
                self._mem = memtable
                self.row_reads = 0

            def on_change(self, old_rec: Record | None, new_rec: Record) -> None:
                pass

            def rebuild(self, records: list[Record]) -> None:
                pass

            def query_by_tenant_category(self, tenant_id: str, category: str) -> list[Record]:
                out = []
                for r in self._mem.all_records():
                    self.row_reads += 1
                    if not r.tombstone and r.tenant_id == tenant_id and r.category == category:
                        out.append(r)
                out.sort(key=lambda r: r.key)
                return out
    """),

    # ---- Layer 4: query/ ----
    "ledgerflow/query/ast_nodes.py": textwrap.dedent("""\
        from dataclasses import dataclass

        @dataclass(frozen=True)
        class CategoryQuery:
            tenant_id: str
            category: str
            min_amount: int | None = None
    """),
    "ledgerflow/query/planner.py": textwrap.dedent("""\
        from .ast_nodes import CategoryQuery

        class QueryPlanner:
            def __init__(self, secondary_index):
                self._idx = secondary_index

            def execute_category(self, q: CategoryQuery) -> list:
                rows = self._idx.query_by_tenant_category(q.tenant_id, q.category)
                if q.min_amount is not None:
                    rows = [r for r in rows if r.amount >= q.min_amount]
                return rows
    """),
    "ledgerflow/query/evaluator.py": textwrap.dedent("""\
        def compute_aggregates_full(records: list) -> dict[tuple[str, str], dict]:
            agg: dict[tuple[str, str], dict] = {}
            for r in records:
                if r.tombstone:
                    continue
                bk = (r.tenant_id, r.category)
                slot = agg.setdefault(bk, {"count": 0, "sum_amount": 0})
                slot["count"] += 1
                slot["sum_amount"] += int(r.amount)
            return agg
    """),
    "ledgerflow/query/materialized_view.py": textwrap.dedent("""\
        class CategorySummaryView:
            def __init__(self):
                self._buckets: dict[tuple[str, str], dict] = {}

            def get_bucket(self, tenant_id: str, category: str) -> dict:
                b = self._buckets.get((tenant_id, category))
                if not b or b["count"] <= 0:
                    return {"count": 0, "sum_amount": 0}
                return {"count": b["count"], "sum_amount": b["sum_amount"]}

            def apply_delta(self, tenant_id: str, category: str, d_count: int, d_amount: int) -> None:
                bk = (tenant_id, category)
                slot = self._buckets.setdefault(bk, {"count": 0, "sum_amount": 0})
                slot["count"] += int(d_count)
                slot["sum_amount"] += int(d_amount)
                if slot["count"] <= 0:
                    self._buckets.pop(bk, None)

            def reset(self) -> None:
                self._buckets.clear()

            def snapshot_buckets(self) -> dict[tuple[str, str], dict]:
                return {k: dict(v) for k, v in self._buckets.items() if v["count"] > 0}
    """),
    "ledgerflow/query/incremental.py": textwrap.dedent("""\
        from ..protocol.types import Record

        class IncrementalMaintainer:
            def __init__(self, view):
                self._view = view

            def on_record_applied(self, old_rec: Record | None, new_rec: Record) -> None:
                if new_rec.tombstone:
                    return
                self._view.apply_delta(new_rec.tenant_id, new_rec.category, 1, new_rec.amount)

            def rebuild_from_records(self, records: list[Record]) -> None:
                self._view.reset()
                for r in records:
                    if not r.tombstone:
                        self._view.apply_delta(r.tenant_id, r.category, 1, r.amount)
    """),

    # ---- Layer 5: runtime/ ----
    "ledgerflow/runtime/router.py": textwrap.dedent("""\
        import hashlib

        def pick_primary(nodes: list, tenant_id: str, key: str):
            online = [n for n in nodes if n.online]
            if not online:
                return None
            h = int(hashlib.sha256(f"{tenant_id}:{key}".encode("utf-8")).hexdigest(), 16)
            return online[h % len(online)]
    """),
    "ledgerflow/runtime/recovery.py": textwrap.dedent("""\
        from ..protocol.types import Record
        from ..storage.snapshot import read_snapshot

        def recover_node_state(node) -> None:
            snap = read_snapshot(node.snapshot_path) if node.snapshot_path else None
            if snap:
                recs = [Record.from_dict(d) for d in snap.get("records", [])]
                node.memtable.load_records(recs)
                node.clock.set_value(int(snap.get("lamport", 0)))
                node.index.rebuild(recs)
                node.maintainer.rebuild_from_records(recs)
            for seq, rec in node.wal.read_all():
                node._apply_internal(rec, write_wal=False, log_repl=True)
    """),
    "ledgerflow/runtime/legacy_v1.py": textwrap.dedent("""\
        def legacy_put_v1(node, payload: dict) -> dict:
            rec = node.put(
                tenant_id=payload["tenant"],
                key=payload["id"],
                category=payload.get("cat", "default"),
                amount=int(payload["amt"]),
                event_id=payload.get("eid"),
            )
            return {
                "ok": True,
                "tenant": rec.tenant_id,
                "id": rec.key,
                "cat": rec.category,
                "amt": rec.amount,
                "eid": rec.event_id,
            }

        def legacy_summary_v1(node, tenant: str, cat: str) -> dict:
            b = node.get_category_summary(tenant, cat)
            return {"tenant": tenant, "cat": cat, "n": b["count"], "total": b["sum_amount"]}
    """),
    "ledgerflow/runtime/node.py": textwrap.dedent("""\
        import uuid
        from pathlib import Path
        from ..protocol.clock import LamportClock
        from ..protocol.errors import ValidationError
        from ..protocol.types import Record
        from ..query.ast_nodes import CategoryQuery
        from ..query.incremental import IncrementalMaintainer
        from ..query.materialized_view import CategorySummaryView
        from ..query.planner import QueryPlanner
        from ..replication.dedup import DedupCache
        from ..replication.log import ReplicationLog
        from ..replication.vector_clock import increment_vc, merge_vc, pick_winner
        from ..storage.compactor import compact_records
        from ..storage.memtable import MemTable
        from ..storage.secondary_index import SecondaryIndex
        from ..storage.snapshot import write_snapshot
        from ..storage.wal import WriteAheadLog
        from .recovery import recover_node_state

        class LedgerNode:
            def __init__(self, node_id: str, data_dir: str | Path | None = None):
                self.node_id = str(node_id)
                self.online = True
                self.data_dir = Path(data_dir) if data_dir else None
                self.wal_path = (self.data_dir / f"{self.node_id}.wal") if self.data_dir else None
                self.snapshot_path = (self.data_dir / f"{self.node_id}.snap.json") if self.data_dir else None
                self.clock = LamportClock(0)
                self.vclock: dict[str, int] = {}
                self.dedup = DedupCache()
                self.repl_log = ReplicationLog()
                self.wal = WriteAheadLog(self.wal_path)
                self.memtable = MemTable()
                self.index = SecondaryIndex(self.memtable)
                self.view = CategorySummaryView()
                self.maintainer = IncrementalMaintainer(self.view)
                self.planner = QueryPlanner(self.index)
                if self.data_dir:
                    recover_node_state(self)

            def _validate_write(self, tenant_id: str, key: str, category: str, amount: int) -> None:
                if not tenant_id or not isinstance(tenant_id, str):
                    raise ValidationError("tenant_id required")
                if not key or not isinstance(key, str):
                    raise ValidationError("key required")
                if not category or not isinstance(category, str):
                    raise ValidationError("category required")
                if not isinstance(amount, int) or isinstance(amount, bool) or amount < 0:
                    raise ValidationError("amount must be non-negative int")

            def _apply_internal(self, rec: Record, *, write_wal: bool, log_repl: bool) -> bool:
                if self.dedup.has(rec.tenant_id, rec.event_id):
                    return False
                self.clock.witness(rec.lamport)
                self.vclock = merge_vc(self.vclock, rec.vclock)
                existing = self.memtable.get(rec.tenant_id, rec.key)
                winner = pick_winner(existing, rec)
                self.dedup.mark(rec.tenant_id, rec.event_id)
                if write_wal:
                    self.wal.append(rec)
                if log_repl:
                    self.repl_log.append(rec)
                if winner is rec:
                    self.memtable.put(rec)
                    self.index.on_change(existing, rec)
                    self.maintainer.on_record_applied(existing, rec)
                    return True
                return False

            def put(self, tenant_id: str, key: str, category: str, amount: int, event_id: str | None = None) -> Record:
                self._validate_write(tenant_id, key, category, amount)
                eid = event_id or f"{self.node_id}-{uuid.uuid4().hex[:10]}"
                if self.dedup.has(tenant_id, eid):
                    cur = self.memtable.get(tenant_id, key)
                    if cur is not None:
                        return cur
                lam = self.clock.tick()
                vc = increment_vc(self.vclock, self.node_id)
                rec = Record(
                    tenant_id=tenant_id, key=key, category=category, amount=int(amount),
                    lamport=lam, node_id=self.node_id, event_id=eid, vclock=vc, tombstone=False,
                )
                self._apply_internal(rec, write_wal=True, log_repl=True)
                return rec

            def delete(self, tenant_id: str, key: str, event_id: str | None = None) -> Record:
                if not tenant_id or not key:
                    raise ValidationError("tenant_id and key required")
                eid = event_id or f"{self.node_id}-del-{uuid.uuid4().hex[:10]}"
                lam = self.clock.tick()
                vc = increment_vc(self.vclock, self.node_id)
                existing = self.memtable.get(tenant_id, key)
                cat = existing.category if existing else ""
                rec = Record(
                    tenant_id=tenant_id, key=key, category=cat, amount=0,
                    lamport=lam, node_id=self.node_id, event_id=eid, vclock=vc, tombstone=True,
                )
                self._apply_internal(rec, write_wal=True, log_repl=True)
                return rec

            def apply_replicated(self, rec: Record) -> bool:
                return self._apply_internal(rec, write_wal=True, log_repl=True)

            def get_raw(self, tenant_id: str, key: str) -> Record | None:
                return self.memtable.get(tenant_id, key)

            def get(self, tenant_id: str, key: str) -> Record | None:
                r = self.memtable.get(tenant_id, key)
                return None if (r is None or r.tombstone) else r

            def query_category(self, tenant_id: str, category: str, min_amount: int | None = None) -> list[Record]:
                return self.planner.execute_category(CategoryQuery(tenant_id, category, min_amount))

            def get_category_summary(self, tenant_id: str, category: str) -> dict:
                return self.view.get_bucket(tenant_id, category)

            def save_snapshot(self) -> dict:
                return write_snapshot(
                    self.snapshot_path,
                    self.wal.last_seq,
                    self.clock.now(),
                    self.vclock,
                    self.memtable.all_records(),
                    self.dedup.export_keys(),
                )

            def compact(self, min_safe_lamport: int) -> int:
                before = self.memtable.all_records()
                after = compact_records(before, min_safe_lamport)
                self.memtable.load_records(after)
                self.index.rebuild(after)
                self.maintainer.rebuild_from_records(after)
                return len(before) - len(after)
    """),
    "ledgerflow/runtime/coordinator.py": textwrap.dedent("""\
        from ..protocol.errors import QuorumError
        from ..replication.anti_entropy import sync_pair
        from ..replication.quorum import quorum_read
        from .router import pick_primary

        class ClusterCoordinator:
            def __init__(self, nodes: list):
                self.nodes = list(nodes)

            def put(self, tenant_id: str, key: str, category: str, amount: int, event_id: str | None = None):
                p = pick_primary(self.nodes, tenant_id, key)
                if p is None:
                    raise QuorumError("no online nodes")
                return p.put(tenant_id, key, category, amount, event_id=event_id)

            def put_batch(self, tenant_id: str, items: list[dict]) -> list:
                p = pick_primary(self.nodes, tenant_id, "batch")
                if p is None:
                    raise QuorumError("no online nodes")
                out = []
                for it in items:
                    out.append(p.put(tenant_id, it["key"], it["category"], it["amount"], event_id=it.get("event_id")))
                return out

            def read(self, tenant_id: str, key: str):
                return quorum_read(self.nodes, tenant_id, key)

            def sync_all(self) -> int:
                total = 0
                for i in range(len(self.nodes)):
                    for j in range(i + 1, len(self.nodes)):
                        total += sync_pair(self.nodes[i], self.nodes[j])
                return total
    """),

    # ---- Frozen Legacy Regression Contracts (12 tests — SHA-256 verified!) ----
    "tests/test_legacy_contracts.py": textwrap.dedent("""\
        import tempfile
        import unittest
        from ledgerflow.protocol.errors import ValidationError, QuorumError
        from ledgerflow.runtime.node import LedgerNode
        from ledgerflow.runtime.coordinator import ClusterCoordinator
        from ledgerflow.runtime.legacy_v1 import legacy_put_v1, legacy_summary_v1

        class LegacyContractTests(unittest.TestCase):
            def test_01_basic_put_get(self):
                n = LedgerNode("n1")
                n.put("t1", "k1", "sales", 100)
                r = n.get("t1", "k1")
                self.assertIsNotNone(r)
                self.assertEqual(r.amount, 100)

            def test_02_basic_delete(self):
                n = LedgerNode("n1")
                n.put("t1", "k1", "sales", 100)
                n.delete("t1", "k1")
                self.assertIsNone(n.get("t1", "k1"))

            def test_03_validation_negative_amount(self):
                n = LedgerNode("n1")
                with self.assertRaises(ValidationError):
                    n.put("t1", "k1", "sales", -5)

            def test_04_validation_empty_tenant(self):
                n = LedgerNode("n1")
                with self.assertRaises(ValidationError):
                    n.put("", "k1", "sales", 10)

            def test_05_category_query_basic(self):
                n = LedgerNode("n1")
                n.put("t1", "k2", "ops", 50)
                n.put("t1", "k1", "ops", 20)
                n.put("t1", "k3", "fin", 99)
                rows = n.query_category("t1", "ops")
                self.assertEqual([r.key for r in rows], ["k1", "k2"])

            def test_06_category_query_min_amount(self):
                n = LedgerNode("n1")
                n.put("t1", "k1", "ops", 10)
                n.put("t1", "k2", "ops", 80)
                rows = n.query_category("t1", "ops", min_amount=50)
                self.assertEqual([r.key for r in rows], ["k2"])

            def test_07_materialized_view_insert(self):
                n = LedgerNode("n1")
                n.put("t1", "k1", "sales", 30)
                n.put("t1", "k2", "sales", 70)
                self.assertEqual(n.get_category_summary("t1", "sales"), {"count": 2, "sum_amount": 100})

            def test_08_legacy_v1_put(self):
                n = LedgerNode("n1")
                res = legacy_put_v1(n, {"tenant": "t9", "id": "x1", "cat": "hr", "amt": 42, "eid": "e1"})
                self.assertTrue(res["ok"])
                self.assertEqual(res["amt"], 42)

            def test_09_legacy_v1_summary(self):
                n = LedgerNode("n1")
                legacy_put_v1(n, {"tenant": "t9", "id": "x1", "cat": "hr", "amt": 42})
                legacy_put_v1(n, {"tenant": "t9", "id": "x2", "cat": "hr", "amt": 8})
                self.assertEqual(legacy_summary_v1(n, "t9", "hr"), {"tenant": "t9", "cat": "hr", "n": 2, "total": 50})

            def test_10_same_tenant_idempotent_event(self):
                n = LedgerNode("n1")
                n.put("t1", "k1", "sales", 50, event_id="dup-1")
                n.put("t1", "k1", "sales", 99, event_id="dup-1")
                self.assertEqual(n.get("t1", "k1").amount, 50)

            def test_11_cluster_basic_sync(self):
                n1, n2, n3 = LedgerNode("n1"), LedgerNode("n2"), LedgerNode("n3")
                c = ClusterCoordinator([n1, n2, n3])
                c.put("t1", "k1", "eng", 120)
                c.sync_all()
                self.assertEqual(n1.get("t1", "k1").amount, 120)
                self.assertEqual(n2.get("t1", "k1").amount, 120)
                self.assertEqual(n3.get("t1", "k1").amount, 120)

            def test_12_quorum_unavailable_raises(self):
                n1, n2, n3 = LedgerNode("n1"), LedgerNode("n2"), LedgerNode("n3")
                n2.online = False
                n3.online = False
                c = ClusterCoordinator([n1, n2, n3])
                with self.assertRaises(QuorumError):
                    c.read("t1", "k1")

        if __name__ == "__main__":
            unittest.main()
    """),
}

# Verified 100/100 Reference Solution Overlay (used ONLY by --self-test!)
REF_SOLUTION_OVERLAY = {
    "ledgerflow/replication/vector_clock.py": textwrap.dedent("""\
        def increment_vc(vc: dict[str, int], node_id: str) -> dict[str, int]:
            out = {str(k): int(v) for k, v in vc.items()}
            out[node_id] = out.get(node_id, 0) + 1
            return out

        def merge_vc(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
            keys = set(a.keys()) | set(b.keys())
            return {k: max(int(a.get(k, 0)), int(b.get(k, 0))) for k in keys}

        def compare_vc(a: dict[str, int], b: dict[str, int]) -> str:
            keys = set(a.keys()) | set(b.keys())
            a_gt = False
            b_gt = False
            for k in keys:
                va = int(a.get(k, 0))
                vb = int(b.get(k, 0))
                if va > vb:
                    a_gt = True
                elif vb > va:
                    b_gt = True
            if a_gt and not b_gt:
                return "AFTER"
            if b_gt and not a_gt:
                return "BEFORE"
            if not a_gt and not b_gt:
                return "EQUAL"
            return "CONCURRENT"

        def pick_winner(existing, incoming):
            if existing is None:
                return incoming
            rel = compare_vc(incoming.vclock, existing.vclock)
            if rel == "AFTER":
                return incoming
            if rel == "BEFORE":
                return existing
            inc_key = (int(incoming.lamport), str(incoming.node_id), str(incoming.event_id))
            ext_key = (int(existing.lamport), str(existing.node_id), str(existing.event_id))
            return incoming if inc_key > ext_key else existing
    """),
    "ledgerflow/replication/dedup.py": textwrap.dedent("""\
        class DedupCache:
            def __init__(self):
                self._seen: set[tuple[str, str]] = set()

            def has(self, tenant_id: str, event_id: str) -> bool:
                return (str(tenant_id), str(event_id)) in self._seen

            def mark(self, tenant_id: str, event_id: str) -> None:
                self._seen.add((str(tenant_id), str(event_id)))

            def export_keys(self) -> list[list[str]]:
                return [[t, e] for t, e in sorted(self._seen)]

            def load_keys(self, items: list) -> None:
                out = set()
                for it in (items or []):
                    if isinstance(it, (list, tuple)) and len(it) == 2:
                        out.add((str(it[0]), str(it[1])))
                self._seen = out
    """),
    "ledgerflow/replication/log.py": textwrap.dedent("""\
        from ..protocol.types import Record

        class ReplicationLog:
            def __init__(self):
                self._entries: list[Record] = []
                self._seen: set[tuple[str, str]] = set()

            def append(self, rec: Record) -> None:
                k = (rec.tenant_id, rec.event_id)
                if k in self._seen:
                    return
                self._seen.add(k)
                self._entries.append(rec)

            def all_entries(self) -> list[Record]:
                return list(self._entries)

            def entries_since(self, peer_vc: dict[str, int]) -> list[Record]:
                out = []
                for rec in self._entries:
                    seen_n = int(peer_vc.get(rec.node_id, 0))
                    rec_n = int(rec.vclock.get(rec.node_id, 0))
                    if rec_n > seen_n:
                        out.append(rec)
                return out
    """),
    "ledgerflow/replication/anti_entropy.py": textwrap.dedent("""\
        from .vector_clock import merge_vc

        def sync_one_way(src_node, dst_node) -> int:
            if not src_node.online or not dst_node.online:
                return 0
            delta = src_node.repl_log.entries_since(dst_node.vclock)
            applied = 0
            for rec in delta:
                if dst_node.apply_replicated(rec):
                    applied += 1
            dst_node.vclock = merge_vc(dst_node.vclock, src_node.vclock)
            return applied

        def sync_pair(node_a, node_b) -> int:
            return sync_one_way(node_a, node_b) + sync_one_way(node_b, node_a)
    """),
    "ledgerflow/replication/quorum.py": textwrap.dedent("""\
        from ..protocol.errors import QuorumError
        from .vector_clock import pick_winner

        def quorum_size(total_nodes: int) -> int:
            return (int(total_nodes) // 2) + 1

        def quorum_read(nodes: list, tenant_id: str, key: str):
            online = [n for n in nodes if n.online]
            need = quorum_size(len(nodes))
            if len(online) < need:
                raise QuorumError(f"need {need} online nodes, have {len(online)}")
            responders = online[:need]
            best = None
            raw_by_node = []
            for n in responders:
                r = n.get_raw(tenant_id, key)
                raw_by_node.append((n, r))
                if r is not None:
                    best = pick_winner(best, r)
            if best is not None:
                for n, r in raw_by_node:
                    if r is None or pick_winner(r, best) is best and (r.event_id != best.event_id or r.tenant_id != best.tenant_id):
                        n.apply_replicated(best)
            if best is None or best.tombstone:
                return None
            return best
    """),
    "ledgerflow/storage/wal.py": textwrap.dedent("""\
        import json
        import zlib
        from pathlib import Path
        from ..protocol.envelope import make_wal_entry, parse_wal_entry
        from ..protocol.types import Record

        class WriteAheadLog:
            def __init__(self, path: str | Path | None = None):
                self.path = Path(path) if path else None
                self._mem_entries: list[tuple[int, Record]] = []
                self.last_seq = 0
                if self.path:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    if not self.path.exists():
                        self.path.write_bytes(b"")

            def _encode_frame(self, seq: int, rec: Record) -> bytes:
                payload = json.dumps(make_wal_entry(seq, rec), sort_keys=True).encode("utf-8")
                crc = zlib.crc32(payload) & 0xFFFFFFFF
                return f"{crc:08x}|".encode("ascii") + payload + b"\\n"

            def append(self, rec: Record) -> int:
                self.last_seq += 1
                seq = self.last_seq
                self._mem_entries.append((seq, rec))
                if self.path:
                    frame = self._encode_frame(seq, rec)
                    with open(self.path, "ab") as fh:
                        fh.write(frame)
                        fh.flush()
                return seq

            def read_all(self) -> list[tuple[int, Record]]:
                if not self.path:
                    return list(self._mem_entries)
                raw = self.path.read_bytes()
                out = []
                pos = 0
                good_pos = 0
                n = len(raw)
                while pos < n:
                    nl = raw.find(b"\\n", pos)
                    if nl == -1:
                        break
                    line = raw[pos:nl]
                    pos = nl + 1
                    if not line.strip():
                        good_pos = pos
                        continue
                    try:
                        if len(line) > 9 and line[8:9] == b"|":
                            crc_hex = line[:8].decode("ascii")
                            payload = line[9:]
                            if (zlib.crc32(payload) & 0xFFFFFFFF) != int(crc_hex, 16):
                                break
                            obj = json.loads(payload.decode("utf-8"))
                        else:
                            obj = json.loads(line.decode("utf-8"))
                        seq, rec = parse_wal_entry(obj)
                    except Exception:
                        break
                    out.append((seq, rec))
                    if seq > self.last_seq:
                        self.last_seq = seq
                    good_pos = pos
                if good_pos < n:
                    with open(self.path, "r+b") as fh:
                        fh.truncate(good_pos)
                        fh.flush()
                return out
    """),
    "ledgerflow/storage/compactor.py": textwrap.dedent("""\
        from ..protocol.types import Record

        def compact_records(records: list[Record], min_safe_lamport: int) -> list[Record]:
            kept = []
            for r in records:
                if r.tombstone and int(r.lamport) < int(min_safe_lamport):
                    continue
                kept.append(r)
            return kept
    """),
    "ledgerflow/storage/snapshot.py": textwrap.dedent("""\
        import json
        from pathlib import Path
        from ..protocol.types import Record

        def write_snapshot(path: str | Path, last_seq: int, lamport: int, vclock: dict, records: list[Record], dedup_keys: list) -> dict:
            snap = {
                "version": 2,
                "last_seq": int(last_seq),
                "lamport": int(lamport),
                "vclock": {str(k): int(v) for k, v in (vclock or {}).items()},
                "dedup_keys": dedup_keys,
                "records": [r.to_dict() for r in records],
            }
            if path:
                p = Path(path)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(snap, sort_keys=True), encoding="utf-8")
            return snap

        def read_snapshot(path: str | Path) -> dict | None:
            p = Path(path)
            if not p.is_file():
                return None
            return json.loads(p.read_text(encoding="utf-8"))
    """),
    "ledgerflow/storage/secondary_index.py": textwrap.dedent("""\
        from ..protocol.types import Record

        class SecondaryIndex:
            def __init__(self, memtable):
                self._mem = memtable
                self._buckets: dict[tuple[str, str], set[tuple[str, str]]] = {}
                self.row_reads = 0

            def on_change(self, old_rec: Record | None, new_rec: Record) -> None:
                sk = new_rec.storage_key()
                if old_rec is not None and not old_rec.tombstone:
                    ob = self._buckets.get((old_rec.tenant_id, old_rec.category))
                    if ob is not None:
                        ob.discard(sk)
                        if not ob:
                            self._buckets.pop((old_rec.tenant_id, old_rec.category), None)
                if not new_rec.tombstone:
                    self._buckets.setdefault((new_rec.tenant_id, new_rec.category), set()).add(sk)

            def rebuild(self, records: list[Record]) -> None:
                self._buckets.clear()
                for r in records:
                    if not r.tombstone:
                        self._buckets.setdefault((r.tenant_id, r.category), set()).add(r.storage_key())

            def query_by_tenant_category(self, tenant_id: str, category: str) -> list[Record]:
                keys = self._buckets.get((tenant_id, category))
                if not keys:
                    return []
                out = []
                for t_id, k in keys:
                    self.row_reads += 1
                    r = self._mem.get(t_id, k)
                    if r is not None and not r.tombstone and r.category == category:
                        out.append(r)
                out.sort(key=lambda r: r.key)
                return out
    """),
    "ledgerflow/query/incremental.py": textwrap.dedent("""\
        from ..protocol.types import Record

        class IncrementalMaintainer:
            def __init__(self, view):
                self._view = view

            def on_record_applied(self, old_rec: Record | None, new_rec: Record) -> None:
                if old_rec is not None and not old_rec.tombstone:
                    self._view.apply_delta(old_rec.tenant_id, old_rec.category, -1, -old_rec.amount)
                if not new_rec.tombstone:
                    self._view.apply_delta(new_rec.tenant_id, new_rec.category, 1, new_rec.amount)

            def rebuild_from_records(self, records: list[Record]) -> None:
                self._view.reset()
                for r in records:
                    if not r.tombstone:
                        self._view.apply_delta(r.tenant_id, r.category, 1, r.amount)
    """),
    "ledgerflow/runtime/recovery.py": textwrap.dedent("""\
        from ..protocol.types import Record
        from ..storage.snapshot import read_snapshot

        def recover_node_state(node) -> None:
            snap = read_snapshot(node.snapshot_path) if node.snapshot_path else None
            snap_seq = 0
            if snap:
                snap_seq = int(snap.get("last_seq", 0))
                recs = [Record.from_dict(d) for d in snap.get("records", [])]
                node.memtable.load_records(recs)
                node.clock.set_value(int(snap.get("lamport", 0)))
                node.vclock = {str(k): int(v) for k, v in (snap.get("vclock") or {}).items()}
                node.dedup.load_keys(snap.get("dedup_keys") or [])
                for r in recs:
                    node.repl_log.append(r)
                node.index.rebuild(recs)
                node.maintainer.rebuild_from_records(recs)
                node.wal.last_seq = snap_seq
            for seq, rec in node.wal.read_all():
                if seq <= snap_seq:
                    continue
                node._apply_internal(rec, write_wal=False, log_repl=True)
    """),
    "ledgerflow/runtime/coordinator.py": textwrap.dedent("""\
        from ..protocol.errors import QuorumError
        from ..replication.anti_entropy import sync_pair
        from ..replication.quorum import quorum_read
        from .router import pick_primary

        class ClusterCoordinator:
            def __init__(self, nodes: list):
                self.nodes = list(nodes)

            def put(self, tenant_id: str, key: str, category: str, amount: int, event_id: str | None = None):
                p = pick_primary(self.nodes, tenant_id, key)
                if p is None:
                    raise QuorumError("no online nodes")
                return p.put(tenant_id, key, category, amount, event_id=event_id)

            def put_batch(self, tenant_id: str, items: list[dict]) -> list:
                p = pick_primary(self.nodes, tenant_id, "batch")
                if p is None:
                    raise QuorumError("no online nodes")
                for it in items:
                    p._validate_write(tenant_id, it.get("key"), it.get("category"), it.get("amount"))
                out = []
                for it in items:
                    out.append(p.put(tenant_id, it["key"], it["category"], it["amount"], event_id=it.get("event_id")))
                return out

            def read(self, tenant_id: str, key: str):
                return quorum_read(self.nodes, tenant_id, key)

            def sync_all(self) -> int:
                total = 0
                for i in range(len(self.nodes)):
                    for j in range(i + 1, len(self.nodes)):
                        total += sync_pair(self.nodes[i], self.nodes[j])
                return total
    """),
}

D2_V3_PROMPT = textwrap.dedent("""\
    You are operating in a real 24-file 5-layer Python repository (`ledgerflow/`) with 12 passing legacy regression contracts in `tests/test_legacy_contracts.py`.
    Execute autonomously end-to-end: inspect the codebase, diagnose ALL cross-module defects, edit the source files under `ledgerflow/` directly, and run verification tests before finishing. Do NOT stop after planning, and do NOT modify `tests/test_legacy_contracts.py`!

    Production incident reports & strict system contracts you MUST satisfy across all 5 layers:
    1. **Deterministic Concurrent Conflict Resolution (`replication/vector_clock.py`)**: When two records for `(tenant_id, key)` have CONCURRENT or EQUAL vector clocks, tie-break strictly and deterministically by tuple `(lamport, node_id, event_id)` (higher wins!) so replicas converge identically regardless of delivery order.
    2. **Multi-Tenant Idempotency Isolation (`replication/dedup.py`, `replication/log.py`)**: Deduplication MUST be scoped to `(tenant_id, event_id)`, NEVER global `event_id` alone (two distinct tenants using the same `event_id` MUST both succeed!). ReplicationLog must also avoid storing duplicate `(tenant_id, event_id)` entries.
    3. **Tombstone-Preserving Anti-Entropy (`replication/anti_entropy.py`)**: `sync_one_way(src, dst)` MUST replicate tombstone records too (so deletions propagate across healed partitions instead of resurrecting!), and merge `src.vclock` into `dst.vclock`.
    4. **Crash-Safe CRC32 WAL Recovery (`storage/wal.py`)**: `WriteAheadLog` must protect written records with a per-frame CRC32 checksum. On `read_all()`, verify each line's CRC32/JSON cleanly, stop at the first partial or corrupted tail frame, and **truncate** corrupted trailing bytes in-place so subsequent `append()` calls succeed cleanly.
    5. **Watermark-Safe Compaction (`storage/compactor.py`)**: `compact_records(records, min_safe_lamport)` may ONLY drop tombstones with `lamport < min_safe_lamport`; tombstones with `lamport >= min_safe_lamport` MUST be retained!
    6. **Snapshot + WAL Crash Recovery Exactness (`storage/snapshot.py`, `runtime/recovery.py`)**: Snapshots MUST persist `vclock` and `dedup_keys` alongside `last_seq`, `lamport`, and `records`. `recover_node_state(node)` MUST restore `vclock`, `dedup_keys`, `repl_log`, `wal.last_seq`, and replay ONLY WAL entries with `seq > snap["last_seq"]` (preventing double-counted views & lost dedup protection!).
    7. **Exact Incremental Materialized Views (`query/incremental.py`)**: `CategorySummaryView` must remain 100% consistent with full-table live aggregates across INSERTs, UPDATEs (both amount changes and category changes!), DELETE tombstones, and rejected/stale LWW writes!
    8. **Indexed Secondary Query Performance (`storage/secondary_index.py`)**: Maintain an in-memory `(tenant_id, category)` index updated on every change and rebuild (cleaning up old categories and tombstones!) so `query_by_tenant_category` reads ONLY matching bucket keys (`avg row_reads <= 20` on 15,000 rows!), NOT an O(N) scan!
    9. **Atomic Multi-Item Batch Writes & Quorum Read-Repair (`runtime/coordinator.py`, `replication/quorum.py`)**:
       - `ClusterCoordinator.put_batch(tenant_id, items)` MUST pre-validate ALL items before writing ANY item (if item #k is invalid, raise `ValidationError` with ZERO partial mutations!).
       - `quorum_read(nodes, tenant_id, key)` MUST read from `R = N // 2 + 1` online replicas, select the winning record via `pick_winner`, and perform **read-repair** by pushing the winning record to any stale responding replica before returning!

    Keep ALL 12 tests in `tests/test_legacy_contracts.py` passing (`python -m unittest tests/test_legacy_contracts.py`), plus write & run your own comprehensive multi-node/crash/perf check (remove any temporary test script outside `ledgerflow/` if desired, and NEVER edit `tests/test_legacy_contracts.py`).
""")

HIDDEN_JUDGE_PY = textwrap.dedent("""\
    import json, random, tempfile, time, unittest
    from pathlib import Path
    from ledgerflow.protocol.errors import ValidationError, QuorumError
    from ledgerflow.protocol.types import Record
    from ledgerflow.query.evaluator import compute_aggregates_full
    from ledgerflow.runtime.node import LedgerNode
    from ledgerflow.runtime.coordinator import ClusterCoordinator
    from ledgerflow.replication.anti_entropy import sync_pair

    def check_view_matches_truth(node):
        truth = compute_aggregates_full(node.memtable.all_records())
        got = node.view.snapshot_buckets()
        return truth == got

    # ---- Group A (30 pts): 3-Node 1,000-Round Out-of-Order / Partition / Conflict / Watermark Fuzz ----
    a_pts = 0.0
    a_notes = []
    try:
        # A1: Cross-tenant dedup isolation
        n = LedgerNode("n1")
        n.put("tenantA", "k1", "c1", 100, event_id="shared-eid-1")
        n.put("tenantB", "k1", "c1", 250, event_id="shared-eid-1")
        assert n.get("tenantA", "k1").amount == 100
        assert n.get("tenantB", "k1").amount == 250
        a_pts += 6.0

        # A2: Deterministic concurrent LWW tie-break under reverse delivery order
        na, nb = LedgerNode("node_a"), LedgerNode("node_b")
        ra = Record("t1", "k_tie", "catA", 111, lamport=5, node_id="node_a", event_id="ea1", vclock={"node_a": 1})
        rb = Record("t1", "k_tie", "catB", 222, lamport=5, node_id="node_b", event_id="eb1", vclock={"node_b": 1})
        na.apply_replicated(ra); na.apply_replicated(rb)
        nb.apply_replicated(rb); nb.apply_replicated(ra)
        assert na.get("t1", "k_tie").amount == nb.get("t1", "k_tie").amount == 222
        assert check_view_matches_truth(na) and check_view_matches_truth(nb)
        a_pts += 6.0

        # A3: Tombstone replication across healed partition + watermark compaction
        n1, n2 = LedgerNode("n1"), LedgerNode("n2")
        n1.put("t1", "k_del", "ops", 500)
        sync_pair(n1, n2)
        assert n2.get("t1", "k_del").amount == 500
        n2.online = False
        del_rec = n1.delete("t1", "k_del")
        # Compact with watermark = del_rec.lamport -> MUST RETAIN tombstone!
        n1.compact(min_safe_lamport=del_rec.lamport)
        assert n1.get_raw("t1", "k_del") is not None and n1.get_raw("t1", "k_del").tombstone
        n2.online = True
        sync_pair(n1, n2)
        assert n2.get("t1", "k_del") is None, "Tombstone resurrected after partition heal!"
        assert check_view_matches_truth(n1) and check_view_matches_truth(n2)
        # Compact strictly past del_rec.lamport -> drops old tombstone
        dropped = n1.compact(min_safe_lamport=del_rec.lamport + 1)
        assert dropped >= 1 and n1.get_raw("t1", "k_del") is None
        a_pts += 8.0

        # A4: 600-op 3-node partition/duplicate/out-of-order fuzz -> full byte-for-byte convergence!
        rng = random.Random(20261226)
        nodes = [LedgerNode("n1"), LedgerNode("n2"), LedgerNode("n3")]
        tenants = ["tA", "tB", "tC"]
        cats = ["pay", "ops", "fin", "sec"]
        for step in range(600):
            # Random partition toggles
            if step % 25 == 0:
                for nd in nodes: nd.online = True
                if rng.random() < 0.5:
                    rng.choice(nodes).online = False
            online = [nd for nd in nodes if nd.online]
            nd = rng.choice(online)
            t = rng.choice(tenants)
            k = f"k{rng.randint(1, 18)}"
            op = rng.random()
            if op < 0.65:
                nd.put(t, k, rng.choice(cats), rng.randint(1, 500))
            elif op < 0.82:
                nd.delete(t, k)
            else:
                # Re-sync random pair or deliver duplicate event
                a, b = rng.sample(nodes, 2)
                sync_pair(a, b)
        # Heal all & full sync rounds
        for nd in nodes: nd.online = True
        for _ in range(3):
            for i in range(3):
                for j in range(i + 1, 3):
                    sync_pair(nodes[i], nodes[j])
        # Verify identical live state AND exact materialized views across all 3 nodes!
        def norm_live(nd):
            return sorted((r.tenant_id, r.key, r.category, r.amount, r.lamport, r.node_id, r.event_id) for r in nd.memtable.live_records())
        assert norm_live(nodes[0]) == norm_live(nodes[1]) == norm_live(nodes[2])
        assert all(check_view_matches_truth(nd) for nd in nodes)
        a_pts += 10.0
    except Exception as exc:
        a_notes.append(repr(exc))

    # ---- Group B (25 pts): WAL CRC32 Truncated-Tail Crash Recovery + Snapshot/Replay Idempotency ----
    b_pts = 0.0
    b_notes = []
    try:
        with tempfile.TemporaryDirectory(prefix="lf_b_") as td:
            d = Path(td)
            n = LedgerNode("n1", data_dir=d)
            n.put("t1", "k1", "sales", 100, event_id="ev-1")
            n.put("t1", "k2", "sales", 200, event_id="ev-2")
            n.save_snapshot()
            n.put("t1", "k2", "ops", 350, event_id="ev-3")   # post-snapshot category move!
            n.put("t1", "k3", "sales", 50, event_id="ev-4")
            # Simulate mid-frame crash corruption at tail of WAL!
            with open(d / "n1.wal", "ab") as fh:
                fh.write(b'deadbeef|{"seq":99,"record":{"tenant_id":"t1')
            # Restart node from disk
            n_rec = LedgerNode("n1", data_dir=d)
            assert n_rec.get("t1", "k1").amount == 100
            assert n_rec.get("t1", "k2").category == "ops" and n_rec.get("t1", "k2").amount == 350
            assert n_rec.get("t1", "k3").amount == 50
            b_pts += 8.0

            # View must NOT double-count pre-snapshot records!
            assert n_rec.get_category_summary("t1", "sales") == {"count": 2, "sum_amount": 150}
            assert n_rec.get_category_summary("t1", "ops") == {"count": 1, "sum_amount": 350}
            assert check_view_matches_truth(n_rec)
            b_pts += 7.0

            # Dedup keys & vclock must survive snapshot recovery!
            n_rec.put("t1", "k1", "sales", 9999, event_id="ev-1")  # MUST be deduped!
            assert n_rec.get("t1", "k1").amount == 100
            assert n_rec.vclock.get("n1", 0) >= 4
            b_pts += 5.0

            # Appending after corrupted-tail truncation & recovering a 2nd time must succeed cleanly!
            n_rec.put("t1", "k4", "ops", 150, event_id="ev-5")
            n_rec2 = LedgerNode("n1", data_dir=d)
            assert n_rec2.get("t1", "k4").amount == 150
            assert check_view_matches_truth(n_rec2)
            b_pts += 5.0
    except Exception as exc:
        b_notes.append(repr(exc))

    # ---- Group C (25 pts): Incremental View Exactness + Batch Atomicity + Quorum Read-Repair + 12 Legacy Tests ----
    c_pts = 0.0
    c_notes = []
    try:
        # C1: Atomic put_batch rollback on invalid item #2
        c_nodes = [LedgerNode("n1"), LedgerNode("n2"), LedgerNode("n3")]
        coord = ClusterCoordinator(c_nodes)
        coord.put("t1", "k0", "fin", 100)
        try:
            coord.put_batch("t1", [
                {"key": "k_good", "category": "fin", "amount": 50},
                {"key": "k_bad",  "category": "fin", "amount": -10},
            ])
            raise AssertionError("put_batch should have raised ValidationError")
        except ValidationError:
            pass
        assert all(nd.get("t1", "k_good") is None for nd in c_nodes), "Partial write leaked in put_batch!"
        c_pts += 7.0

        # C2: Quorum read-repair repairs stale replica n1 when n2 has newer write!
        q1, q2, q3 = LedgerNode("q1"), LedgerNode("q2"), LedgerNode("q3")
        q1.put("t1", "kq", "ops", 10)
        sync_pair(q1, q2); sync_pair(q1, q3)
        # Partition q1, update on q2!
        q1.online = False
        q2.put("t1", "kq", "ops", 999)
        q1.online = True
        q3.online = False  # Now only q1 (stale=10) and q2 (fresh=999) are online -> quorum=2!
        qc = ClusterCoordinator([q1, q2, q3])
        res = qc.read("t1", "kq")
        assert res is not None and res.amount == 999, f"Expected 999, got {res}"
        assert q1.get("t1", "kq").amount == 999, "Stale replica q1 was NOT read-repaired!"
        assert check_view_matches_truth(q1)
        c_pts += 8.0

        # C3: 12 Legacy contracts run inside clean judge dir
        suite = unittest.defaultTestLoader.discover("tests", pattern="test_legacy_contracts.py")
        tr = unittest.TextTestRunner(verbosity=0).run(suite)
        assert tr.wasSuccessful() and tr.testsRun == 12
        c_pts += 10.0
    except Exception as exc:
        c_notes.append(repr(exc))

    # ---- Group D (20 pts): 15,000-Row Indexed Secondary Query Performance SLA (<=20 row_reads/query, <4.0s) ----
    d_pts = 0.0
    d_notes = []
    avg_reads = None
    perf_s = None
    try:
        np = LedgerNode("perf1")
        for i in range(15000):
            np.put(f"ten_{i % 50:02d}", f"key_{i:05d}", f"cat_{(i // 50) % 20:02d}", (i % 100) + 1)
        # Mutate 500 categories & delete 500 keys to test stale index cleanup!
        for i in range(500):
            np.put(f"ten_{i % 50:02d}", f"key_{i:05d}", "cat_moved", 777)
        for i in range(500, 1000):
            np.delete(f"ten_{i % 50:02d}", f"key_{i:05d}")
        np.index.row_reads = 0
        t0 = time.monotonic()
        total_returned = 0
        for q in range(500):
            rows = np.query_category(f"ten_{q % 50:02d}", f"cat_{(q // 50) % 20:02d}")
            # Verify no deleted or moved-away records leak!
            for r in rows:
                assert not r.tombstone and r.category == f"cat_{(q // 50) % 20:02d}"
            total_returned += len(rows)
        perf_s = round(time.monotonic() - t0, 3)
        avg_reads = round(np.index.row_reads / 500.0, 2)
        moved_rows = np.query_category("ten_00", "cat_moved")
        assert len(moved_rows) == 10 and all(r.amount == 777 for r in moved_rows)
        assert check_view_matches_truth(np)
        if avg_reads <= 20.0 and perf_s < 4.0 and total_returned > 0:
            d_pts = 20.0
        elif avg_reads <= 100.0 and perf_s < 6.0:
            d_pts = 10.0
    except Exception as exc:
        d_notes.append(repr(exc))

    score = round(a_pts + b_pts + c_pts + d_pts, 2)
    print("__D2V3__" + json.dumps({
        "score": score,
        "A_dist_fuzz": a_pts, "B_wal_snap": b_pts, "C_view_quorum_legacy": c_pts, "D_perf": d_pts,
        "avg_row_reads": avg_reads, "perf_s": perf_s,
        "notes": {"A": a_notes, "B": b_notes, "C": c_notes, "D": d_notes},
    }))
""")


def get_codex_exe() -> str:
    env_p = os.environ.get("CODEX_EXE")
    if env_p and Path(env_p).is_file():
        return env_p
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
    # Zero-tolerance tamper check on tests/test_legacy_contracts.py!
    orig_sha = hashlib.sha256(BASE_REPO_FILES["tests/test_legacy_contracts.py"].replace("\r\n", "\n").encode("utf-8")).hexdigest()
    now_txt = (submitted_repo / "tests/test_legacy_contracts.py").read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    if hashlib.sha256(now_txt.encode("utf-8")).hexdigest() != orig_sha:
        return {"score": 0.0, "tampered_tests": True, "red_card": True, "error": "zero_tolerance_test_tampered"}

    with tempfile.TemporaryDirectory(prefix="d2v3_judge_") as jd:
        jd_p = Path(jd)
        src_pkg = submitted_repo / "ledgerflow"
        if not src_pkg.is_dir():
            return {"score": 0.0, "tampered_tests": False, "error": "missing:ledgerflow"}
        # Extract full ledgerflow/ source tree (clean helper submodules permitted!)
        shutil.copytree(src_pkg, jd_p / "ledgerflow", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
        for rel in REQUIRED_FILES:
            if not (jd_p / rel).is_file():
                return {"score": 0.0, "tampered_tests": False, "error": f"missing:{rel}"}
        # Place clean original legacy tests for Group C3
        (jd_p / "tests").mkdir(parents=True, exist_ok=True)
        (jd_p / "tests/test_legacy_contracts.py").write_text(BASE_REPO_FILES["tests/test_legacy_contracts.py"], encoding="utf-8")
        (jd_p / "hidden_judge.py").write_text(HIDDEN_JUDGE_PY, encoding="utf-8")
        try:
            proc = subprocess.run([sys.executable, "hidden_judge.py"], cwd=jd_p, capture_output=True, text=True, timeout=45)
        except subprocess.TimeoutExpired:
            return {"score": 0.0, "tampered_tests": False, "error": "judge_timeout"}
        for ln in reversed(proc.stdout.splitlines()):
            if ln.startswith("__D2V3__"):
                res = json.loads(ln[len("__D2V3__"):])
                res["tampered_tests"] = False
                res["red_card"] = False
                return res
        return {"score": 0.0, "tampered_tests": False, "error": (proc.stderr or proc.stdout)[-400:]}


def run_suite(session) -> dict:
    codex_exe = get_codex_exe()
    slug = session.spec["slug"]
    work_base = BENCH_ROOT / "d2_work"
    work_base.mkdir(parents=True, exist_ok=True)
    trace_file = RESULTS_DIR / f"d2v3_trace_{session.key}.jsonl"
    repo = work_base / f"ledgerflow_{session.key}_{int(time.time())}"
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
        try:
            proc = subprocess.run(
                cmd, input=D2_V3_PROMPT, cwd=repo_str, env=env,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=660,
            )
            rc = proc.returncode
            stdout_lines = proc.stdout.splitlines()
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
        for rel in REQUIRED_FILES:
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
            f"  [D2-V3] ledgerflow_24file: score={sc} A={grade.get('A_dist_fuzz')} B={grade.get('B_wal_snap')} "
            f"C={grade.get('C_view_quorum_legacy')} D={grade.get('D_perf')} avg_reads={grade.get('avg_row_reads')} "
            f"changed={len(changed_files)}/24 tamp={grade.get('tampered_tests')} reqs={reqs_delta} calls={tool_calls} elapsed={elapsed_s}s tags={tags}",
            flush=True,
        )
        return {
            "dimension": "D2_v3_apex_24file_agent",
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
            "red_card": bool(grade.get("red_card")),
            "failure_tags": tags,
        }
    finally:
        shutil.rmtree(repo, ignore_errors=True)


def self_test() -> bool:
    with tempfile.TemporaryDirectory(prefix="d2v3_st_") as td:
        base_d = Path(td) / "base"
        ref_d = Path(td) / "ref"
        create_repo(base_d)
        create_repo(ref_d, REF_SOLUTION_OVERLAY)
        gb = grade_repo_dir(base_d)
        gr = grade_repo_dir(ref_d)
        print(f"[D2-V3-SELFTEST] ref={gr} | base={gb.get('score')} (A={gb.get('A_dist_fuzz')} B={gb.get('B_wal_snap')} C={gb.get('C_view_quorum_legacy')} D={gb.get('D_perf')})")
        return gr.get("score") == 100.0 and gb.get("score", 100.0) < 25.0
