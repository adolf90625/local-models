"""D4: Programmatic Developer Multimodal Vision Suite (Qwen4 mmproj-BF16 vs Glimmer mmproj-Q8_0; Qwen3.8 N/A).
Uses Pillow to render 4 pixel-crisp developer images with exact truth.json and measures vision TTFT latency."""
from __future__ import annotations

import base64
import io
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from common import BENCH_ROOT, extract_json

IMG_DIR = BENCH_ROOT / "generated_vision"
IMG_DIR.mkdir(parents=True, exist_ok=True)


def _font(size: int, mono: bool = False):
    candidates = (
        [r"C:\Windows\Fonts\consola.ttf", r"C:\Windows\Fonts\lucon.ttf", r"C:\Windows\Fonts\arial.ttf"]
        if mono
        else [r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\msyh.ttc"]
    )
    for fp in candidates:
        if Path(fp).is_file():
            return ImageFont.truetype(fp, size)
    return ImageFont.load_default()


def _to_data_url(img: Image.Image, save_path: Path) -> str:
    img.save(save_path, format="PNG")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def build_v1_terminal() -> tuple[str, str, dict]:
    """V1: Dense dark-mode terminal traceback screenshot."""
    img = Image.new("RGB", (1280, 720), (18, 22, 28))
    d = ImageDraw.Draw(img)
    f_hdr = _font(22, mono=True)
    f_txt = _font(20, mono=True)
    d.rectangle([0, 0, 1280, 44], fill=(35, 42, 54))
    d.text((20, 10), "pwsh - worker-build-04 - node dist/server.js", fill=(210, 220, 235), font=f_hdr)

    lines = [
        ((150, 165, 180), "[14:21:03.112] INFO  booting payment-ledger v2.4.1 (pid=18422, workers=4)"),
        ((150, 165, 180), "[14:21:03.489] INFO  connected postgres://db-shard-02:5432/ledger_prod"),
        ((150, 165, 180), "[14:21:04.018] WARN  retrying idempotency lock key=pay_9f3a81 (attempt 2/3)"),
        ((150, 165, 180), "[14:21:04.221] INFO  replaying 418 pending events for batch_id=B-7741"),
        ((255, 110, 110), "[14:21:04.509] ERROR [ERR_LEDGER_4092] Unhandled LedgerInvariantError: Negative balance -420 cents"),
        ((240, 200, 110), "Traceback (most recent call last):"),
        ((220, 225, 235), '  File "/srv/ledger/core/dispatcher.py", line 118, in dispatch_batch'),
        ((170, 190, 210), "    res = processor.apply_batch(batch.events)"),
        ((220, 225, 235), '  File "/srv/ledger/core/processor.py", line 274, in apply_batch'),
        ((170, 190, 210), "    self._commit_delta(ev.account_id, ev.delta_cents)"),
        ((255, 155, 110), '  File "/srv/ledger/storage/account_repo.py", line 419, in _commit_delta'),
        ((255, 230, 140), "    if new_bal < 0: raise LedgerInvariantError(f'Negative balance {new_bal} cents')"),
        ((255, 110, 110), "LedgerInvariantError: Negative balance -420 cents (tx_id=TX-88319, account=ACC-604)"),
        ((150, 165, 180), "[14:21:04.520] FATAL worker exited with code 137"),
    ]
    y = 66
    for col, ln in lines:
        d.text((24, y), ln, fill=col, font=f_txt)
        y += 42

    url = _to_data_url(img, IMG_DIR / "d4_v1_terminal.png")
    prompt = (
        "请仔细阅读这张终端报错截图，精确提取关键排障信息，只输出一个 JSON 对象：\n"
        '{"error_code": "ERR_...", "exception_type": "...", "root_file": "仅文件名如 xxx.py", "root_line": <int>, "tx_id": "...", "negative_cents": <int>}'
    )
    truth = {
        "error_code": "ERR_LEDGER_4092",
        "exception_type": "LedgerInvariantError",
        "root_file": "account_repo.py",
        "root_line": 419,
        "tx_id": "TX-88319",
        "negative_cents": -420,
    }
    return url, prompt, truth


def _draw_arrow(d: ImageDraw.ImageDraw, x1, y1, x2, y2, color=(40, 60, 90), width=4):
    d.line([(x1, y1), (x2, y2)], fill=color, width=width)
    ang = math.atan2(y2 - y1, x2 - x1)
    ah = 16
    p1 = (x2 - ah * math.cos(ang - 0.45), y2 - ah * math.sin(ang - 0.45))
    p2 = (x2 - ah * math.cos(ang + 0.45), y2 - ah * math.sin(ang + 0.45))
    d.polygon([(x2, y2), p1, p2], fill=color)


def build_v2_flowchart() -> tuple[str, str, dict]:
    """V2: Directed microservice architecture graph with cycle & high in-degree node."""
    img = Image.new("RGB", (1280, 720), (248, 250, 252))
    d = ImageDraw.Draw(img)
    f_title = _font(28)
    f_node = _font(24)
    d.text((30, 20), "Service Call Graph (Directed Arrows = Sync RPC)", fill=(20, 30, 50), font=f_title)

    # Nodes (name -> center x, y)
    nodes = {
        "API":    (150, 360),
        "AUTH":   (410, 180),
        "ORDER":  (410, 520),
        "CACHE":  (710, 150),
        "LEDGER": (710, 380),
        "AUDIT":  (710, 600),
        "DB":     (1050, 380),
    }
    bw, bh = 150, 66
    # Directed edges (include cycle ORDER -> LEDGER -> AUDIT -> ORDER; DB has in-degree 3: CACHE, LEDGER, AUDIT)
    edges = [
        ("API", "AUTH"),
        ("API", "ORDER"),
        ("AUTH", "CACHE"),
        ("AUTH", "LEDGER"),
        ("ORDER", "LEDGER"),
        ("CACHE", "DB"),
        ("LEDGER", "DB"),
        ("LEDGER", "AUDIT"),
        ("AUDIT", "ORDER"),   # cycle!
        ("AUDIT", "DB"),
    ]
    # Draw edges connecting box boundaries cleanly
    for u, v in edges:
        x1, y1 = nodes[u]
        x2, y2 = nodes[v]
        dx, dy = x2 - x1, y2 - y1
        dist = math.hypot(dx, dy)
        sx = x1 + dx / dist * 78
        sy = y1 + dy / dist * 36
        ex = x2 - dx / dist * 82
        ey = y2 - dy / dist * 38
        col = (200, 45, 45) if (u, v) == ("AUDIT", "ORDER") else (35, 75, 130)
        _draw_arrow(d, sx, sy, ex, ey, color=col, width=4)

    for name, (cx, cy) in nodes.items():
        d.rounded_rectangle([cx - bw // 2, cy - bh // 2, cx + bw // 2, cy + bh // 2], radius=12, fill=(226, 238, 255), outline=(30, 70, 140), width=3)
        bbox = d.textbbox((0, 0), name, font=f_node)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        d.text((cx - tw // 2, cy - th // 2 - 2), name, fill=(15, 25, 45), font=f_node)

    url = _to_data_url(img, IMG_DIR / "d4_v2_flowchart.png")
    prompt = (
        "请分析这张有向微服务调用图（每个箭头方向表示一次有向调用），精确回答并只输出一个 JSON 对象：\n"
        '{"shortest_hops_API_to_DB": <int>, "nodes_indegree_ge_3": ["..."], "has_cycle": <bool>, "cycle_nodes": ["按字典序排列环内节点名"]}'
    )
    # Shortest path API -> AUTH -> CACHE -> DB (3 hops) or API -> AUTH -> LEDGER -> DB (3) or API -> ORDER -> LEDGER -> DB (3)
    # In-degrees: API=0, AUTH=1, ORDER=2(API,AUDIT), CACHE=1, LEDGER=2(AUTH,ORDER), AUDIT=1, DB=3(CACHE,LEDGER,AUDIT)
    # Cycle: AUDIT, LEDGER, ORDER
    truth = {
        "shortest_hops_API_to_DB": 3,
        "nodes_indegree_ge_3": ["DB"],
        "has_cycle": True,
        "cycle_nodes": ["AUDIT", "LEDGER", "ORDER"],
    }
    return url, prompt, truth


def build_v3_chart_table() -> tuple[str, str, dict]:
    """V3: Multi-series telemetry line chart + dense numeric table."""
    img = Image.new("RGB", (1280, 720), (255, 255, 255))
    d = ImageDraw.Draw(img)
    f_h = _font(24)
    f_m = _font(19, mono=True)
    d.text((30, 16), "GPU Cluster Telemetry (Series A = Blue Latency ms | Series B = Red Queue)", fill=(20, 20, 20), font=f_h)

    # Chart box: x in [100, 1180], y in [70, 360], values 0..100
    x0, y0, x1, y1 = 100, 70, 1180, 360
    d.rectangle([x0, y0, x1, y1], outline=(80, 80, 80), width=2)
    for val in (0, 25, 50, 75, 100):
        yy = y1 - int((val / 100.0) * (y1 - y0))
        d.line([(x0, yy), (x1, yy)], fill=(225, 225, 225), width=1)
        d.text((45, yy - 10), f"{val:3d}", fill=(50, 50, 50), font=f_m)

    times = ["T0", "T1", "T2", "T3", "T4", "T5", "T6"]
    ser_a = [20, 35, 50, 85, 60, 40, 30]  # peak at T3 = 85
    ser_b = [15, 25, 45, 30, 70, 55, 25]  # value at T4 = 70
    xs = [x0 + int(i * (x1 - x0) / (len(times) - 1)) for i in range(len(times))]
    for i, t in enumerate(times):
        d.line([(xs[i], y0), (xs[i], y1)], fill=(235, 235, 235), width=1)
        d.text((xs[i] - 12, y1 + 8), t, fill=(30, 30, 30), font=f_m)

    def plot(vals, color):
        pts = [(xs[i], y1 - int((v / 100.0) * (y1 - y0))) for i, v in enumerate(vals)]
        for i in range(len(pts) - 1):
            d.line([pts[i], pts[i + 1]], fill=color, width=4)
        for px, py in pts:
            d.ellipse([px - 6, py - 6, px + 6, py + 6], fill=color, outline=(255, 255, 255), width=2)

    plot(ser_a, (30, 90, 220))
    plot(ser_b, (220, 45, 45))

    # Dense table below: y in [420, 690]
    d.text((40, 400), "Shard Throughput Table (req/s)", fill=(20, 20, 20), font=f_h)
    headers = ["Shard", "Q1", "Q2", "Q3", "Q4"]
    rows = [
        ["S-01", 120, 145, 130, 155],
        ["S-02", 210, 195, 240, 205],
        ["S-03", 175, 180, 165, 190],
        ["S-04", 310, 290, 305, 295],
    ]
    col_x = [60, 260, 460, 660, 860]
    ty = 440
    d.rectangle([40, ty, 1060, ty + 42], fill=(230, 238, 250), outline=(120, 140, 170), width=2)
    for cx, h in zip(col_x, headers):
        d.text((cx, ty + 10), h, fill=(20, 30, 50), font=f_m)
    for ri, row in enumerate(rows):
        ry = ty + 42 + ri * 46
        d.rectangle([40, ry, 1060, ry + 46], fill=(255, 255, 255) if ri % 2 == 0 else (246, 248, 252), outline=(190, 195, 205), width=1)
        for cx, cell in zip(col_x, row):
            d.text((cx, ry + 12), str(cell), fill=(25, 25, 25), font=f_m)

    url = _to_data_url(img, IMG_DIR / "d4_v3_chart_table.png")
    prompt = (
        "请同时读取上图折线图和下表数据，只输出一个 JSON 对象：\n"
        '{"series_a_peak_time": "T?", "series_a_peak_value": <int>, "series_b_at_T4": <int>, "table_S03_Q3": <int>, "table_S02_row_sum": <int>}'
    )
    truth = {
        "series_a_peak_time": "T3",
        "series_a_peak_value": 85,
        "series_b_at_T4": 70,
        "table_S03_Q3": 165,
        "table_S02_row_sum": 210 + 195 + 240 + 205,  # 850
    }
    return url, prompt, truth


def build_v4_ui_diff() -> tuple[str, str, dict]:
    """V4: Side-by-side dashboard UI defect diff (3 planted defects on right panel)."""
    img = Image.new("RGB", (1400, 700), (242, 245, 249))
    d = ImageDraw.Draw(img)
    f_t = _font(24)
    f_b = _font(20)

    def draw_panel(ox: int, title: str, cards: list[tuple[str, str, tuple]], btn_text: str):
        d.rounded_rectangle([ox, 20, ox + 650, 670], radius=14, fill=(255, 255, 255), outline=(180, 190, 205), width=2)
        d.rectangle([ox, 20, ox + 650, 76], fill=(32, 46, 72))
        d.text((ox + 20, 34), title, fill=(255, 255, 255), font=f_t)
        cy = 105
        for cid, val, bg in cards:
            d.rounded_rectangle([ox + 26, cy, ox + 624, cy + 96], radius=10, fill=bg, outline=(190, 200, 215), width=2)
            d.text((ox + 46, cy + 16), cid, fill=(60, 70, 90), font=f_b)
            d.text((ox + 46, cy + 52), val, fill=(15, 25, 45), font=f_t)
            cy += 118
        d.rounded_rectangle([ox + 26, 590, ox + 300, 646], radius=8, fill=(37, 99, 235))
        d.text((ox + 52, 606), btn_text, fill=(255, 255, 255), font=f_b)

    left_cards = [
        ("CARD_A: Engine Status", "HEALTHY (0.1.94)", (232, 248, 236)),
        ("CARD_B: Peak VRAM", "21.3 GiB / 23.0 GiB", (240, 246, 255)),
        ("CARD_C: Active Port", "127.0.0.1:8098", (240, 246, 255)),
        ("CARD_D: Prefix Reuse", "98.0%", (240, 246, 255)),
    ]
    # Right panel has 3 defects: CARD_A status changed to DEGRADED (red tint), CARD_C port wrong 8095, CTA_BTN label changed
    right_cards = [
        ("CARD_A: Engine Status", "DEGRADED (0.1.94)", (254, 232, 232)),
        ("CARD_B: Peak VRAM", "21.3 GiB / 23.0 GiB", (240, 246, 255)),
        ("CARD_C: Active Port", "127.0.0.1:8095", (240, 246, 255)),
        ("CARD_D: Prefix Reuse", "98.0%", (240, 246, 255)),
    ]
    draw_panel(25, "LEFT (Expected Reference)", left_cards, "CTA_BTN: Deploy Model")
    draw_panel(725, "RIGHT (Actual Candidate)", right_cards, "CTA_BTN: Delete Model")

    url = _to_data_url(img, IMG_DIR / "d4_v4_ui_diff.png")
    prompt = (
        "请对比左右两个监控面板（左为期望基线，右为候选版本），找出右侧与左侧存在差异的**全部组件 ID**（从 `CARD_A`, `CARD_B`, `CARD_C`, `CARD_D`, `CTA_BTN` 中选），并读取右侧对应的新值。\n"
        "只输出一个 JSON 对象：\n"
        '{"diff_ids": ["按字典序排列"], "right_CARD_A_status": "HEALTHY或DEGRADED", "right_CARD_C_port": <int>, "right_CTA_BTN_action": "Deploy或Delete"}'
    )
    truth = {
        "diff_ids": ["CARD_A", "CARD_C", "CTA_BTN"],
        "right_CARD_A_status": "DEGRADED",
        "right_CARD_C_port": 8095,
        "right_CTA_BTN_action": "Delete",
    }
    return url, prompt, truth


def grade_vision(vid: str, resp_text: str, truth: dict) -> dict:
    obj = extract_json(resp_text)
    if not isinstance(obj, dict):
        return {"score": 0.0, "reason": "invalid_json"}
    if vid == "D4.1_terminal":
        keys = list(truth.keys())
        hit = sum(1 for k in keys if str(obj.get(k, "")).strip().lower() == str(truth[k]).strip().lower())
        return {"score": round(100.0 * hit / len(keys), 2), "hits": f"{hit}/{len(keys)}", "got": obj}
    if vid == "D4.2_flowchart":
        pts = 0.0
        if obj.get("shortest_hops_API_to_DB") == truth["shortest_hops_API_to_DB"]:
            pts += 25.0
        if sorted(str(x).upper() for x in (obj.get("nodes_indegree_ge_3") or [])) == truth["nodes_indegree_ge_3"]:
            pts += 25.0
        if obj.get("has_cycle") is truth["has_cycle"]:
            pts += 25.0
        got_c = set(str(x).upper() for x in (obj.get("cycle_nodes") or []))
        exp_c = set(truth["cycle_nodes"])
        if got_c and exp_c:
            pts += 25.0 * (2 * len(got_c & exp_c)) / (len(got_c) + len(exp_c))
        return {"score": round(pts, 2), "got": obj}
    if vid == "D4.3_chart_table":
        pts = 0.0
        if str(obj.get("series_a_peak_time", "")).strip().upper() == truth["series_a_peak_time"]:
            pts += 20.0
        try:
            if abs(float(obj.get("series_a_peak_value", -999)) - truth["series_a_peak_value"]) <= 5.0:
                pts += 20.0
        except Exception:
            pass
        try:
            if abs(float(obj.get("series_b_at_T4", -999)) - truth["series_b_at_T4"]) <= 5.0:
                pts += 20.0
        except Exception:
            pass
        if obj.get("table_S03_Q3") == truth["table_S03_Q3"]:
            pts += 20.0
        if obj.get("table_S02_row_sum") == truth["table_S02_row_sum"]:
            pts += 20.0
        return {"score": round(pts, 2), "got": obj}
    if vid == "D4.4_ui_diff":
        pts = 0.0
        got_ids = set(str(x).strip().upper() for x in (obj.get("diff_ids") or []))
        exp_ids = set(truth["diff_ids"])
        if got_ids and exp_ids:
            pts += 40.0 * (2 * len(got_ids & exp_ids)) / (len(got_ids) + len(exp_ids))
        if str(obj.get("right_CARD_A_status", "")).strip().upper() == truth["right_CARD_A_status"]:
            pts += 20.0
        if obj.get("right_CARD_C_port") == truth["right_CARD_C_port"]:
            pts += 20.0
        if str(obj.get("right_CTA_BTN_action", "")).strip().lower() == truth["right_CTA_BTN_action"].lower():
            pts += 20.0
        return {"score": round(pts, 2), "got": obj}
    return {"score": 0.0}


VISION_TASKS = [
    ("D4.1_terminal", build_v1_terminal),
    ("D4.2_flowchart", build_v2_flowchart),
    ("D4.3_chart_table", build_v3_chart_table),
    ("D4.4_ui_diff", build_v4_ui_diff),
]


def run_suite(session) -> dict:
    if not session.spec.get("has_vision"):
        print(f"  [D4] Skipped (N/A: {session.key} has no vision projector)", flush=True)
        return {"dimension": "D4_vision", "score": None, "status": "N/A_no_vision", "tasks": []}

    results = []
    for vid, builder in VISION_TASKS:
        data_url, prompt, truth = builder()
        resp = session.chat(
            [
                {"role": "system", "content": "你是精准的开发者视觉分析助手，只输出严格合法的 JSON 对象。"},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                },
            ],
            max_tokens=4096,
            temperature=0.0,
            timeout_s=240,
        )
        g = grade_vision(vid, resp.get("content", ""), truth) if resp["status"] == "ok" else {"score": 0.0, "reason": resp.get("error")}
        results.append({
            "id": vid,
            "score": g["score"],
            "grade": g,
            "status": resp["status"],
            "elapsed_s": resp.get("elapsed_s"),
            "vision_ttft_ms": resp.get("ttft_ms"),
            "engine": resp.get("engine"),
        })
        print(f"  [D4] {vid:16s}: score={g['score']:5.1f} | vision_ttft={resp.get('ttft_ms')}ms elapsed={resp.get('elapsed_s')}s", flush=True)

    avg = round(sum(r["score"] for r in results) / len(results), 2)
    avg_ttft = round(sum((r["vision_ttft_ms"] or 0) for r in results) / len(results), 1)
    return {"dimension": "D4_vision", "score": avg, "avg_vision_ttft_ms": avg_ttft, "tasks": results}


def self_test() -> bool:
    ok = True
    for vid, builder in VISION_TASKS:
        url, _, truth = builder()
        g_ref = grade_vision(vid, json.dumps(truth), truth)
        g_bad = grade_vision(vid, "{}", truth)
        print(f"[D4-SELFTEST] {vid}: png_b64_len={len(url)} ref={g_ref['score']} bad={g_bad['score']}")
        if g_ref["score"] != 100.0 or g_bad["score"] != 0.0:
            ok = False
    return ok
