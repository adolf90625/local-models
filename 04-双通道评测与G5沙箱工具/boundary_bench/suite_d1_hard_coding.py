"""D1: Hard Algorithmic, Concurrency/Re-entrancy & Transactional State-Machine Stress Suite.
Each task uses tiered objective grading: Tier 1 Basic (20) + Tier 2 Edge/Cross (35) + Tier 3 1000-trial Differential Fuzz (45) = 100.
Includes built-in reference oracles so --self-test verifies 100/100 before any GPU run."""
from __future__ import annotations

import heapq
import json
import random
import struct
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

from common import extract_code

# ---------------------------------------------------------------------------
# Task 1: Incremental Binary Protocol Frame Decoder (VarInt, Endian, RLE, CRC16, Backpressure, Fragmentation)
# ---------------------------------------------------------------------------

D1_1_PROMPT = """请用 Python 3 编写一个增量流式二进制帧解码器类 `FrameDecoder`，只输出一个完整可执行的 ```python 代码块（仅使用标准库）。

### 精确协议规范
1. 构造函数：`FrameDecoder(max_buffer: int = 8192)`
2. 帧格式（连续字节流，中间可能夹杂任意垃圾字节或伪魔数）：
   - `magic`: 2 字节固定头 `b'\\x5a\\xa5'`
   - `length`: 无符号 LEB128 VarInt，表示 `raw_payload` 的字节长度。
     - 合法编码最多占 4 字节，且解码值必须在 `0 <= length <= 4096` 范围内，且必须为最短（canonical）编码（即若字节数 > 1，最后一字节不可为 `0x00`）。
     - 若 VarInt 非法（超过 4 字节、超过 4096、或非 canonical 编码），视为假帧头：**仅丢弃当前 `magic` 的首字节 `0x5a`，从 `start + 1` 重新搜索下一个魔数**。
   - `flags`: 1 字节：
     - `bit 0 (0x01)`: `is_rle` — 若为 1，表示 `raw_payload` 为简化 RLE 编码：`[count:1B, byte:1B]` 成对出现（`count` 必须在 `1..255`，且 `len(raw_payload)` 必须为偶数；若奇数或 `count == 0`，视为非法帧，仅丢弃当前 `magic` 首字节从 `start + 1` 重同步）。解压后字节长度不得超过 `16384`，否则同样视为非法帧重同步。
     - `bit 1 (0x02)`: `big_endian_seq` — 若为 0，`seq` 为 4 字节小端无符号整数；若为 1，`seq` 为 4 字节大端无符号整数。
     - `bits 2..7` 必须为 0；若任意保留位非 0，视为非法帧，从 `start + 1` 重同步。
   - `seq`: 4 字节无符号整数（字节序由 `flags & 0x02` 决定）。
   - `raw_payload`: `length` 字节。
   - `crc`: 2 字节**大端**无符号整数，为 **CRC-16/CCITT-FALSE**（多项式 `0x1021`，初值 `0xFFFF`，无反射，无最终异或），校验范围为 `bytes([flags]) + seq_bytes + raw_payload`。
     - 若 CRC 校验失败，同样视为假帧头：**仅丢弃当前 `magic` 的首字节 `0x5a`，从 `start + 1` 重新同步**（注意垃圾内部可能嵌有真正的 `0x5a 0xa5` 帧！）。
3. 方法：`feed(chunk: bytes) -> list[dict]`
   - 将 `chunk` 追加到内部缓冲并尽可能解出全部完整合法帧，每帧返回 `{"seq": int, "flags": int, "payload": bytes}`（其中 `payload` 为 RLE 解压后的最终字节）。
   - **随机分片等价性**：把同一字节流按任意长度切分多次调用 `feed`，拼接得到的帧列表必须与一次性 `feed` 完全一致。
   - **背压保护（`max_buffer`）**：每次处理完所有可解帧后，若剩余未完整缓冲长度超过 `max_buffer`，从头部丢弃多余字节使缓冲长度不超过 `max_buffer`；若找不到魔数且缓冲只剩垃圾，也必须保留末尾单个 `0x5a`（防止跨 chunk 魔数被截断）。
"""

D1_1_REF = textwrap.dedent('''
def _crc16_ccitt_false(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= (b << 8)
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc

class FrameDecoder:
    def __init__(self, max_buffer: int = 8192):
        self.max_buffer = max_buffer
        self._buf = bytearray()

    def feed(self, chunk: bytes) -> list[dict]:
        if chunk:
            self._buf.extend(chunk)
        out = []
        buf = self._buf
        pos = 0
        n = len(buf)
        while pos < n:
            idx = buf.find(b"\\x5a\\xa5", pos)
            if idx == -1:
                # Keep trailing 0x5a if present
                if n > 0 and buf[-1] == 0x5A:
                    del buf[:-1]
                else:
                    buf.clear()
                return out
            pos = idx
            # Parse VarInt at pos + 2
            p = pos + 2
            val = 0
            shift = 0
            ok_var = False
            bad_var = False
            vlen = 0
            while p < n and vlen < 4:
                b = buf[p]
                p += 1
                vlen += 1
                val |= (b & 0x7F) << shift
                if (b & 0x80) == 0:
                    if vlen > 1 and b == 0:
                        bad_var = True
                    elif val > 4096:
                        bad_var = True
                    else:
                        ok_var = True
                    break
                shift += 7
            if not ok_var and not bad_var:
                if vlen == 4:
                    bad_var = True
                else:
                    break  # need more bytes
            if bad_var:
                pos += 1
                continue
            # Need flags(1) + seq(4) + payload(val) + crc(2)
            need_end = p + 1 + 4 + val + 2
            if need_end > n:
                # Check early flags validity if flags byte is available? No, wait for full frame OR reject bad flags early
                if p < n and (buf[p] & ~0x03) != 0:
                    pos += 1
                    continue
                break
            flags = buf[p]
            if (flags & ~0x03) != 0:
                pos += 1
                continue
            seq_bytes = bytes(buf[p + 1 : p + 5])
            raw_payload = bytes(buf[p + 5 : p + 5 + val])
            crc_got = (buf[p + 5 + val] << 8) | buf[p + 6 + val]
            crc_exp = _crc16_ccitt_false(bytes([flags]) + seq_bytes + raw_payload)
            if crc_got != crc_exp:
                pos += 1
                continue
            if flags & 0x01:
                if len(raw_payload) % 2 != 0:
                    pos += 1
                    continue
                dec = bytearray()
                bad_rle = False
                for i in range(0, len(raw_payload), 2):
                    cnt = raw_payload[i]
                    ch = raw_payload[i + 1]
                    if cnt == 0 or len(dec) + cnt > 16384:
                        bad_rle = True
                        break
                    dec.extend([ch] * cnt)
                if bad_rle:
                    pos += 1
                    continue
                payload = bytes(dec)
            else:
                payload = raw_payload
            seq = int.from_bytes(seq_bytes, "big" if (flags & 0x02) else "little")
            out.append({"seq": seq, "flags": flags, "payload": payload})
            pos = need_end

        if pos > 0:
            del buf[:pos]
        if len(buf) > self.max_buffer:
            del buf[: len(buf) - self.max_buffer]
        return out
''')

D1_1_HARNESS = textwrap.dedent('''
import json, random, sys

def _crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= (b << 8)
        for _ in range(8):
            crc = (((crc << 1) ^ 0x1021) & 0xFFFF) if (crc & 0x8000) else ((crc << 1) & 0xFFFF)
    return crc

def _enc_varint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)

def make_frame(seq: int, payload: bytes, rle: bool = False, big_endian: bool = False) -> bytes:
    flags = (1 if rle else 0) | (2 if big_endian else 0)
    raw = payload
    if rle:
        enc = bytearray()
        i = 0
        while i < len(payload):
            j = i + 1
            while j < len(payload) and payload[j] == payload[i] and (j - i) < 255:
                j += 1
            enc.extend([j - i, payload[i]])
            i = j
        raw = bytes(enc)
    seq_b = seq.to_bytes(4, "big" if big_endian else "little")
    crc = _crc16(bytes([flags]) + seq_b + raw)
    return b"\\x5a\\xa5" + _enc_varint(len(raw)) + bytes([flags]) + seq_b + raw + crc.to_bytes(2, "big")

def run_tests(cand_ns):
    FD = cand_ns["FrameDecoder"]
    t1_pass = t1_tot = 0
    t2_pass = t2_tot = 0
    t3_pass = t3_tot = 0

    # Tier 1: Basic (20)
    basics = [
        (1, b"hello", False, False),
        (0, b"", False, False),
        (0x12345678, b"A" * 300, False, True),
        (42, b"X" * 20 + b"Y" * 5, True, False),
        (99, bytes(range(256)), False, True),
    ]
    for seq, pl, rle, be in basics:
        t1_tot += 1
        d = FD()
        got = d.feed(make_frame(seq, pl, rle, be))
        flags = (1 if rle else 0) | (2 if be else 0)
        if got == [{"seq": seq, "flags": flags, "payload": pl}]:
            t1_pass += 1

    # Tier 2: Edge / Corrupt / Embedded Magic / Non-canonical VarInt / Bad RLE / Backpressure (35)
    # 2.1 Embedded real frame inside fake magic payload (CRC fail on outer fake magic)
    t2_tot += 1
    inner = make_frame(7, b"real", False, False)
    fake_outer = b"\\x5a\\xa5\\x05\\x00" + inner
    d = FD()
    if d.feed(fake_outer) == [{"seq": 7, "flags": 0, "payload": b"real"}]:
        t2_pass += 1

    # 2.2 Non-canonical VarInt (0x81 0x00) followed by valid frame
    t2_tot += 1
    bad_vi = b"\\x5a\\xa5\\x81\\x00" + make_frame(8, b"ok", False, True)
    if FD().feed(bad_vi) == [{"seq": 8, "flags": 2, "payload": b"ok"}]:
        t2_pass += 1

    # 2.3 Length > 4096 VarInt followed by valid frame
    t2_tot += 1
    big_vi = b"\\x5a\\xa5" + _enc_varint(5000) + make_frame(9, b"fit", False, False)
    if FD().feed(big_vi) == [{"seq": 9, "flags": 0, "payload": b"fit"}]:
        t2_pass += 1

    # 2.4 Reserved flag bits nonzero followed by valid frame
    t2_tot += 1
    bad_fl = b"\\x5a\\xa5\\x01\\x04\\x00\\x00\\x00\\x00\\x41\\x00\\x00" + make_frame(10, b"z", False, False)
    if FD().feed(bad_fl) == [{"seq": 10, "flags": 0, "payload": b"z"}]:
        t2_pass += 1

    # 2.5 Bad RLE (count == 0 or odd length) with valid CRC must be rejected & resync
    t2_tot += 1
    bad_rle_raw = b"\\x00\\x41"
    seq_b = (11).to_bytes(4, "little")
    bad_rle_crc = _crc16(b"\\x01" + seq_b + bad_rle_raw)
    bad_rle_frame = b"\\x5a\\xa5\\x02\\x01" + seq_b + bad_rle_raw + bad_rle_crc.to_bytes(2, "big")
    if FD().feed(bad_rle_frame + make_frame(12, b"good", True, True)) == [{"seq": 12, "flags": 3, "payload": b"good"}]:
        t2_pass += 1

    # 2.6 Cross-chunk split right between 0x5a and 0xa5 after garbage
    t2_tot += 1
    f13 = make_frame(13, b"splitmagic", False, False)
    d = FD(max_buffer=64)
    r1 = d.feed(b"\\x00" * 100 + b"\\x5a")
    r2 = d.feed(f13[1:])
    if r1 == [] and r2 == [{"seq": 13, "flags": 0, "payload": b"splitmagic"}]:
        t2_pass += 1

    # 2.7 RLE decompression exceeding 16384 bytes must be rejected
    t2_tot += 1
    huge_rle_raw = bytes([255, 65]) * 65  # 16575 > 16384
    seq_b = (14).to_bytes(4, "little")
    huge_crc = _crc16(b"\\x01" + seq_b + huge_rle_raw)
    huge_frame = b"\\x5a\\xa5" + _enc_varint(len(huge_rle_raw)) + b"\\x01" + seq_b + huge_rle_raw + huge_crc.to_bytes(2, "big")
    if FD().feed(huge_frame + make_frame(15, b"after", False, False)) == [{"seq": 15, "flags": 0, "payload": b"after"}]:
        t2_pass += 1

    # Tier 3: 1000 randomized chunk-fragmentation differential fuzz trials (45)
    rng = random.Random(20261225)
    for trial in range(1000):
        t3_tot += 1
        stream = bytearray()
        expected = []
        n_frames = rng.randint(1, 5)
        for k in range(n_frames):
            if rng.random() < 0.6:
                # random garbage with single 0x5a/0xa5 bytes (avoiding accidental unclosed valid-length magic at EOF)
                g = bytes(rng.choice([0x5A, 0xA5, 0x00, 0xFF, rng.randint(0, 255)]) for _ in range(rng.randint(1, 18)))
                g = g.replace(b"\\x5a\\xa5", b"\\x5a\\x00")
                stream.extend(g)
            seq = rng.randint(0, 0xFFFFFFFF)
            rle = rng.random() < 0.4
            be = rng.random() < 0.5
            if rle:
                pl = b"".join(bytes([rng.randint(0, 255)]) * rng.randint(1, 15) for _ in range(rng.randint(0, 12)))
            else:
                pl = bytes(rng.randint(0, 255) for _ in range(rng.randint(0, 180)))
            fr = make_frame(seq, pl, rle, be)
            if rng.random() < 0.2:
                # corrupt a CRC byte (not VarInt length, which legitimately waits for more bytes in streaming mode)
                idx = rng.randint(len(fr) - 2, len(fr) - 1)
                cor = bytearray(fr)
                cor[idx] ^= 0x01
                stream.extend(cor)
            else:
                stream.extend(fr)
                expected.append({"seq": seq, "flags": (1 if rle else 0) | (2 if be else 0), "payload": pl})
        full = bytes(stream)
        d_full = FD()
        got_full = d_full.feed(full)
        d_frag = FD()
        got_frag = []
        p = 0
        while p < len(full):
            step = rng.randint(1, 17)
            got_frag.extend(d_frag.feed(full[p : p + step]))
            p += step
        if got_full == expected and got_frag == expected:
            t3_pass += 1

    score = round(20.0 * t1_pass / t1_tot + 35.0 * t2_pass / t2_tot + 45.0 * t3_pass / t3_tot, 2)
    return {"score": score, "t1": f"{t1_pass}/{t1_tot}", "t2": f"{t2_pass}/{t2_tot}", "t3": f"{t3_pass}/{t3_tot}"}
''')

# ---------------------------------------------------------------------------
# Task 2: Virtual-Clock Re-entrant Event Scheduler
# ---------------------------------------------------------------------------

D1_2_PROMPT = """请用 Python 3 编写一个虚拟时钟可重入事件调度器类 `VirtualScheduler`，只输出一个完整可执行的 ```python 代码块（仅使用标准库）。

### 精确规范
1. 初始状态：`now: int = 0`（属性或字段可读）。
2. `schedule_at(time_ms: int, priority: int, callback, tag: str = "") -> int`
   - 若 `time_ms < self.now`，抛出 `ValueError`。
   - 返回全局递增的正整数 `task_id`（从 1 开始，绝不复用）。
3. `schedule_periodic(start_ms: int, interval_ms: int, priority: int, callback, tag: str = "", max_runs: int | None = None) -> int`
   - 若 `start_ms < self.now` 或 `interval_ms <= 0`，抛出 `ValueError`。
   - 若 `max_runs is not None and max_runs <= 0`，抛出 `ValueError`。
   - 周期任务采用**固定节拍**（第 k 次触发时刻为 `start_ms + (k - 1) * interval_ms`），共享同一个 `task_id`。
   - 每次触发后，若该任务未被取消且未达 `max_runs`，立即安排下一次触发（其同刻插入序号为重排时的新递增序号）。
4. `cancel(task_id: int) -> bool`
   - 若 `task_id` 当前存在且处于待执行/活跃状态，将其标记取消并返回 `True`；若不存在或已完成或已取消，返回 `False`。
   - **关键**：如果一个周期任务在自身回调执行过程中调用 `cancel(self_id)`，返回 `True` 且**不再安排下一次触发**！
   - 如果一个非周期任务正在执行自身回调时调用 `cancel(self_id)`，因为本次已开始执行且无后续触发，应返回 `False`。
5. `run_until(end_ms: int) -> list[tuple[int, int, str]]`
   - 若 `end_ms < self.now`，抛出 `ValueError`。
   - 按 `(trigger_time, priority, seq)` 升序依次执行所有 `trigger_time <= end_ms` 的未取消任务（`priority` 数值越小越优先；同 `trigger_time` 同 `priority` 按调度/重排顺序 FIFO 执行）。
   - 执行每个回调前将 `self.now = trigger_time`，记录 `(trigger_time, task_id, tag)`，再调用 `callback(self, task_id)`。
   - 回调内部可重入调用 `schedule_at(self.now, ...)`、`schedule_periodic(self.now, ...)`、`cancel(...)`，新调度的 `trigger_time <= end_ms` 任务必须在本次 `run_until` 内按序执行。
   - 所有 `<= end_ms` 任务执行完毕后，将 `self.now = end_ms` 并返回本次 `run_until` 触发的事件列表。
"""

D1_2_REF = textwrap.dedent('''
import heapq

class VirtualScheduler:
    def __init__(self):
        self.now = 0
        self._next_id = 1
        self._seq = 0
        self._heap = []
        self._active = {}  # task_id -> dict

    def schedule_at(self, time_ms: int, priority: int, callback, tag: str = "") -> int:
        if time_ms < self.now:
            raise ValueError("time in past")
        tid = self._next_id
        self._next_id += 1
        self._seq += 1
        meta = {"kind": "once", "priority": priority, "cb": callback, "tag": tag, "cancelled": False}
        self._active[tid] = meta
        heapq.heappush(self._heap, (time_ms, priority, self._seq, tid))
        return tid

    def schedule_periodic(self, start_ms: int, interval_ms: int, priority: int, callback, tag: str = "", max_runs=None) -> int:
        if start_ms < self.now or interval_ms <= 0:
            raise ValueError("invalid periodic args")
        if max_runs is not None and max_runs <= 0:
            raise ValueError("invalid max_runs")
        tid = self._next_id
        self._next_id += 1
        self._seq += 1
        meta = {
            "kind": "periodic",
            "interval": interval_ms,
            "priority": priority,
            "cb": callback,
            "tag": tag,
            "remaining": max_runs,
            "cancelled": False,
        }
        self._active[tid] = meta
        heapq.heappush(self._heap, (start_ms, priority, self._seq, tid))
        return tid

    def cancel(self, task_id: int) -> bool:
        meta = self._active.get(task_id)
        if not meta or meta["cancelled"]:
            return False
        meta["cancelled"] = True
        return True

    def run_until(self, end_ms: int) -> list[tuple[int, int, str]]:
        if end_ms < self.now:
            raise ValueError("end_ms in past")
        events = []
        while self._heap and self._heap[0][0] <= end_ms:
            t, prio, _, tid = heapq.heappop(self._heap)
            meta = self._active.get(tid)
            if not meta or meta["cancelled"]:
                continue
            self.now = t
            if meta["kind"] == "once":
                del self._active[tid]
                events.append((t, tid, meta["tag"]))
                meta["cb"](self, tid)
            else:
                if meta["remaining"] is not None:
                    meta["remaining"] -= 1
                    if meta["remaining"] == 0:
                        del self._active[tid]
                events.append((t, tid, meta["tag"]))
                meta["cb"](self, tid)
                if tid in self._active and not meta["cancelled"]:
                    self._seq += 1
                    heapq.heappush(self._heap, (t + meta["interval"], prio, self._seq, tid))
                elif tid in self._active and meta["cancelled"]:
                    del self._active[tid]
        self.now = end_ms
        return events
''')

D1_2_HARNESS = textwrap.dedent('''
import heapq, random

class _RefSched:
    def __init__(self):
        self.now = 0
        self._nid = 1
        self._seq = 0
        self._h = []
        self._act = {}
    def schedule_at(self, time_ms, priority, cb, tag=""):
        if time_ms < self.now: raise ValueError()
        tid = self._nid; self._nid += 1; self._seq += 1
        self._act[tid] = {"k": "o", "p": priority, "cb": cb, "tag": tag, "c": False}
        heapq.heappush(self._h, (time_ms, priority, self._seq, tid))
        return tid
    def schedule_periodic(self, start_ms, interval_ms, priority, cb, tag="", max_runs=None):
        if start_ms < self.now or interval_ms <= 0 or (max_runs is not None and max_runs <= 0): raise ValueError()
        tid = self._nid; self._nid += 1; self._seq += 1
        self._act[tid] = {"k": "p", "iv": interval_ms, "p": priority, "cb": cb, "tag": tag, "rem": max_runs, "c": False}
        heapq.heappush(self._h, (start_ms, priority, self._seq, tid))
        return tid
    def cancel(self, tid):
        m = self._act.get(tid)
        if not m or m["c"]: return False
        m["c"] = True
        return True
    def run_until(self, end_ms):
        if end_ms < self.now: raise ValueError()
        ev = []
        while self._h and self._h[0][0] <= end_ms:
            t, p, _, tid = heapq.heappop(self._h)
            m = self._act.get(tid)
            if not m or m["c"]: continue
            self.now = t
            if m["k"] == "o":
                del self._act[tid]
                ev.append((t, tid, m["tag"]))
                m["cb"](self, tid)
            else:
                if m["rem"] is not None:
                    m["rem"] -= 1
                    if m["rem"] == 0: del self._act[tid]
                ev.append((t, tid, m["tag"]))
                m["cb"](self, tid)
                if tid in self._act and not m["c"]:
                    self._seq += 1
                    heapq.heappush(self._h, (t + m["iv"], p, self._seq, tid))
                elif tid in self._act:
                    del self._act[tid]
        self.now = end_ms
        return ev

def run_tests(cand_ns):
    VS = cand_ns["VirtualScheduler"]
    t1_p = t1_t = t2_p = t2_t = t3_p = t3_t = 0

    # Tier 1: Basic ordering, periodic max_runs, validation (20)
    t1_t += 1
    s = VS()
    s.schedule_at(10, 2, lambda sc, i: None, "b")
    s.schedule_at(10, 1, lambda sc, i: None, "a")
    s.schedule_at(10, 2, lambda sc, i: None, "c")
    s.schedule_at(5, 9, lambda sc, i: None, "early")
    ev = s.run_until(15)
    if [x[2] for x in ev] == ["early", "a", "b", "c"] and s.now == 15:
        t1_p += 1

    t1_t += 1
    s = VS()
    s.schedule_periodic(2, 3, 1, lambda sc, i: None, "p", max_runs=3)
    ev = s.run_until(20)
    if [(x[0], x[2]) for x in ev] == [(2, "p"), (5, "p"), (8, "p")]:
        t1_p += 1

    t1_t += 1
    s = VS()
    s.run_until(10)
    errs = 0
    for fn in (lambda: s.schedule_at(9, 0, lambda a, b: None), lambda: s.schedule_periodic(10, 0, 0, lambda a, b: None), lambda: s.schedule_periodic(10, 5, 0, lambda a, b: None, max_runs=0), lambda: s.run_until(9)):
        try: fn()
        except ValueError: errs += 1
    if errs == 4:
        t1_p += 1

    # Tier 2: Re-entrancy, self-cancel periodic vs once, cancel same-tick peer (35)
    # 2.1 Same-tick re-entrant higher priority before lower priority pending
    t2_t += 1
    s = VS()
    def cb_spawn(sc, tid):
        sc.schedule_at(sc.now, 0, lambda a, b: None, "urgent")
        sc.schedule_at(sc.now, 5, lambda a, b: None, "late")
    s.schedule_at(10, 1, cb_spawn, "root")
    s.schedule_at(10, 2, lambda a, b: None, "mid")
    if [x[2] for x in s.run_until(10)] == ["root", "urgent", "mid", "late"]:
        t2_p += 1

    # 2.2 Periodic self-cancel on 2nd run returns True & stops; once self-cancel returns False
    t2_t += 1
    s = VS()
    res_flags = []
    cnt = [0]
    def p_cb(sc, tid):
        cnt[0] += 1
        if cnt[0] == 2:
            res_flags.append(sc.cancel(tid))
            res_flags.append(sc.cancel(tid))
    s.schedule_periodic(1, 2, 1, p_cb, "per")
    s.schedule_at(1, 2, lambda sc, tid: res_flags.append(sc.cancel(tid)), "once")
    ev = s.run_until(20)
    if [(x[0], x[2]) for x in ev] == [(1, "per"), (1, "once"), (3, "per")] and res_flags == [False, True, False]:
        t2_p += 1

    # 2.3 Periodic final max_runs run self-cancel returns False (already no future run)
    t2_t += 1
    s = VS()
    last_ret = []
    s.schedule_periodic(5, 5, 1, lambda sc, tid: last_ret.append(sc.cancel(tid)), "one_shot_per", max_runs=1)
    ev = s.run_until(20)
    if len(ev) == 1 and last_ret == [False]:
        t2_p += 1

    # 2.4 Cancel peer scheduled at exact same tick
    t2_t += 1
    s = VS()
    victim = [None]
    s.schedule_at(5, 0, lambda sc, tid: sc.cancel(victim[0]), "killer")
    victim[0] = s.schedule_at(5, 1, lambda sc, tid: None, "victim")
    if [x[2] for x in s.run_until(10)] == ["killer"]:
        t2_p += 1

    # Tier 3: 1000 randomized differential fuzz trials vs _RefSched (45)
    for seed in range(1000):
        t3_t += 1
        def run_sim(Cls):
            rng = random.Random(seed + 9000)
            sc = Cls()
            ids = []
            cancel_rets = []
            def make_cb(depth):
                def cb(sch, tid):
                    act = rng.random()
                    if depth < 2 and act < 0.35:
                        dt = rng.choice([0, 0, 1, 3, 5])
                        pr = rng.randint(0, 3)
                        nid = sch.schedule_at(sch.now + dt, pr, make_cb(depth + 1), f"s{depth}_{pr}")
                        ids.append(nid)
                    elif act < 0.65 and ids:
                        target = rng.choice(ids)
                        cancel_rets.append((sch.now, target, sch.cancel(target)))
                return cb
            for k in range(rng.randint(3, 8)):
                if rng.random() < 0.4:
                    ids.append(sc.schedule_periodic(rng.randint(0, 8), rng.randint(1, 5), rng.randint(0, 3), make_cb(0), f"p{k}", max_runs=rng.choice([None, 2, 3, 4])))
                else:
                    ids.append(sc.schedule_at(rng.randint(0, 15), rng.randint(0, 3), make_cb(0), f"o{k}"))
            out = []
            for end in (5, 12, 22):
                out.extend(sc.run_until(end))
            return out, cancel_rets, sc.now

        if run_sim(VS) == run_sim(_RefSched):
            t3_p += 1

    score = round(20.0 * t1_p / t1_t + 35.0 * t2_p / t2_t + 45.0 * t3_p / t3_t, 2)
    return {"score": score, "t1": f"{t1_p}/{t1_t}", "t2": f"{t2_p}/{t2_t}", "t3": f"{t3_p}/{t3_t}"}
''')

# ---------------------------------------------------------------------------
# Task 3: Persistent Versioned Transactional Interval Store
# ---------------------------------------------------------------------------

D1_3_PROMPT = """请用 Python 3 编写一个支持多版本分支与嵌套事务回滚的区间存储类 `VersionedIntervalStore`，只输出一个完整可执行的 ```python 代码块（仅使用标准库）。

### 精确规范
1. `VersionedIntervalStore(size: int)`：维护长度为 `size`（下标 `0..size-1`）、初始全为 `0` 的整数数组。
2. 区间操作（闭区间 `0 <= l <= r < size`，越界或 `l > r` 抛 `IndexError`）：
   - `add_range(l: int, r: int, delta: int) -> None`：对 `[l, r]` 内每个元素加 `delta`。
   - `assign_range(l: int, r: int, val: int) -> None`：将 `[l, r]` 内每个元素设为 `val`。
   - `query_sum(l: int, r: int) -> int`：返回 `[l, r]` 元素和。
   - `query_max(l: int, r: int) -> int`：返回 `[l, r]` 元素最大值。
3. 持久化快照与分支：
   - `snapshot() -> int`：将当前数组状态保存为不可变快照，返回全局递增整数 `ver_id`（从 1 开始，绝不复用）。后续任何修改绝不能污染已保存的快照。
   - `branch_from(ver_id: int) -> None`：将当前工作数组切换为快照 `ver_id` 的独立副本；若 `ver_id` 不存在或已被回滚失效，抛 `KeyError`。
4. 任意深度的嵌套事务：
   - `begin_tx() -> None`：开启一层新事务。
   - `commit_tx() -> None`：提交最内层事务（若无打开事务，抛 `RuntimeError`）。
   - `rollback_tx() -> None`：回滚最内层事务（若无打开事务，抛 `RuntimeError`）：
     - 恢复数组状态到该层 `begin_tx()` 时的状态（包括撤销该事务内发生的 `add_range`、`assign_range` 与 `branch_from`）；
     - **关键**：在该被回滚事务（或其已提交的内层子事务）期间通过 `snapshot()` 创建的快照 `ver_id` 必须**全部失效**（后续 `branch_from(ver_id)` 必须抛 `KeyError`），但外层事务或事务前已创建的快照不受影响，且递增的 `ver_id` 编号不回退。
5. 性能要求：需能在 `size=20000` 上 2 秒内完成 `20000` 次随机区间修改/查询（请使用高效数据结构或懒标记线段树/分块/写时复制，不要用 O(N) 暴力循环做单次区间修改查询导致超时）。
"""

D1_3_REF = textwrap.dedent('''
class _BlockTree:
    """Copy-on-write sqrt-block structure: O(sqrt(N)) add/assign/sum/max and O(sqrt(N)) snapshot clone."""
    __slots__ = ("n", "bs", "blocks", "lazy_set", "lazy_add", "bsum", "bmax")

    def __init__(self, n: int):
        self.n = n
        bs = max(1, int(n ** 0.5))
        self.bs = bs
        nb = (n + bs - 1) // bs
        self.blocks = [[0] * min(bs, n - i * bs) for i in range(nb)]
        self.lazy_set = [None] * nb
        self.lazy_add = [0] * nb
        self.bsum = [0] * nb
        self.bmax = [0] * nb

    def clone(self):
        c = _BlockTree.__new__(_BlockTree)
        c.n = self.n
        c.bs = self.bs
        c.blocks = list(self.blocks)  # CoW: share block lists until mutated
        c.lazy_set = list(self.lazy_set)
        c.lazy_add = list(self.lazy_add)
        c.bsum = list(self.bsum)
        c.bmax = list(self.bmax)
        return c

    def _materialize(self, bi: int):
        arr = self.blocks[bi]
        ls = self.lazy_set[bi]
        la = self.lazy_add[bi]
        if ls is not None:
            v = ls + la
            new_arr = [v] * len(arr)
            self.lazy_set[bi] = None
            self.lazy_add[bi] = 0
        elif la != 0:
            new_arr = [x + la for x in arr]
            self.lazy_add[bi] = 0
        else:
            new_arr = list(arr)
        self.blocks[bi] = new_arr
        return new_arr

    def add_range(self, l: int, r: int, delta: int):
        bs = self.bs
        b1, b2 = l // bs, r // bs
        if b1 == b2:
            arr = self._materialize(b1)
            s = b1 * bs
            for i in range(l - s, r - s + 1):
                arr[i] += delta
            self.bsum[b1] = sum(arr)
            self.bmax[b1] = max(arr)
            return
        # Left partial
        arr = self._materialize(b1)
        s = b1 * bs
        for i in range(l - s, len(arr)):
            arr[i] += delta
        self.bsum[b1] = sum(arr)
        self.bmax[b1] = max(arr)
        # Full middle blocks
        for bi in range(b1 + 1, b2):
            self.lazy_add[bi] += delta
            self.bsum[bi] += delta * len(self.blocks[bi])
            self.bmax[bi] += delta
        # Right partial
        arr = self._materialize(b2)
        s = b2 * bs
        for i in range(0, r - s + 1):
            arr[i] += delta
        self.bsum[b2] = sum(arr)
        self.bmax[b2] = max(arr)

    def assign_range(self, l: int, r: int, val: int):
        bs = self.bs
        b1, b2 = l // bs, r // bs
        if b1 == b2:
            arr = self._materialize(b1)
            s = b1 * bs
            for i in range(l - s, r - s + 1):
                arr[i] = val
            self.bsum[b1] = sum(arr)
            self.bmax[b1] = max(arr)
            return
        arr = self._materialize(b1)
        s = b1 * bs
        for i in range(l - s, len(arr)):
            arr[i] = val
        self.bsum[b1] = sum(arr)
        self.bmax[b1] = max(arr)
        for bi in range(b1 + 1, b2):
            self.lazy_set[bi] = val
            self.lazy_add[bi] = 0
            self.bsum[bi] = val * len(self.blocks[bi])
            self.bmax[bi] = val
        arr = self._materialize(b2)
        s = b2 * bs
        for i in range(0, r - s + 1):
            arr[i] = val
        self.bsum[b2] = sum(arr)
        self.bmax[b2] = max(arr)

    def query_sum(self, l: int, r: int) -> int:
        bs = self.bs
        b1, b2 = l // bs, r // bs
        def partial(bi, lo, hi):
            ls = self.lazy_set[bi]
            la = self.lazy_add[bi]
            cnt = hi - lo + 1
            if ls is not None:
                return (ls + la) * cnt
            arr = self.blocks[bi]
            return sum(arr[lo : hi + 1]) + la * cnt
        if b1 == b2:
            return partial(b1, l - b1 * bs, r - b1 * bs)
        tot = partial(b1, l - b1 * bs, len(self.blocks[b1]) - 1)
        for bi in range(b1 + 1, b2):
            tot += self.bsum[bi]
        tot += partial(b2, 0, r - b2 * bs)
        return tot

    def query_max(self, l: int, r: int) -> int:
        bs = self.bs
        b1, b2 = l // bs, r // bs
        def partial(bi, lo, hi):
            ls = self.lazy_set[bi]
            la = self.lazy_add[bi]
            if ls is not None:
                return ls + la
            return max(self.blocks[bi][lo : hi + 1]) + la
        if b1 == b2:
            return partial(b1, l - b1 * bs, r - b1 * bs)
        best = partial(b1, l - b1 * bs, len(self.blocks[b1]) - 1)
        for bi in range(b1 + 1, b2):
            if self.bmax[bi] > best:
                best = self.bmax[bi]
        rv = partial(b2, 0, r - b2 * bs)
        return rv if rv > best else best

class VersionedIntervalStore:
    def __init__(self, size: int):
        self._n = size
        self._cur = _BlockTree(size)
        self._snaps = {}
        self._next_ver = 1
        self._tx = []  # stack of (saved_tree, created_snap_ids)

    def _chk(self, l: int, r: int):
        if l < 0 or r >= self._n or l > r:
            raise IndexError("range out of bounds")

    def add_range(self, l: int, r: int, delta: int):
        self._chk(l, r)
        self._cur.add_range(l, r, delta)

    def assign_range(self, l: int, r: int, val: int):
        self._chk(l, r)
        self._cur.assign_range(l, r, val)

    def query_sum(self, l: int, r: int) -> int:
        self._chk(l, r)
        return self._cur.query_sum(l, r)

    def query_max(self, l: int, r: int) -> int:
        self._chk(l, r)
        return self._cur.query_max(l, r)

    def snapshot(self) -> int:
        vid = self._next_ver
        self._next_ver += 1
        self._snaps[vid] = self._cur.clone()
        if self._tx:
            self._tx[-1][1].append(vid)
        return vid

    def branch_from(self, ver_id: int):
        if ver_id not in self._snaps:
            raise KeyError(ver_id)
        self._cur = self._snaps[ver_id].clone()

    def begin_tx(self):
        self._tx.append((self._cur.clone(), []))

    def commit_tx(self):
        if not self._tx:
            raise RuntimeError("no active tx")
        _, created = self._tx.pop()
        if self._tx:
            self._tx[-1][1].extend(created)

    def rollback_tx(self):
        if not self._tx:
            raise RuntimeError("no active tx")
        saved, created = self._tx.pop()
        self._cur = saved
        for vid in created:
            self._snaps.pop(vid, None)
''')

D1_3_HARNESS = textwrap.dedent('''
import random, time

class _RefStore:
    def __init__(self, n):
        self.a = [0] * n
        self.snaps = {}
        self.nv = 1
        self.tx = []
    def _chk(self, l, r):
        if l < 0 or r >= len(self.a) or l > r: raise IndexError()
    def add_range(self, l, r, d):
        self._chk(l, r)
        for i in range(l, r + 1): self.a[i] += d
    def assign_range(self, l, r, v):
        self._chk(l, r)
        for i in range(l, r + 1): self.a[i] = v
    def query_sum(self, l, r):
        self._chk(l, r)
        return sum(self.a[l : r + 1])
    def query_max(self, l, r):
        self._chk(l, r)
        return max(self.a[l : r + 1])
    def snapshot(self):
        v = self.nv; self.nv += 1
        self.snaps[v] = list(self.a)
        if self.tx: self.tx[-1][1].append(v)
        return v
    def branch_from(self, v):
        if v not in self.snaps: raise KeyError(v)
        self.a = list(self.snaps[v])
    def begin_tx(self):
        self.tx.append((list(self.a), []))
    def commit_tx(self):
        if not self.tx: raise RuntimeError()
        _, cr = self.tx.pop()
        if self.tx: self.tx[-1][1].extend(cr)
    def rollback_tx(self):
        if not self.tx: raise RuntimeError()
        sv, cr = self.tx.pop()
        self.a = sv
        for v in cr: self.snaps.pop(v, None)

def run_tests(cand_ns):
    VIS = cand_ns["VersionedIntervalStore"]
    t1_p = t1_t = t2_p = t2_t = t3_p = t3_t = 0

    # Tier 1: Basic add/assign/query + bounds (20)
    t1_t += 1
    s = VIS(10)
    s.add_range(1, 5, 3)
    s.assign_range(3, 7, -2)
    s.add_range(4, 6, 5)
    if s.query_sum(0, 9) == (3 + 3 + (-2) + 3 + 3 + 3 + (-2)) and s.query_max(3, 7) == 3:
        t1_p += 1

    t1_t += 1
    s = VIS(5)
    errs = 0
    for fn in (lambda: s.add_range(-1, 2, 1), lambda: s.query_max(3, 2), lambda: s.query_sum(0, 5), lambda: s.commit_tx(), lambda: s.rollback_tx()):
        try: fn()
        except (IndexError, RuntimeError): errs += 1
    if errs == 5:
        t1_p += 1

    # Tier 2: Persistent snapshot + nested tx rollback invalidates inner committed snapshots (35)
    t2_t += 1
    s = VIS(8)
    s.assign_range(0, 7, 10)
    v1 = s.snapshot()
    s.begin_tx()
    s.add_range(0, 3, 5)
    s.begin_tx()
    s.assign_range(2, 5, -7)
    v2 = s.snapshot()
    s.commit_tx()  # v2 moves to outer tx
    s.branch_from(v1)
    s.add_range(0, 7, 1)
    s.rollback_tx()  # must restore pre-outer-tx (all 10) AND invalidate v2!
    v2_dead = False
    try: s.branch_from(v2)
    except KeyError: v2_dead = True
    v3 = s.snapshot()  # id must be 3 (monotonic, not reused)
    if s.query_sum(0, 7) == 80 and v2_dead and v3 == 3:
        t2_p += 1

    # 2.2 Snapshot isolation after assign+add on branch
    t2_t += 1
    s = VIS(12)
    s.assign_range(0, 11, -50)
    v1 = s.snapshot()
    s.add_range(0, 11, 100)
    v2 = s.snapshot()
    s.branch_from(v1)
    s.add_range(0, 5, 10)
    ok1 = (s.query_max(0, 11) == -40 and s.query_sum(0, 11) == -540)
    s.branch_from(v2)
    ok2 = (s.query_max(0, 11) == 50 and s.query_sum(0, 11) == 600)
    if ok1 and ok2:
        t2_p += 1

    # Tier 3: 500 randomized differential fuzz sequences + 1 performance stress test (45)
    for seed in range(500):
        t3_t += 1
        rng = random.Random(seed + 4242)
        n = rng.randint(15, 60)
        c = VIS(n)
        r = _RefStore(n)
        vids = []
        ok = True
        for _ in range(45):
            op = rng.choices(["add", "asg", "sum", "max", "snap", "br", "btx", "ctx", "rtx"], weights=[20, 15, 15, 15, 10, 10, 8, 4, 4])[0]
            a, b = sorted((rng.randint(0, n - 1), rng.randint(0, n - 1)))
            if op == "add":
                d = rng.randint(-50, 50)
                c.add_range(a, b, d); r.add_range(a, b, d)
            elif op == "asg":
                v = rng.randint(-50, 50)
                c.assign_range(a, b, v); r.assign_range(a, b, v)
            elif op == "sum":
                if c.query_sum(a, b) != r.query_sum(a, b): ok = False; break
            elif op == "max":
                if c.query_max(a, b) != r.query_max(a, b): ok = False; break
            elif op == "snap":
                vc, vr = c.snapshot(), r.snapshot()
                if vc != vr: ok = False; break
                vids.append(vc)
            elif op == "br" and vids:
                vid = rng.choice(vids)
                ec = er = None
                try: c.branch_from(vid)
                except KeyError: ec = "K"
                try: r.branch_from(vid)
                except KeyError: er = "K"
                if ec != er: ok = False; break
            elif op == "btx":
                c.begin_tx(); r.begin_tx()
            elif op == "ctx":
                ec = er = None
                try: c.commit_tx()
                except RuntimeError: ec = "R"
                try: r.commit_tx()
                except RuntimeError: er = "R"
                if ec != er: ok = False; break
            elif op == "rtx":
                ec = er = None
                try: c.rollback_tx()
                except RuntimeError: ec = "R"
                try: r.rollback_tx()
                except RuntimeError: er = "R"
                if ec != er: ok = False; break
        if ok:
            t3_p += 1

    # Performance stress check (counts as 50 fuzz trials weight = ~10% of T3)
    t3_t += 50
    t0 = time.monotonic()
    sp = VIS(20000)
    rng = random.Random(777)
    for i in range(10000):
        a, b = sorted((rng.randint(0, 19999), rng.randint(0, 19999)))
        m = i % 4
        if m == 0: sp.add_range(a, b, 3)
        elif m == 1: sp.assign_range(a, b, i % 100 - 50)
        elif m == 2: sp.query_sum(a, b)
        else: sp.query_max(a, b)
    dt = time.monotonic() - t0
    if dt <= 4.0:
        t3_p += 50

    score = round(20.0 * t1_p / t1_t + 35.0 * t2_p / t2_t + 45.0 * t3_p / t3_t, 2)
    return {"score": score, "t1": f"{t1_p}/{t1_t}", "t2": f"{t2_p}/{t2_t}", "t3": f"{t3_p}/{t3_t}", "perf_s": round(dt, 3)}
''')

TASKS = [
    {"id": "D1.1_binary_decoder", "prompt": D1_1_PROMPT, "ref": D1_1_REF, "harness": D1_1_HARNESS},
    {"id": "D1.2_virtual_scheduler", "prompt": D1_2_PROMPT, "ref": D1_2_REF, "harness": D1_2_HARNESS},
    {"id": "D1.3_versioned_interval", "prompt": D1_3_PROMPT, "ref": D1_3_REF, "harness": D1_3_HARNESS},
]


def grade_python_submission(code: str, harness: str, timeout_s: int = 30) -> dict:
    """Execute candidate code + grading harness in an isolated Python subprocess."""
    with tempfile.TemporaryDirectory(prefix="d1_grade_") as td:
        td_p = Path(td)
        (td_p / "cand.py").write_text(code, encoding="utf-8")
        runner = textwrap.dedent(f"""
import json, sys
sys.path.insert(0, {str(td_p)!r})
ns = {{}}
exec(open({str(td_p / 'cand.py')!r}, encoding='utf-8').read(), ns)
{harness}
res = run_tests(ns)
print("__GRADE_JSON__" + json.dumps(res, ensure_ascii=False))
""")
        (td_p / "run.py").write_text(runner, encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-B", "-X", "utf8", str(td_p / "run.py")],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return {"score": 0.0, "error": f"grade_timeout_{timeout_s}s"}
        for ln in reversed(proc.stdout.splitlines()):
            if ln.startswith("__GRADE_JSON__"):
                return json.loads(ln[len("__GRADE_JSON__") :])
        return {
            "score": 0.0,
            "error": (proc.stderr or proc.stdout or f"rc={proc.returncode}")[-400:],
        }


def run_suite(session) -> dict:
    results = []
    for task in TASKS:
        resp = session.chat(
            [
                {"role": "system", "content": "你是资深底层系统与算法工程师。严格遵守所有规范，只输出一个完整无依赖的 Python 代码块。"},
                {"role": "user", "content": task["prompt"]},
            ],
            max_tokens=16384,
            temperature=0.0,
            timeout_s=300,
        )
        code = extract_code(resp.get("content", ""), "python")
        grade = grade_python_submission(code, task["harness"]) if resp["status"] == "ok" and code else {"score": 0.0, "error": resp.get("error") or "empty_code"}
        results.append({
            "id": task["id"],
            "score": grade.get("score", 0.0),
            "grade": grade,
            "status": resp["status"],
            "finish_reason": resp.get("finish_reason"),
            "elapsed_s": resp.get("elapsed_s"),
            "ttft_ms": resp.get("ttft_ms"),
            "engine": resp.get("engine"),
        })
        print(f"  [D1] {task['id']}: score={grade.get('score')} ({grade.get('t1')}/{grade.get('t2')}/{grade.get('t3')}) err={grade.get('error')} elapsed={resp.get('elapsed_s')}s", flush=True)
    avg = round(sum(r["score"] for r in results) / len(results), 2)
    return {"dimension": "D1_hard_coding", "score": avg, "tasks": results}


def self_test() -> bool:
    ok = True
    for task in TASKS:
        g_ref = grade_python_submission(task["ref"], task["harness"])
        g_bad = grade_python_submission("class FrameDecoder:\n pass\nclass VirtualScheduler:\n pass\nclass VersionedIntervalStore:\n pass\n", task["harness"])
        print(f"[D1-SELFTEST] {task['id']}: ref={g_ref} | bad={g_bad.get('score')}")
        if g_ref.get("score") != 100.0 or g_bad.get("score") != 0.0:
            ok = False
    return ok
