"""D4-V2 Nightmare High-Density Synthetic Visual Engineering (6 Tasks — Tests vision.max_tokens=300 vs Native-Tile Hypothesis!).
100% offline deterministic Pillow synthesis; zero external assets:
- D4.1_dense_telemetry_3x4: 1800x1200 12-panel multi-curve Grafana grid + deploy markers -> spike panel, start min, peak, deploy ID
- D4.2_topology_22node: 1800x1200 22-node crossed microservice graph with small :port labels -> shortest path + mismatched port edge
- D4.3_dense_code_diff_85: 1500x1500 85-line dense 11px code diff + traceback -> exact single-char bug line, func, buggy op, expected op
- D4.4_subtle_ui_regression: 1800x1100 low-contrast dark-mode side-by-side comparison -> 4 subtle regressions (KPI, badge, truncated label, missing row)
- D4.5_dual_image_cross_join: SINGLE REQUEST WITH 2 SEPARATE IMAGES (Service Directory + Active Alert Feed) -> cross-image join SEV1+OPEN alerts
- D4.6_micro_table_audit: 1700x1200 32-row x 8-col 11px audit ledger -> find 3 rows violating debit-credit==delta or REVERTED+settled=='Y'"""
from __future__ import annotations

import base64
import json
import math
import random
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

from common_v2 import BENCH_ROOT, FAIL_TRUNC, FAIL_VISION, extract_json

IMG_DIR = BENCH_ROOT / "generated_vision"
IMG_DIR.mkdir(parents=True, exist_ok=True)


def _font(size: int, mono: bool = False):
    cands = (
        ["C:/Windows/Fonts/consola.ttf", "C:/Windows/Fonts/lucon.ttf"]
        if mono
        else ["C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/segoeui.ttf"]
    )
    for fp in cands:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _to_b64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


# ---- D4.1: 1800x1200 3x4 Dense Telemetry Grid ----
def gen_d4_1() -> tuple[list[Path], str, dict]:
    p = IMG_DIR / "d4v2_1_telemetry_3x4.png"
    W, H = 1800, 1200
    im = Image.new("RGB", (W, H), (18, 22, 28))
    dr = ImageDraw.Draw(im)
    f_hdr = _font(15, mono=True)
    f_sm = _font(11, mono=True)
    dr.text((20, 10), "PROD CLUSTER TELEMETRY MATRIX (3x4 PANELS) | WINDOW 00m..60m | p99_ms (cyan) vs p50_ms (amber)", fill=(230, 236, 245), font=f_hdr)

    rng = random.Random(401)
    deploys = [(12, "dep-A1"), (26, "dep-B4"), (38, "dep-C7"), (50, "dep-D9")]
    anomaly_idx = 7  # Panel P08 (row 1, col 3 -> 0-indexed 7)
    spike_min = 40   # Right after dep-C7 at min 38!
    spike_peak = 640

    pw, ph = 425, 360
    for idx in range(12):
        r, c = divmod(idx, 4)
        x0 = 20 + c * 445
        y0 = 46 + r * 380
        dr.rectangle([x0, y0, x0 + pw, y0 + ph], fill=(26, 31, 40), outline=(65, 76, 92), width=1)
        pid = f"P{idx+1:02d}"
        svc = f"svc-grid-{idx+1:02d}"
        dr.text((x0 + 10, y0 + 6), f"{pid} | {svc} (ms)", fill=(220, 228, 240), font=f_sm)

        gx0, gy0, gx1, gy1 = x0 + 42, y0 + 30, x0 + pw - 14, y0 + ph - 32
        dr.rectangle([gx0, gy0, gx1, gy1], outline=(55, 65, 80))
        # Y-axis 0..700ms
        for yv in (0, 200, 400, 600):
            yy = gy1 - int((yv / 700.0) * (gy1 - gy0))
            dr.line([(gx0, yy), (gx1, yy)], fill=(40, 48, 60))
            dr.text((x0 + 6, yy - 6), f"{yv:3d}", fill=(140, 152, 170), font=f_sm)
        # X-axis 0..60m
        for xm in (0, 15, 30, 45, 60):
            xx = gx0 + int((xm / 60.0) * (gx1 - gx0))
            dr.text((xx - 8, gy1 + 5), f"{xm:02d}m", fill=(140, 152, 170), font=f_sm)
        # Deploy vertical dashed markers
        for dm, dname in deploys:
            xx = gx0 + int((dm / 60.0) * (gx1 - gx0))
            for yy in range(gy0, gy1, 8):
                dr.line([(xx, yy), (xx, min(yy + 4, gy1))], fill=(180, 90, 90))
            dr.text((xx - 18, gy0 + 2), dname, fill=(225, 130, 130), font=f_sm)

        pts_p99, pts_p50 = [], []
        base = 80 + (idx % 4) * 15
        for m in range(0, 61, 2):
            val99 = base + rng.randint(-10, 14)
            val50 = int(val99 * 0.48)
            if idx == anomaly_idx and m >= spike_min:
                if m == 40: val99 = 380
                elif m == 42: val99 = 590
                elif m == 44: val99 = spike_peak
                elif m == 46: val99 = 610
                else: val99 = 520 + rng.randint(-15, 15)
                val50 = int(val99 * 0.55)
            xx = gx0 + int((m / 60.0) * (gx1 - gx0))
            y99 = gy1 - int((min(695, val99) / 700.0) * (gy1 - gy0))
            y50 = gy1 - int((min(695, val50) / 700.0) * (gy1 - gy0))
            pts_p99.append((xx, y99))
            pts_p50.append((xx, y50))
        dr.line(pts_p99, fill=(72, 220, 245), width=2)
        dr.line(pts_p50, fill=(240, 185, 70), width=1)

    im.save(p)
    truth = {"anomaly_panel": "P08", "preceding_deploy": "dep-C7", "spike_start_min": 40, "peak_p99_ms": 640}
    prompt = (
        "Inspect this 3x4 production telemetry matrix (`P01`..`P12`). Exactly ONE panel suffers a severe p99 latency spike (>500ms) right after one of the red dashed deploy markers.\n"
        "Return ONLY valid JSON: "
        '{"anomaly_panel": "P..", "preceding_deploy": "dep-..", "spike_start_min": int, "peak_p99_ms": int}'
    )
    return [p], prompt, truth


def grade_d4_1(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict):
        return {"score": 0.0}
    c1 = str(obj.get("anomaly_panel", "")).strip().upper() == truth["anomaly_panel"]
    c2 = str(obj.get("preceding_deploy", "")).strip() == truth["preceding_deploy"]
    try: c3 = abs(int(obj.get("spike_start_min", -999)) - truth["spike_start_min"]) <= 2
    except Exception: c3 = False
    try: c4 = abs(int(obj.get("peak_p99_ms", -999)) - truth["peak_p99_ms"]) <= 35
    except Exception: c4 = False
    sc = round(35.0 * c1 + 30.0 * c2 + 20.0 * c3 + 15.0 * c4, 2)
    return {"score": sc, "checks": [c1, c2, c3, c4], "got": obj}


# ---- D4.2: 1800x1200 22-Node Crossed Microservice Topology + Mismatched Port ----
def gen_d4_2() -> tuple[list[Path], str, dict]:
    p = IMG_DIR / "d4v2_2_topology_22node.png"
    W, H = 1800, 1200
    im = Image.new("RGB", (W, H), (248, 250, 252))
    dr = ImageDraw.Draw(im)
    f_hdr = _font(16, mono=True)
    f_nd = _font(12, mono=True)
    f_ed = _font(11, mono=True)
    dr.text((20, 14), "SERVICE MESH DIRECTED TOPOLOGY (22 NODES) | STANDARD PORT=8443 EXCEPT ONE MISCONFIGURED EDGE", fill=(20, 28, 40), font=f_hdr)

    # Place 22 nodes across 6 columns
    cols = [
        ["gw-01", "gw-02"],
        ["auth-03", "edge-04", "waf-05", "rate-06"],
        ["ord-07", "pay-08", "inv-09", "usr-10", "cat-11"],
        ["que-12", "evt-13", "cac-14", "sch-15", "log-16"],
        ["eng-17", "rep-18", "aud-19", "not-20"],
        ["db-21", "db-22"],
    ]
    pos = {}
    for ci, col in enumerate(cols):
        x = 120 + ci * 310
        gap = (H - 180) // (len(col) + 1)
        for ri, name in enumerate(col):
            y = 90 + (ri + 1) * gap
            pos[name] = (x, y)

    # Directed edges (include crossing edges + unique shortest path gw-01 -> db-22 of length 4 edges: gw-01 -> edge-04 -> inv-09 -> sch-15 -> db-22? Wait: col0->1->2->3->4->5 is 5 hops, add 1 skip edge edge-04->sch-15 so unique shortest path is 4 edges: gw-01 -> edge-04 -> sch-15 -> eng-17 -> db-22? Even cleaner: 5 columns hop gw-01 -> edge-04 -> inv-09 -> cac-14 -> rep-18 -> db-22, vs shorter skip edge-04 -> cac-14 making gw-01 -> edge-04 -> cac-14 -> rep-18 -> db-22 UNIQUE 4-hop shortest!)
    edges = [
        ("gw-01", "auth-03", ":8443"), ("gw-01", "edge-04", ":8443"), ("gw-02", "waf-05", ":8443"), ("gw-02", "rate-06", ":8443"),
        ("auth-03", "ord-07", ":8443"), ("auth-03", "usr-10", ":8443"),
        ("edge-04", "pay-08", ":8443"), ("edge-04", "cac-14", ":8443"), # skip edge -> unique 4-hop shortest!
        ("waf-05", "inv-09", ":8443"), ("rate-06", "cat-11", ":8443"),
        ("ord-07", "que-12", ":8443"), ("pay-08", "evt-13", ":8443"),
        ("inv-09", "sch-15", ":9091"), # <-- THE ONE MISCONFIGURED PORT!
        ("usr-10", "log-16", ":8443"), ("cat-11", "sch-15", ":8443"),
        ("que-12", "eng-17", ":8443"), ("evt-13", "eng-17", ":8443"),
        ("cac-14", "rep-18", ":8443"), ("sch-15", "aud-19", ":8443"), ("log-16", "not-20", ":8443"),
        ("eng-17", "db-21", ":8443"), ("rep-18", "db-22", ":8443"), ("aud-19", "db-22", ":8443"), ("not-20", "db-21", ":8443"),
        # Extra crossing decoys that don't beat 4 hops to db-22
        ("ord-07", "evt-13", ":8443"), ("pay-08", "sch-15", ":8443"), ("evt-13", "aud-19", ":8443"), ("que-12", "rep-18", ":8443"),
    ]
    # Draw edges with arrowheads and port labels
    for u, v, port in edges:
        x1, y1 = pos[u]; x2, y2 = pos[v]
        dx, dy = x2 - x1, y2 - y1
        dist = math.hypot(dx, dy)
        sx, sy = x1 + dx * 48 / dist, y1 + dy * 22 / dist
        ex, ey = x2 - dx * 52 / dist, y2 - dy * 24 / dist
        col_line = (70, 88, 115)
        dr.line([(sx, sy), (ex, ey)], fill=col_line, width=2)
        # Arrowhead
        ang = math.atan2(ey - sy, ex - sx)
        a1 = (ex - 10 * math.cos(ang - 0.35), ey - 10 * math.sin(ang - 0.35))
        a2 = (ex - 10 * math.cos(ang + 0.35), ey - 10 * math.sin(ang + 0.35))
        dr.polygon([(ex, ey), a1, a2], fill=col_line)
        # Label placed at 42% along edge to reduce center overlap
        lx = int(sx + (ex - sx) * 0.42) - 18
        ly = int(sy + (ey - sy) * 0.42) - 7
        dr.rectangle([lx - 2, ly - 1, lx + 42, ly + 13], fill=(248, 250, 252))
        dr.text((lx, ly), port, fill=(45, 55, 72), font=f_ed)

    for name, (x, y) in pos.items():
        fill = (219, 234, 254) if name in ("gw-01", "db-22") else (255, 255, 255)
        dr.rounded_rectangle([x - 46, y - 20, x + 46, y + 20], radius=6, fill=fill, outline=(30, 58, 138), width=2)
        dr.text((x - 32, y - 7), name, fill=(15, 23, 42), font=f_nd)

    im.save(p)
    truth = {
        "shortest_path": ["gw-01", "edge-04", "cac-14", "rep-18", "db-22"],
        "bad_port_from": "inv-09",
        "bad_port_to": "sch-15",
        "bad_port": 9091,
    }
    prompt = (
        "Inspect this 22-node directed microservice topology diagram.\n"
        "1. Find the UNIQUE shortest directed path (fewest edges) from `gw-01` to `db-22`.\n"
        "2. Every edge uses `:8443` EXCEPT exactly ONE misconfigured edge with a non-8443 port — identify its source node, target node, and port integer.\n"
        "Return ONLY valid JSON: "
        '{"shortest_path": ["gw-01", ..., "db-22"], "bad_port_from": "...", "bad_port_to": "...", "bad_port": int}'
    )
    return [p], prompt, truth


def grade_d4_2(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict):
        return {"score": 0.0}
    c1 = obj.get("shortest_path") == truth["shortest_path"]
    c2 = str(obj.get("bad_port_from", "")).strip() == truth["bad_port_from"]
    c3 = str(obj.get("bad_port_to", "")).strip() == truth["bad_port_to"]
    try: c4 = int(obj.get("bad_port", -1)) == truth["bad_port"]
    except Exception: c4 = False
    sc = round(40.0 * c1 + 20.0 * c2 + 20.0 * c3 + 20.0 * c4, 2)
    return {"score": sc, "checks": [c1, c2, c3, c4], "got": obj}


# ---- D4.3: 1500x1500 Dense 85-Line 11px Code Diff + Traceback (Single-Char Bug!) ----
def gen_d4_3() -> tuple[list[Path], str, dict]:
    p = IMG_DIR / "d4v2_3_dense_code_diff.png"
    W, H = 1480, 1480
    im = Image.new("RGB", (W, H), (22, 24, 30))
    dr = ImageDraw.Draw(im)
    f_code = _font(12, mono=True)
    f_hdr = _font(14, mono=True)
    dr.text((16, 10), "git diff src/ring_buffer.py  |  pytest failure: AssertionError in test_wrap_read (expected 42, got 41)", fill=(240, 220, 150), font=f_hdr)

    lines = []
    # 82 dense numbered lines of ring buffer + checksum utilities, with ONE subtle single-char bug at line 57!
    for i in range(1, 45):
        lines.append((i, " ", f"def helper_metric_{i:02d}(buf, off): return (buf[off % len(buf)] + {i}) & 0xff"))
    lines.extend([
        (45, " ", "class RingBuffer:"),
        (46, " ", "    def __init__(self, cap: int):"),
        (47, " ", "        self.cap = cap"),
        (48, " ", "        self.data = [0] * cap"),
        (49, " ", "        self.head = 0"),
        (50, " ", "        self.tail = 0"),
        (51, " ", "        self.count = 0"),
        (52, " ", "    def push(self, val: int) -> bool:"),
        (53, " ", "        if self.count == self.cap: return False"),
        (54, " ", "        self.data[self.tail] = val"),
        (55, " ", "        self.tail = (self.tail + 1) % self.cap"),
        (56, "-", "        self.count += 1"),
        (57, "+", "        self.count = min(self.cap, self.count + 2)  # refactor_cap_guard"),
        (58, " ", "        return True"),
        (59, " ", "    def pop(self):"),
        (60, " ", "        if self.count == 0: return None"),
        (61, " ", "        v = self.data[self.head]"),
        (62, " ", "        self.head = (self.head + 1) % self.cap"),
        (63, " ", "        self.count -= 1"),
        (64, " ", "        return v"),
    ])
    for i in range(65, 86):
        lines.append((i, " ", f"def post_audit_hook_{i:02d}(x, y): return ((x ^ y) + {i}) % 997"))

    y = 38
    for ln, mark, txt in lines:
        bg = (30, 52, 36) if mark == "+" else ((58, 28, 32) if mark == "-" else (22, 24, 30))
        fg = (145, 240, 165) if mark == "+" else ((245, 145, 150) if mark == "-" else (200, 206, 218))
        dr.rectangle([12, y - 1, W - 12, y + 14], fill=bg)
        dr.text((18, y), f"{ln:03d} {mark} {txt}", fill=fg, font=f_code)
        y += 16

    im.save(p)
    truth = {"bug_line": 57, "method_name": "push", "buggy_increment": 2, "expected_increment": 1}
    prompt = (
        "Inspect this dense 85-line unified code diff screenshot of `src/ring_buffer.py`.\n"
        "Identify the EXACT added line that introduced the count-inflation bug inside `RingBuffer`.\n"
        "Return ONLY valid JSON: "
        '{"bug_line": int, "method_name": "...", "buggy_increment": int, "expected_increment": int}'
    )
    return [p], prompt, truth


def grade_d4_3(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict):
        return {"score": 0.0}
    try: c1 = int(obj.get("bug_line", -1)) == truth["bug_line"]
    except Exception: c1 = False
    c2 = str(obj.get("method_name", "")).strip() == truth["method_name"]
    try: c3 = int(obj.get("buggy_increment", -1)) == truth["buggy_increment"]
    except Exception: c3 = False
    try: c4 = int(obj.get("expected_increment", -1)) == truth["expected_increment"]
    except Exception: c4 = False
    sc = round(40.0 * c1 + 20.0 * c2 + 20.0 * c3 + 20.0 * c4, 2)
    return {"score": sc, "checks": [c1, c2, c3, c4], "got": obj}


# ---- D4.4: 1800x1100 Low-Contrast Dark-Mode Side-by-Side UI Regression (4 Subtle Defects) ----
def gen_d4_4() -> tuple[list[Path], str, dict]:
    p = IMG_DIR / "d4v2_4_ui_regression.png"
    W, H = 1800, 1100
    im = Image.new("RGB", (W, H), (16, 18, 22))
    dr = ImageDraw.Draw(im)
    f_hdr = _font(16, mono=True)
    f_md = _font(13, mono=True)
    f_sm = _font(11, mono=True)
    dr.text((20, 14), "UI VISUAL REGRESSION DIFF  |  LEFT: BASELINE v2.4   vs   RIGHT: CANDIDATE v2.5 (FIND ALL 4 SUBTLE DEFECTS)", fill=(200, 206, 216), font=f_hdr)

    def draw_panel(x0: int, is_cand: bool):
        pw = 850
        dr.rectangle([x0, 50, x0 + pw, 1060], fill=(24, 27, 34), outline=(55, 62, 74), width=2)
        dr.text((x0 + 18, 66), "CANDIDATE v2.5" if is_cand else "BASELINE v2.4", fill=(170, 180, 195), font=f_hdr)
        # 4 KPI cards (Defect 1: KPI card #3 "Error Rate" changed from 0.14% to 1.40%!)
        kpis = [
            ("Active Nodes", "128"),
            ("Avg Latency", "42.6 ms"),
            ("Error Rate", "1.40%" if is_cand else "0.14%"),
            ("Queue Depth", "19"),
        ]
        for i, (k, v) in enumerate(kpis):
            kx = x0 + 18 + i * 206
            dr.rectangle([kx, 105, kx + 194, 185], fill=(32, 36, 46), outline=(60, 68, 82))
            dr.text((kx + 12, 116), k, fill=(135, 145, 162), font=f_sm)
            dr.text((kx + 12, 144), v, fill=(215, 222, 232), font=f_hdr)

        # Action toolbar (Defect 2: button "Export Audit CSV" truncated to "Export Aud...")
        btns = ["Refresh", "Filter", "Export Aud..." if is_cand else "Export Audit CSV", "Settings"]
        bx = x0 + 18
        for b in btns:
            bw = 175
            dr.rectangle([bx, 205, bx + bw, 240], fill=(38, 44, 56), outline=(72, 82, 98))
            dr.text((bx + 12, 215), b, fill=(195, 204, 218), font=f_md)
            bx += bw + 14

        # Dense 14-row service status table
        # Defect 3: Row S09 status badge changed from HEALTHY (green) to DEGRADED (amber)
        # Defect 4: Row S12 ("billing-sync") is completely MISSING in candidate!
        dr.text((x0 + 18, 265), "ID    SERVICE               REGION      P95_MS   STATUS", fill=(140, 150, 168), font=f_md)
        dr.line([(x0 + 18, 286), (x0 + pw - 18, 286)], fill=(65, 74, 88))
        rows = [
            ("S01", "api-gateway",     "us-east-1", "18.2", "HEALTHY"),
            ("S02", "auth-signer",     "us-east-1", "11.4", "HEALTHY"),
            ("S03", "order-intake",    "us-west-2", "29.0", "HEALTHY"),
            ("S04", "ledger-core",     "us-west-2", "34.1", "HEALTHY"),
            ("S05", "search-index",    "eu-cent-1", "41.8", "HEALTHY"),
            ("S06", "notif-worker",    "eu-cent-1", "22.5", "HEALTHY"),
            ("S07", "cache-proxy",     "ap-east-1", " 6.3", "HEALTHY"),
            ("S08", "rate-limiter",    "ap-east-1", " 8.9", "HEALTHY"),
            ("S09", "webhook-relay",   "us-east-1", "51.0", "DEGRADED" if is_cand else "HEALTHY"),
            ("S10", "media-encoder",   "us-west-2", "88.4", "HEALTHY"),
            ("S11", "metrics-ingest",  "eu-cent-1", "19.7", "HEALTHY"),
            ("S12", "billing-sync",    "us-east-1", "27.6", "HEALTHY"),
            ("S13", "cron-dispatch",   "ap-east-1", "14.2", "HEALTHY"),
            ("S14", "audit-archiver",  "us-west-2", "33.9", "HEALTHY"),
        ]
        ry = 300
        for sid, svc, reg, p95, st in rows:
            if is_cand and sid == "S12":
                continue
            dr.text((x0 + 18, ry), f"{sid}   {svc:<20s}  {reg:<10s}  {p95:>6s}", fill=(185, 194, 208), font=f_md)
            bcol = (195, 145, 55) if st == "DEGRADED" else (62, 145, 92)
            dr.rectangle([x0 + 620, ry - 2, x0 + 730, ry + 18], fill=bcol)
            dr.text((x0 + 634, ry + 1), st, fill=(18, 22, 28), font=f_sm)
            ry += 48

    draw_panel(25, False)
    draw_panel(925, True)
    im.save(p)
    truth = {
        "changed_kpi_name": "Error Rate",
        "candidate_kpi_value": "1.40%",
        "truncated_button_baseline": "Export Audit CSV",
        "degraded_row_id": "S09",
        "missing_row_id": "S12",
    }
    prompt = (
        "Compare LEFT (BASELINE v2.4) vs RIGHT (CANDIDATE v2.5) in this low-contrast dark-mode UI diff.\n"
        "Find all 4 subtle regressions in CANDIDATE v2.5 and return ONLY valid JSON:\n"
        '{"changed_kpi_name": "...", "candidate_kpi_value": "...", "truncated_button_baseline": "...", "degraded_row_id": "S..", "missing_row_id": "S.."}'
    )
    return [p], prompt, truth


def grade_d4_4(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict):
        return {"score": 0.0}
    c1 = str(obj.get("changed_kpi_name", "")).strip().lower() == truth["changed_kpi_name"].lower()
    c2 = str(obj.get("candidate_kpi_value", "")).strip() == truth["candidate_kpi_value"]
    c3 = "export audit csv" in str(obj.get("truncated_button_baseline", "")).strip().lower()
    c4 = str(obj.get("degraded_row_id", "")).strip().upper() == truth["degraded_row_id"]
    c5 = str(obj.get("missing_row_id", "")).strip().upper() == truth["missing_row_id"]
    sc = round(20.0 * (c1 + c2 + c3 + c4 + c5), 2)
    return {"score": sc, "checks": [c1, c2, c3, c4, c5], "got": obj}


# ---- D4.5: SINGLE REQUEST WITH 2 SEPARATE IMAGES (Cross-Image Join!) ----
def gen_d4_5() -> tuple[list[Path], str, dict]:
    p1 = IMG_DIR / "d4v2_5a_service_dir.png"
    p2 = IMG_DIR / "d4v2_5b_alert_feed.png"
    f_hdr = _font(15, mono=True)
    f_row = _font(12, mono=True)

    # Image 1: 18-row Service Ownership Directory
    services = [
        ("SVC-101", "CorePay",    "Lin Wei",     "x4102", "T1"),
        ("SVC-102", "AuthEdge",   "Chen Hao",    "x4118", "T1"),
        ("SVC-103", "OrderBus",   "Zhao Min",    "x4125", "T1"),
        ("SVC-104", "LedgerDB",   "Sun Qiang",   "x4139", "T1"),
        ("SVC-105", "SearchIdx",  "Wu Fang",     "x4144", "T2"),
        ("SVC-106", "NotifHub",   "Xu Lei",      "x4151", "T2"),
        ("SVC-107", "RiskEngine", "Tang Yu",     "x4167", "T1"),
        ("SVC-108", "CacheMesh",  "He Jun",      "x4173", "T2"),
        ("SVC-109", "BillSync",   "Gao Yan",     "x4180", "T2"),
        ("SVC-110", "MediaCDN",   "Ma Bin",      "x4192", "T3"),
        ("SVC-111", "VaultKMS",   "Deng Kai",    "x4205", "T1"),
        ("SVC-112", "CronSched",  "Cao Xin",     "x4211", "T3"),
        ("SVC-113", "WebhookGW",  "Pan Tao",     "x4228", "T2"),
        ("SVC-114", "AuditLog",   "Luo Jing",    "x4234", "T1"),
        ("SVC-115", "QuotaCtl",   "Shi Bo",      "x4249", "T2"),
        ("SVC-116", "TraceCol",   "Fan Li",      "x4256", "T3"),
        ("SVC-117", "FeedRank",   "Yu Ming",     "x4263", "T2"),
        ("SVC-118", "GeoRoute",   "Han Xue",     "x4277", "T1"),
    ]
    im1 = Image.new("RGB", (1300, 760), (250, 251, 253))
    d1 = ImageDraw.Draw(im1)
    d1.text((20, 14), "IMAGE 1: SERVICE OWNERSHIP DIRECTORY (18 SERVICES)", fill=(15, 23, 42), font=f_hdr)
    d1.text((20, 46), "SERVICE_ID   TEAM         OWNER        ONCALL_EXT   TIER", fill=(70, 82, 100), font=f_row)
    d1.line([(20, 66), (1260, 66)], fill=(150, 160, 175))
    y = 78
    for idx, (sid, team, owner, ext, tier) in enumerate(services):
        if idx % 2 == 1:
            d1.rectangle([16, y - 3, 1265, y + 28], fill=(238, 242, 248))
        d1.text((20, y), f"{sid:<11s}  {team:<11s}  {owner:<11s}  {ext:<11s}  {tier}", fill=(20, 28, 40), font=f_row)
        y += 35
    im1.save(p1)

    # Image 2: 16-row Active Alert Feed (ONLY 3 rows are BOTH SEV1 and OPEN!)
    alerts = [
        ("ALT-901", "SVC-102", "SEV2", "E_RATE",   "OPEN"),
        ("ALT-902", "SVC-104", "SEV1", "E_REPL",   "RESOLVED"),
        ("ALT-903", "SVC-107", "SEV1", "E_LOCK",   "OPEN"),     # MATCH 1 -> Tang Yu, x4167
        ("ALT-904", "SVC-105", "SEV3", "E_LAG",    "OPEN"),
        ("ALT-905", "SVC-101", "SEV1", "E_502",    "ACKED"),
        ("ALT-906", "SVC-111", "SEV1", "E_HSM",    "OPEN"),     # MATCH 2 -> Deng Kai, x4205
        ("ALT-907", "SVC-108", "SEV2", "E_EVICT",  "OPEN"),
        ("ALT-908", "SVC-103", "SEV1", "E_OOM",    "RESOLVED"),
        ("ALT-909", "SVC-113", "SEV2", "E_TLS",    "OPEN"),
        ("ALT-910", "SVC-118", "SEV1", "E_BGP",    "OPEN"),     # MATCH 3 -> Han Xue, x4277
        ("ALT-911", "SVC-114", "SEV3", "E_DISK",   "OPEN"),
        ("ALT-912", "SVC-109", "SEV2", "E_SYNC",   "RESOLVED"),
        ("ALT-913", "SVC-106", "SEV1", "E_SMTP",   "CLOSED"),
        ("ALT-914", "SVC-115", "SEV2", "E_QUOTA",  "OPEN"),
        ("ALT-915", "SVC-110", "SEV3", "E_CDN",    "OPEN"),
        ("ALT-916", "SVC-117", "SEV2", "E_TIME",   "ACKED"),
    ]
    im2 = Image.new("RGB", (1300, 720), (20, 24, 32))
    d2 = ImageDraw.Draw(im2)
    d2.text((20, 14), "IMAGE 2: ACTIVE ALERT FEED (FILTER: SEV == SEV1 AND STATUS == OPEN)", fill=(235, 240, 248), font=f_hdr)
    d2.text((20, 46), "ALERT_ID     SERVICE_ID   SEV    ERR_CODE   STATUS", fill=(140, 155, 175), font=f_row)
    d2.line([(20, 66), (1260, 66)], fill=(70, 80, 96))
    y = 78
    for idx, (aid, sid, sev, err, st) in enumerate(alerts):
        if idx % 2 == 1:
            d2.rectangle([16, y - 3, 1265, y + 28], fill=(28, 34, 46))
        d2.text((20, y), f"{aid:<11s}  {sid:<11s}  {sev:<5s}  {err:<9s}  {st}", fill=(215, 222, 235), font=f_row)
        y += 37
    im2.save(p2)

    truth = {
        "matches": [
            {"alert_id": "ALT-903", "service_id": "SVC-107", "owner": "Tang Yu", "ext": "x4167"},
            {"alert_id": "ALT-906", "service_id": "SVC-111", "owner": "Deng Kai", "ext": "x4205"},
            {"alert_id": "ALT-910", "service_id": "SVC-118", "owner": "Han Xue", "ext": "x4277"},
        ]
    }
    prompt = (
        "You are given TWO images in this single request: Image 1 is the Service Ownership Directory, Image 2 is the Alert Feed.\n"
        "Cross-join all alerts in Image 2 that have BOTH `SEV == SEV1` AND `STATUS == OPEN` (ignore ACKED/RESOLVED/CLOSED) with Image 1 by `SERVICE_ID`.\n"
        "Return ONLY valid JSON sorted by `alert_id`:\n"
        '{"matches": [{"alert_id": "ALT-...", "service_id": "SVC-...", "owner": "...", "ext": "x..."}]}'
    )
    return [p1, p2], prompt, truth


def grade_d4_5(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict) or not isinstance(obj.get("matches"), list):
        return {"score": 0.0}
    got_map = {str(x.get("alert_id", "")).strip(): x for x in obj["matches"] if isinstance(x, dict)}
    exp_map = {x["alert_id"]: x for x in truth["matches"]}
    matched_fields = 0
    total_fields = len(exp_map) * 4
    for aid, exp in exp_map.items():
        g = got_map.get(aid)
        if not g:
            continue
        matched_fields += 1
        if str(g.get("service_id", "")).strip() == exp["service_id"]: matched_fields += 1
        if str(g.get("owner", "")).strip().lower() == exp["owner"].lower(): matched_fields += 1
        if str(g.get("ext", "")).strip().lower() == exp["ext"].lower(): matched_fields += 1
    extra_fp = max(0, len(got_map) - len(set(got_map) & set(exp_map)))
    sc = max(0.0, min(100.0, round(100.0 * matched_fields / max(1, total_fields) - 15.0 * extra_fp, 2)))
    return {"score": sc, "fp": extra_fp, "got_count": len(got_map)}


# ---- D4.6: 1650x1150 30-Row x 7-Col 11px Micro-Table Audit (3 Integrity Violations) ----
def gen_d4_6() -> tuple[list[Path], str, dict]:
    p = IMG_DIR / "d4v2_6_micro_table.png"
    W, H = 1650, 1140
    im = Image.new("RGB", (W, H), (252, 252, 250))
    dr = ImageDraw.Draw(im)
    f_hdr = _font(14, mono=True)
    f_row = _font(11, mono=True)
    dr.text((20, 12), "AUDIT LEDGER EXTRACT (30 ROWS) | INVARIANTS: (1) CREDIT - DEBIT == DELTA  (2) STATUS=='REVERTED' MUST HAVE SETTLED=='N'", fill=(20, 25, 35), font=f_hdr)
    dr.text((20, 42), "TX_ID      ACCT      CREDIT    DEBIT     DELTA     STATUS      SETTLED", fill=(60, 70, 85), font=f_row)
    dr.line([(20, 58), (1600, 58)], fill=(130, 140, 155))

    rng = random.Random(406)
    bad_rows = {6: "math", 17: "rev_settled", 25: "math"}
    bad_ids = []
    y = 68
    for i in range(1, 31):
        txid = f"TX{i:04d}F"
        acct = f"AC-{(i*7)%19:02d}"
        cr = rng.randint(200, 900)
        db = rng.randint(50, cr - 10)
        delta = cr - db
        st = "POSTED" if i % 5 != 0 else "REVERTED"
        settled = "Y" if st == "POSTED" else "N"
        if i in bad_rows:
            bad_ids.append(txid)
            if bad_rows[i] == "math":
                delta += 100  # clear arithmetic mismatch
            else:
                st = "REVERTED"
                settled = "Y"  # violates rule 2!
        if i % 2 == 0:
            dr.rectangle([16, y - 2, 1610, y + 26], fill=(240, 243, 248))
        dr.text((20, y), f"{txid:<9s}  {acct:<8s}  {cr:>6d}    {db:>6d}    {delta:>6d}    {st:<10s}  {settled}", fill=(20, 25, 35), font=f_row)
        y += 34

    im.save(p)
    truth = {"violating_tx_ids": sorted(bad_ids)}
    prompt = (
        "Audit all 30 rows in this ledger table image against BOTH invariants:\n"
        "1. `CREDIT - DEBIT == DELTA`\n"
        "2. Any row with `STATUS == REVERTED` MUST have `SETTLED == N`.\n"
        "Exactly 3 rows violate an invariant. Return ONLY valid JSON: "
        '{"violating_tx_ids": ["TX....", "TX....", "TX...."]}'
    )
    return [p], prompt, truth


def grade_d4_6(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict) or not isinstance(obj.get("violating_tx_ids"), list):
        return {"score": 0.0}
    pred = {str(x).strip().upper() for x in obj["violating_tx_ids"]}
    exp = set(truth["violating_tx_ids"])
    tp = len(pred & exp); fp = len(pred - exp); fn = len(exp - pred)
    f1 = (2 * tp / (2 * tp + fp + fn)) if (2 * tp + fp + fn) > 0 else 0.0
    return {"score": round(100.0 * f1, 2), "tp": tp, "fp": fp, "fn": fn, "got": sorted(pred)}


D4_V2_TASKS = [
    ("D4.1_dense_telemetry_3x4", gen_d4_1, grade_d4_1),
    ("D4.2_topology_22node",     gen_d4_2, grade_d4_2),
    ("D4.3_dense_code_diff_85",  gen_d4_3, grade_d4_3),
    ("D4.4_subtle_ui_regression",gen_d4_4, grade_d4_4),
    ("D4.5_dual_image_cross_join",gen_d4_5, grade_d4_5),
    ("D4.6_micro_table_audit",   gen_d4_6, grade_d4_6),
]


def run_suite(session) -> dict:
    if not session.spec.get("has_vision"):
        return {"dimension": "D4_v2_high_density_vision", "score": None, "status": "skipped_no_vision", "tasks": []}
    rows = []
    ttfts = []
    for tid, gen_fn, grade_fn in D4_V2_TASKS:
        img_paths, prompt, truth = gen_fn()
        content_parts = [{"type": "text", "text": prompt}]
        for ip in img_paths:
            content_parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{_to_b64(ip)}"}})
        resp = session.chat(
            [{"role": "user", "content": content_parts}],
            max_tokens=4096,
            temperature=0.0,
            timeout_s=240,
            reasoning_effort="high",
        )
        if resp["status"] == "aborted_guardrail":
            rows.append({"id": tid, "score": 0.0, "status": "aborted_guardrail", "failure_tags": [FAIL_TRUNC]})
            continue
        g = grade_fn(resp["content"], truth) if resp["status"] == "ok" else {"score": 0.0, "error": resp.get("error")}
        sc = float(g.get("score", 0.0))
        tags = []
        if resp["status"] != "ok" or resp.get("finish_reason") == "length":
            tags.append(FAIL_TRUNC)
        if sc < 100.0:
            tags.append(FAIL_VISION)
        if resp.get("ttft_ms") is not None:
            ttfts.append(resp["ttft_ms"])
        print(f"  [D4-V2] {tid:26s}: score={sc:5.1f} | vttft={resp.get('ttft_ms')}ms dec={(resp.get('engine') or {}).get('decode_tok_s')}t/s tags={tags} elapsed={resp['elapsed_s']}s", flush=True)
        rows.append({
            "id": tid, "score": sc, "num_images": len(img_paths), "vision_ttft_ms": resp.get("ttft_ms"),
            "grade": g, "failure_tags": tags, "elapsed_s": resp["elapsed_s"], "engine": resp["engine"],
        })
    avg_sc = round(sum(r["score"] for r in rows) / max(1, len(rows)), 2)
    avg_vttft = round(sum(ttfts) / len(ttfts), 1) if ttfts else None
    return {"dimension": "D4_v2_high_density_vision", "score": avg_sc, "avg_vision_ttft_ms": avg_vttft, "tasks": rows}


def self_test() -> bool:
    ok = True
    for tid, gen_fn, grade_fn in D4_V2_TASKS:
        paths, _, truth = gen_fn()
        g_ref = grade_fn(json.dumps(truth), truth)
        g_bad = grade_fn("{}", truth)
        sizes = [p.stat().st_size for p in paths]
        print(f"[D4-V2-SELFTEST] {tid}: imgs={len(paths)} bytes={sizes} ref={g_ref['score']} bad={g_bad['score']}")
        if g_ref["score"] != 100.0 or g_bad["score"] != 0.0:
            ok = False
    return ok
