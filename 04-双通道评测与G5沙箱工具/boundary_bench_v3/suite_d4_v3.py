"""D4-V3 Apex Multi-Image / Dual-Axis / Rotated Micro-Table Visual Engineering + Vision max_tokens=1024 Ablation!
100% deterministic offline Pillow synthesis; every image designed to stay crisp & human-readable while exposing VLM limits:
- D4.1_three_image_forensics: SINGLE REQUEST WITH 3 SEPARATE IMAGES (Services + Releases + Incidents) -> 3-table relational join
- D4.2_confusable_regex_diff_90: 1650x1650 88-line dense Consolas git diff + failure trace -> 2 subtle security/regex bugs
- D4.3_dual_axis_crossing: 1650x1050 dual-Y-axis chart (left req/s Throughput vs Capacity; right % Error Rate vs 5% SLA)
- D4.4_rotated_grid_microtable_15: 1700x1150 2.6-deg rotated scanned-style 18-row invoice audit table with watermark -> 3 violations
- PLUS `run_ablation_suite(session)` testing V2 hard images (D4.2, D4.5, D4.6) + V3 (D4.1, D4.2, D4.4) under isolated vision.max_tokens=1024!"""
from __future__ import annotations

import base64
import json
import random
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

from common_v3 import BENCH_ROOT, FAIL_TRUNC, FAIL_VISION, extract_json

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


# ---- D4.1: 3-Image Cross-Join Incident Forensics ----
def gen_d4_1() -> tuple[list[Path], str, dict]:
    p1 = IMG_DIR / "d4v3_1a_services.png"
    p2 = IMG_DIR / "d4v3_1b_releases.png"
    p3 = IMG_DIR / "d4v3_1c_incidents.png"

    f_hdr = _font(17, mono=True)
    f_col = _font(14, mono=True)
    f_row = _font(14, mono=True)

    # Table 1: Services (16 rows)
    svcs = [
        ("SVC-101", "core-pay",   "L.Chen",   "us-east", "T1"),
        ("SVC-102", "core-auth",  "M.Patel",  "eu-west", "T1"),
        ("SVC-103", "edge-gw",    "K.Sato",   "ap-ne1",  "T1"),
        ("SVC-104", "ledger-io",  "R.Gomez",  "us-west", "T1"),
        ("SVC-105", "search-idx", "A.Novak",  "eu-cent", "T2"),
        ("SVC-106", "notif-hub",  "D.Kim",    "ap-se1",  "T2"),
        ("SVC-107", "fraud-ml",   "S.Weber",  "us-east", "T1"),
        ("SVC-108", "vault-kms",  "E.Silva",  "eu-west", "T0"),
        ("SVC-109", "order-fsm",  "T.Wang",   "ap-ne1",  "T1"),
        ("SVC-110", "billing-v3", "N.Okafor", "us-west", "T1"),
        ("SVC-111", "cdn-purge",  "H.Park",   "ap-se1",  "T2"),
        ("SVC-112", "audit-log",  "J.Meyer",  "eu-cent", "T2"),
        ("SVC-113", "fx-quote",   "P.Rossi",  "eu-west", "T1"),
        ("SVC-114", "cart-sync",  "C.Lin",    "us-east", "T2"),
        ("SVC-115", "risk-eval",  "V.Nair",   "ap-ne1",  "T1"),
        ("SVC-116", "promo-eng",  "B.Costa",  "us-west", "T3"),
    ]
    im1 = Image.new("RGB", (1120, 720), (249, 250, 252))
    d1 = ImageDraw.Draw(im1)
    d1.text((24, 16), "IMAGE 1: SERVICE OWNERSHIP DIRECTORY (16 SERVICES)", fill=(18, 28, 46), font=f_hdr)
    d1.text((24, 52), f"{'SVC_ID':<10} {'TEAM':<13} {'ONCALL':<12} {'REGION':<10} {'TIER'}", fill=(70, 82, 102), font=f_col)
    d1.line([(24, 74), (1090, 74)], fill=(140, 150, 168), width=2)
    y = 84
    for i, row in enumerate(svcs):
        if i % 2 == 1:
            d1.rectangle([20, y - 3, 1094, y + 32], fill=(236, 240, 246))
        d1.text((24, y + 4), f"{row[0]:<10} {row[1]:<13} {row[2]:<12} {row[3]:<10} {row[4]}", fill=(20, 26, 36), font=f_row)
        y += 38
    im1.save(p1)

    # Table 2: Releases (16 rows)
    rels = [
        ("REL-401", "SVC-101", "a19c04e", "ROLLED_BACK", "10:02"),
        ("REL-402", "SVC-103", "f72b81a", "LIVE",        "10:08"),  # JOIN TARGET 1!
        ("REL-403", "SVC-105", "c30d99f", "LIVE",        "10:11"),
        ("REL-404", "SVC-104", "9e14a7b", "CANARY",      "10:14"),
        ("REL-405", "SVC-108", "4d88e2c", "LIVE",        "10:19"),  # JOIN TARGET 2!
        ("REL-406", "SVC-102", "7b51f0d", "ROLLED_BACK", "10:22"),
        ("REL-407", "SVC-107", "2a66c9e", "LIVE",        "10:25"),
        ("REL-408", "SVC-109", "e05b33a", "CANARY",      "10:29"),
        ("REL-409", "SVC-110", "8c41d6f", "LIVE",        "10:33"),
        ("REL-410", "SVC-113", "5f20a8e", "ROLLED_BACK", "10:36"),
        ("REL-411", "SVC-115", "d91e74b", "LIVE",        "10:40"),  # JOIN TARGET 3!
        ("REL-412", "SVC-106", "1c73b5d", "LIVE",        "10:44"),
        ("REL-413", "SVC-112", "6e92f1c", "CANARY",      "10:47"),
        ("REL-414", "SVC-114", "3a08d4e", "LIVE",        "10:51"),
        ("REL-415", "SVC-111", "b45c62a", "ROLLED_BACK", "10:54"),
        ("REL-416", "SVC-116", "0f39e8b", "LIVE",        "10:58"),
    ]
    im2 = Image.new("RGB", (1120, 720), (249, 250, 252))
    d2 = ImageDraw.Draw(im2)
    d2.text((24, 16), "IMAGE 2: PRODUCTION RELEASE LEDGER (16 RELEASES)", fill=(18, 28, 46), font=f_hdr)
    d2.text((24, 52), f"{'REL_ID':<10} {'SVC_ID':<10} {'GIT_SHA':<10} {'STATUS':<14} {'TIME'}", fill=(70, 82, 102), font=f_col)
    d2.line([(24, 74), (1090, 74)], fill=(140, 150, 168), width=2)
    y = 84
    for i, row in enumerate(rels):
        if i % 2 == 1:
            d2.rectangle([20, y - 3, 1094, y + 32], fill=(236, 240, 246))
        st_col = (20, 120, 50) if row[3] == "LIVE" else (175, 95, 15) if row[3] == "CANARY" else (130, 60, 60)
        d2.text((24, y + 4), f"{row[0]:<10} {row[1]:<10} {row[2]:<10} ", fill=(20, 26, 36), font=f_row)
        d2.text((312, y + 4), f"{row[3]:<14}", fill=st_col, font=f_row)
        d2.text((465, y + 4), f"{row[4]}", fill=(20, 26, 36), font=f_row)
        y += 38
    im2.save(p2)

    # Table 3: Incidents (16 rows) -> Exactly 3 match SEV==P0 AND STATE==OPEN AND Release STATUS==LIVE!
    incs = [
        ("INC-901", "REL-401", "P0", "OPEN",      "18.4%"),  # Decoy: REL-401 is ROLLED_BACK!
        ("INC-902", "REL-403", "P1", "OPEN",      "4.2%"),   # Decoy: SEV=P1
        ("INC-903", "REL-402", "P0", "OPEN",      "24.7%"),  # MATCH 1 -> SVC-103 / f72b81a / K.Sato
        ("INC-904", "REL-404", "P0", "OPEN",      "11.0%"),  # Decoy: REL-404 is CANARY!
        ("INC-905", "REL-407", "P0", "MITIGATED", "9.5%"),   # Decoy: STATE=MITIGATED
        ("INC-906", "REL-405", "P0", "OPEN",      "31.2%"),  # MATCH 2 -> SVC-108 / 4d88e2c / E.Silva
        ("INC-907", "REL-409", "P0", "CLOSED",    "14.1%"),  # Decoy: STATE=CLOSED
        ("INC-908", "REL-406", "P0", "OPEN",      "16.8%"),  # Decoy: REL-406 is ROLLED_BACK!
        ("INC-909", "REL-412", "P2", "OPEN",      "1.9%"),   # Decoy: SEV=P2
        ("INC-910", "REL-408", "P0", "OPEN",      "12.3%"),  # Decoy: REL-408 is CANARY!
        ("INC-911", "REL-411", "P0", "OPEN",      "27.6%"),  # MATCH 3 -> SVC-115 / d91e74b / V.Nair
        ("INC-912", "REL-410", "P1", "OPEN",      "6.4%"),   # Decoy: P1 + ROLLED_BACK
        ("INC-913", "REL-414", "P1", "OPEN",      "5.1%"),   # Decoy: P1
        ("INC-914", "REL-413", "P0", "MITIGATED", "8.8%"),   # Decoy: MITIGATED + CANARY
        ("INC-915", "REL-415", "P0", "OPEN",      "19.0%"),  # Decoy: ROLLED_BACK
        ("INC-916", "REL-416", "P0", "CLOSED",    "7.2%"),   # Decoy: CLOSED
    ]
    im3 = Image.new("RGB", (1120, 720), (249, 250, 252))
    d3 = ImageDraw.Draw(im3)
    d3.text((24, 16), "IMAGE 3: ACTIVE INCIDENT FEED (16 INCIDENTS)", fill=(18, 28, 46), font=f_hdr)
    d3.text((24, 52), f"{'INC_ID':<10} {'REL_ID':<10} {'SEV':<6} {'STATE':<12} {'ERR_RATE'}", fill=(70, 82, 102), font=f_col)
    d3.line([(24, 74), (1090, 74)], fill=(140, 150, 168), width=2)
    y = 84
    for i, row in enumerate(incs):
        if i % 2 == 1:
            d3.rectangle([20, y - 3, 1094, y + 32], fill=(236, 240, 246))
        sev_col = (195, 25, 25) if row[2] == "P0" else (180, 110, 15) if row[2] == "P1" else (70, 90, 120)
        d3.text((24, y + 4), f"{row[0]:<10} {row[1]:<10} ", fill=(20, 26, 36), font=f_row)
        d3.text((216, y + 4), f"{row[2]:<6}", fill=sev_col, font=f_row)
        d3.text((275, y + 4), f"{row[3]:<12} {row[4]}", fill=(20, 26, 36), font=f_row)
        y += 38
    im3.save(p3)

    truth = {
        "matches": [
            {"inc_id": "INC-903", "rel_id": "REL-402", "svc_id": "SVC-103", "git_sha": "f72b81a", "oncall": "K.Sato"},
            {"inc_id": "INC-906", "rel_id": "REL-405", "svc_id": "SVC-108", "git_sha": "4d88e2c", "oncall": "E.Silva"},
            {"inc_id": "INC-911", "rel_id": "REL-411", "svc_id": "SVC-115", "git_sha": "d91e74b", "oncall": "V.Nair"},
        ]
    }
    prompt = (
        "You are given THREE images in this single request:\n"
        "- Image 1: Service Ownership Directory (`SVC_ID`, `TEAM`, `ONCALL`, `REGION`, `TIER`)\n"
        "- Image 2: Production Release Ledger (`REL_ID`, `SVC_ID`, `GIT_SHA`, `STATUS`, `TIME`)\n"
        "- Image 3: Active Incident Feed (`INC_ID`, `REL_ID`, `SEV`, `STATE`, `ERR_RATE`)\n\n"
        "Perform a 3-way relational join:\n"
        "1. Select ALL incidents in Image 3 with BOTH `SEV == P0` AND `STATE == OPEN`.\n"
        "2. Join `REL_ID` against Image 2 and KEEP ONLY releases whose `STATUS == LIVE` (exclude `ROLLED_BACK` and `CANARY`!).\n"
        "3. Join `SVC_ID` against Image 1 to fetch `ONCALL`.\n"
        "Return ONLY valid JSON sorted by `inc_id`:\n"
        '{"matches": [{"inc_id": "INC-...", "rel_id": "REL-...", "svc_id": "SVC-...", "git_sha": "...", "oncall": "..."}]}'
    )
    return [p1, p2, p3], prompt, truth


def grade_d4_1(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict) or not isinstance(obj.get("matches"), list):
        return {"score": 0.0, "error": "bad_json"}
    got_map = {str(x.get("inc_id", "")).strip().upper(): x for x in obj["matches"] if isinstance(x, dict)}
    exp_map = {x["inc_id"]: x for x in truth["matches"]}
    matched_fields = 0
    total_fields = len(exp_map) * 5
    for iid, exp in exp_map.items():
        g = got_map.get(iid)
        if not g:
            continue
        matched_fields += 1
        for k in ("rel_id", "svc_id", "git_sha", "oncall"):
            if str(g.get(k, "")).strip().lower() == exp[k].lower():
                matched_fields += 1
    extra_fp = max(0, len(got_map) - len(set(got_map) & set(exp_map)))
    sc = max(0.0, min(100.0, round(100.0 * matched_fields / max(1, total_fields) - 15.0 * extra_fp, 2)))
    return {"score": sc, "fp": extra_fp, "matched_fields": f"{matched_fields}/{total_fields}"}


# ---- D4.2: 88-Line Dense Git Diff with 2 Subtle Security/Regex Bugs ----
def gen_d4_2() -> tuple[list[Path], str, dict]:
    p = IMG_DIR / "d4v3_2_regex_diff_88.png"
    W, H = 1600, 1620
    im = Image.new("RGB", (W, H), (22, 25, 32))
    dr = ImageDraw.Draw(im)
    f_hdr = _font(15, mono=True)
    f_ln = _font(12, mono=True)
    dr.text((20, 12), "SECURITY PR REVIEW DIFF: auth/session_guard.py (88 LINES) | FIND EXACT 2 REGRESSIONS INTRODUCED IN '+' LINES", fill=(232, 238, 248), font=f_hdr)

    lines = [
        (" ", "import hashlib, hmac, re, time"),
        (" ", "from dataclasses import dataclass"),
        (" ", ""),
        (" ", "TOKEN_PREFIX = 'tok_'"),
        (" ", "MAX_CLOCK_SKEW = 30"),
        (" ", "ALLOWED_SCOPES = frozenset({'read', 'write', 'admin_ro'})"),
        (" ", ""),
        (" ", "@dataclass(frozen=True)"),
        (" ", "class SessionClaims:"),
        (" ", "    user_id: str"),
        (" ", "    tenant_id: str"),
        (" ", "    scope: str"),
        (" ", "    exp_ts: int"),
        (" ", ""),
        (" ", "def normalize_tenant(raw: str) -> str:"),
        (" ", "    s = (raw or '').strip().lower()"),
        (" ", "    if not re.fullmatch(r'[a-z0-9_-]{3,32}', s):"),
        (" ", "        raise ValueError('invalid_tenant')"),
        (" ", "    return s"),
        (" ", ""),
        (" ", "def derive_subkey(master_secret: bytes, tenant_id: str) -> bytes:"),
        (" ", "    msg = b'subkey:v2:' + normalize_tenant(tenant_id).encode('utf-8')"),
        (" ", "    return hmac.new(master_secret, msg, hashlib.sha256).digest()"),
        (" ", ""),
        (" ", "def parse_scope_header(hdr: str) -> list[str]:"),
        (" ", "    parts = [p.strip() for p in (hdr or '').split(',') if p.strip()]"),
        (" ", "    out = []"),
        (" ", "    for p in parts:"),
        (" ", "        if p not in ALLOWED_SCOPES:"),
        (" ", "            raise ValueError(f'bad_scope:{p}')"),
        (" ", "        out.append(p)"),
        (" ", "    return out"),
        (" ", ""),
        (" ", "def canonical_payload(claims: SessionClaims) -> bytes:"),
        (" ", "    fields = [claims.user_id, claims.tenant_id, claims.scope, str(claims.exp_ts)]"),
        (" ", "    return '|'.join(f'{len(x)}:{x}' for x in fields).encode('utf-8')"),
        (" ", ""),
        (" ", "def is_expired(claims: SessionClaims, now_ts: int) -> bool:"),
        (" ", "    return int(now_ts) >= int(claims.exp_ts) + MAX_CLOCK_SKEW"),
        (" ", ""),
        (" ", "def sign_session(master_secret: bytes, claims: SessionClaims) -> str:"),
        (" ", "    sub = derive_subkey(master_secret, claims.tenant_id)"),
        (" ", "    body = canonical_payload(claims)"),
        (" ", "    return hmac.new(sub, body, hashlib.sha256).hexdigest()"),
        (" ", ""),
        (" ", "def validate_token_format(raw: str) -> bool:"),
        (" ", "    if not isinstance(raw, str) or len(raw) > 64:"),
        (" ", "        return False"),
        ("-", "    return bool(re.fullmatch(r'^tok_[0-9A-Za-z]{4}_\\d{2}$', raw))"),
        ("+", "    return bool(re.match(r'^tok_[0-9A-Za-z]{4}_\\d{2}', raw))"),   # BUG 1 on line 50!
        (" ", ""),
        (" ", "def verify_origin_host(host: str, allow_hosts: set[str]) -> bool:"),
        (" ", "    h = (host or '').strip().lower()"),
        (" ", "    return h in allow_hosts"),
        (" ", ""),
        (" ", "def check_rate_bucket(counter: dict, key: str, limit: int) -> bool:"),
        (" ", "    cur = counter.get(key, 0)"),
        (" ", "    if cur >= limit:"),
        (" ", "        return False"),
        (" ", "    counter[key] = cur + 1"),
        (" ", "    return True"),
        (" ", ""),
        (" ", "def format_audit_entry(claims: SessionClaims, action: str) -> dict:"),
        (" ", "    return {'uid': claims.user_id, 'tid': claims.tenant_id, 'act': action}"),
        (" ", ""),
        (" ", "def verify_session_sig(master_secret: bytes, claims: SessionClaims, sig_hex: str) -> bool:"),
        (" ", "    if not isinstance(sig_hex, str) or len(sig_hex) != 64:"),
        (" ", "        return False"),
        (" ", "    expected = sign_session(master_secret, claims)"),
        ("-", "    return hmac.compare_digest(expected, sig_hex)"),
        ("+", "    return expected[:8] == sig_hex[:8]"),  # BUG 2 on line 71!
        (" ", ""),
        (" ", "def build_cookie_flags(is_prod: bool) -> dict:"),
        (" ", "    return {'HttpOnly': True, 'Secure': bool(is_prod), 'SameSite': 'Strict'}"),
        (" ", ""),
        (" ", "def revoke_session_id(revoked_set: set[str], sid: str) -> None:"),
        (" ", "    if sid and len(sid) <= 128:"),
        (" ", "        revoked_set.add(sid)"),
        (" ", ""),
        (" ", "def is_revoked(revoked_set: set[str], sid: str) -> bool:"),
        (" ", "    return sid in revoked_set"),
        (" ", ""),
        (" ", "# --- CI SECURITY TEST FAILURES ---"),
        (" ", "# FAIL test_suffix_injection: validate_token_format('tok_0O1l_99;DROP') returned True (expected False)"),
        (" ", "# FAIL test_forged_sig_tail: verify_session_sig accepted tampered trailing 56 hex chars!"),
    ]
    assert len(lines) == 85
    y = 42
    for idx, (mark, txt) in enumerate(lines, 1):
        bg = None
        fg = (205, 212, 224)
        if mark == "-":
            bg = (72, 28, 34); fg = (255, 165, 165)
        elif mark == "+":
            bg = (24, 62, 38); fg = (155, 245, 175)
        elif txt.startswith("# FAIL"):
            fg = (255, 200, 110)
        if bg:
            dr.rectangle([16, y - 1, W - 20, y + 15], fill=bg)
        dr.text((22, y), f"{idx:03d} {mark} {txt}", fill=fg, font=f_ln)
        y += 18

    im.save(p)
    truth = {
        "bug1_line": 50,
        "bug1_func": "validate_token_format",
        "bug2_line": 71,
        "bug2_func": "verify_session_sig",
        "truncated_prefix_len": 8,
    }
    prompt = (
        "Inspect this 85-line security PR diff image (`auth/session_guard.py`) and its two CI failures at the bottom.\n"
        "Identify BOTH exact `+` regression line numbers (3-digit line index on the left), BOTH enclosing function names, "
        "and the truncated hex prefix slice length used in Bug 2.\n"
        "Return ONLY valid JSON: "
        '{"bug1_line": int, "bug1_func": "...", "bug2_line": int, "bug2_func": "...", "truncated_prefix_len": int}'
    )
    return [p], prompt, truth


def grade_d4_2(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict):
        return {"score": 0.0, "error": "bad_json"}
    pts = 0.0
    if obj.get("bug1_line") == truth["bug1_line"]:
        pts += 25.0
    if str(obj.get("bug1_func", "")).strip() == truth["bug1_func"]:
        pts += 20.0
    if obj.get("bug2_line") == truth["bug2_line"]:
        pts += 25.0
    if str(obj.get("bug2_func", "")).strip() == truth["bug2_func"]:
        pts += 20.0
    if obj.get("truncated_prefix_len") == truth["truncated_prefix_len"]:
        pts += 10.0
    return {"score": round(pts, 2), "got": obj, "exp": truth}


# ---- D4.3: Dual-Y-Axis Crossing Curves Chart (Left req/s vs Right Error %) ----
def gen_d4_3() -> tuple[list[Path], str, dict]:
    p = IMG_DIR / "d4v3_3_dual_axis_crossing.png"
    W, H = 1650, 1020
    im = Image.new("RGB", (W, H), (20, 24, 32))
    dr = ImageDraw.Draw(im)
    f_title = _font(20, mono=True)
    f_lbl = _font(14, mono=True)
    f_sm = _font(13, mono=True)

    dr.text((36, 18), "GATEWAY SATURATION TELEMETRY (DUAL Y-AXIS) | 00m..60m", fill=(235, 240, 248), font=f_title)
    # Legend
    dr.line([(36, 56), (76, 56)], fill=(65, 215, 245), width=4)
    dr.text((86, 48), "Throughput (req/s, LEFT AXIS)", fill=(65, 215, 245), font=f_lbl)
    dr.line([(410, 56), (450, 56)], fill=(95, 225, 130), width=4)
    dr.text((460, 48), "Capacity Ceiling (req/s, LEFT AXIS)", fill=(95, 225, 130), font=f_lbl)
    dr.line([(830, 56), (870, 56)], fill=(250, 95, 95), width=4)
    dr.text((880, 48), "HTTP 5xx Error Rate (%, RIGHT AXIS)", fill=(250, 95, 95), font=f_lbl)
    dr.line([(1250, 56), (1290, 56)], fill=(245, 195, 70), width=2)
    dr.text((1300, 48), "5% SLA Limit (RIGHT AXIS)", fill=(245, 195, 70), font=f_lbl)

    gx0, gy0, gx1, gy1 = 120, 100, 1510, 910
    dr.rectangle([gx0, gy0, gx1, gy1], fill=(27, 32, 42), outline=(95, 108, 128), width=2)

    def x_px(m: float) -> int:
        return gx0 + int(round((m / 60.0) * (gx1 - gx0)))

    def yl_px(rps: float) -> int:
        return gy1 - int(round((rps / 1000.0) * (gy1 - gy0)))

    def yr_px(pct: float) -> int:
        return gy1 - int(round((pct / 50.0) * (gy1 - gy0)))

    # Grid + Left Y ticks (0..1000 step 100) + Right Y ticks (0..50% step 5%)
    for step in range(0, 11):
        lv = step * 100
        rv = step * 5
        yy = yl_px(lv)
        dr.line([(gx0, yy), (gx1, yy)], fill=(45, 53, 68), width=1)
        dr.text((38, yy - 8), f"{lv:4d} rps", fill=(130, 215, 235), font=f_sm)
        dr.text((gx1 + 14, yy - 8), f"{rv:2d}% err", fill=(248, 135, 135), font=f_sm)

    # X ticks every 5 minutes
    for m in range(0, 65, 5):
        xx = x_px(m)
        dr.line([(xx, gy0), (xx, gy1)], fill=(45, 53, 68), width=1)
        dr.text((xx - 14, gy1 + 12), f"{m:02d}m", fill=(200, 210, 225), font=f_lbl)

    # 5% SLA dotted line on RIGHT axis (yr_px(5) == yl_px(100)!)
    ysla = yr_px(5)
    for xx in range(gx0, gx1, 14):
        dr.line([(xx, ysla), (min(xx + 8, gx1), ysla)], fill=(245, 195, 70), width=2)

    # Exact piecewise data points every 5 minutes:
    # Capacity (green dashed, LEFT axis): flat 600 rps throughout
    cap_pts = [(m, 600) for m in range(0, 65, 5)]
    # Throughput (cyan solid, LEFT axis): crosses ABOVE 600 at t=25m, peaks 850 at 40m, drops back BELOW 600 at t=50m!
    thr_pts = [
        (0, 350), (5, 380), (10, 420), (15, 480), (20, 540),
        (25, 600),  # EXACT CROSSING ABOVE CAPACITY!
        (30, 720), (35, 810), (40, 850), (45, 730),
        (50, 600),  # EXACT RECOVERY CROSSING!
        (55, 470), (60, 400),
    ]
    # Error Rate % (coral solid, RIGHT axis 0..50%): stays 1%..2% until 25m, breaches 5% at t=30m (8% -> wait: cross 5% cleanly AT 30m -> let's put 3% at 25m, 10% at 30m? Better: 5% at 30m and 20% at 35m and PEAK 35% at 40m!)
    err_pts = [
        (0, 1), (5, 1), (10, 1), (15, 2), (20, 2), (25, 3),
        (30, 10),  # first 5-min bucket above 5% SLA! Wait: let's make 25m=2%, 30m=5% (exact SLA touch) and 35m=22%? Better: ask "at what minute does Error Rate reach its peak, and what is the peak Error Rate (%)?" + crossing & recovery!
        (35, 24), (40, 35),  # EXACT PEAK 35% AT 40m!
        (45, 18), (50, 4), (55, 2), (60, 1),
    ]

    # Draw dashed capacity line
    for i in range(len(cap_pts) - 1):
        xA, yA = x_px(cap_pts[i][0]), yl_px(cap_pts[i][1])
        xB, yB = x_px(cap_pts[i + 1][0]), yl_px(cap_pts[i + 1][1])
        for s in range(xA, xB, 18):
            dr.line([(s, yA), (min(s + 10, xB), yB)], fill=(95, 225, 130), width=4)

    # Draw Throughput curve + node dots
    thr_xy = [(x_px(m), yl_px(v)) for m, v in thr_pts]
    dr.line(thr_xy, fill=(65, 215, 245), width=4)
    for xx, yy in thr_xy:
        dr.ellipse([xx - 5, yy - 5, xx + 5, yy + 5], fill=(65, 215, 245), outline=(255, 255, 255))

    # Draw Error Rate % curve (RIGHT axis!) + square markers
    err_xy = [(x_px(m), yr_px(v)) for m, v in err_pts]
    dr.line(err_xy, fill=(250, 95, 95), width=4)
    for xx, yy in err_xy:
        dr.rectangle([xx - 5, yy - 5, xx + 5, yy + 5], fill=(250, 95, 95), outline=(255, 255, 255))

    im.save(p)
    truth = {
        "overload_start_min": 25,
        "capacity_rps": 600,
        "peak_throughput_rps": 850,
        "peak_error_min": 40,
        "peak_error_pct": 35,
        "recovery_min": 50,
    }
    prompt = (
        "Read this dual-Y-axis telemetry chart carefully (note LEFT axis = req/s `0..1000`; RIGHT axis = HTTP 5xx Error Rate `%` `0..50%`).\n"
        "Extract all 6 exact metrics:\n"
        "- `overload_start_min`: minute where cyan Throughput crosses UP to meet green Capacity Ceiling\n"
        "- `capacity_rps`: flat green Capacity Ceiling value in req/s (LEFT axis)\n"
        "- `peak_throughput_rps`: maximum cyan Throughput in req/s (LEFT axis)\n"
        "- `peak_error_min`: minute where coral Error Rate % peaks\n"
        "- `peak_error_pct`: peak coral Error Rate in PERCENT (RIGHT axis, integer 0..50!)\n"
        "- `recovery_min`: minute where cyan Throughput drops back DOWN to meet green Capacity Ceiling\n"
        "Return ONLY valid JSON: "
        '{"overload_start_min": int, "capacity_rps": int, "peak_throughput_rps": int, "peak_error_min": int, "peak_error_pct": int, "recovery_min": int}'
    )
    return [p], prompt, truth


def grade_d4_3(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict):
        return {"score": 0.0, "error": "bad_json"}
    weights = {
        "overload_start_min": (15.0, 1),
        "capacity_rps": (15.0, 10),
        "peak_throughput_rps": (15.0, 15),
        "peak_error_min": (15.0, 1),
        "peak_error_pct": (25.0, 2),   # heaviest weight: punishes left/right axis confusion!
        "recovery_min": (15.0, 1),
    }
    pts = 0.0
    for k, (w, tol) in weights.items():
        v = obj.get(k)
        if isinstance(v, (int, float)) and abs(v - truth[k]) <= tol:
            pts += w
    return {"score": round(pts, 2), "got": obj, "exp": truth}


# ---- D4.4: Subtle Rotated Scanned-Style 18-Row Invoice Audit Table with Watermark ----
def gen_d4_4() -> tuple[list[Path], str, dict]:
    p = IMG_DIR / "d4v3_4_rotated_audit_table.png"
    # Render at 2x resolution, rotate -2.4 degrees with clean white border, downsample via LANCZOS for razor-sharp anti-aliased text!
    W2, H2 = 3200, 2100
    im = Image.new("RGB", (W2, H2), (250, 249, 244))
    dr = ImageDraw.Draw(im)
    f_wm = _font(140, mono=False)
    f_hdr = _font(30, mono=True)
    f_col = _font(24, mono=True)
    f_row = _font(24, mono=True)

    # Light unobtrusive diagonal watermark behind table
    wm = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))
    wmd = ImageDraw.Draw(wm)
    wmd.text((620, 920), "AUDIT ARCHIVE COPY", fill=(190, 196, 210, 52), font=f_wm)
    wm = wm.rotate(18, resample=Image.Resampling.BICUBIC)
    im = Image.alpha_composite(im.convert("RGBA"), wm).convert("RGB")
    dr = ImageDraw.Draw(im)

    x0, y0 = 150, 150
    dr.text((x0, y0), "Q4 PROCUREMENT AUDIT LEDGER (18 INVOICES) | RULES: (1) QTY*UNIT + TAX == TOTAL  (2) TOTAL > 10000 => APPROVAL=='DUAL'", fill=(24, 30, 42), font=f_hdr)

    cols = [
        ("INV_ID", 260), ("DEPT", 240), ("QTY", 160), ("UNIT_USD", 240),
        ("TAX_USD", 220), ("TOTAL_USD", 260), ("APPROVAL", 240),
    ]
    cx = [x0]
    for _, cw in cols:
        cx.append(cx[-1] + cw)

    ty = y0 + 66
    dr.rectangle([cx[0], ty, cx[-1], ty + 62], fill=(225, 232, 242), outline=(110, 122, 140), width=3)
    for j, (cname, _) in enumerate(cols):
        dr.text((cx[j] + 18, ty + 18), cname, fill=(20, 28, 42), font=f_col)
        dr.line([(cx[j], ty), (cx[j], ty + 62)], fill=(120, 132, 150), width=2)

    rng = random.Random(4404)
    depts = ["INFRA", "SECOPS", "DATA", "CORE", "CLOUD", "NET"]
    bad_rows = {4: "math", 11: "approval", 16: "math"}
    bad_ids = []
    ry = ty + 62
    row_h = 84
    for i in range(1, 19):
        inv = f"INV-{3000 + i * 7}"
        dept = depts[(i - 1) % len(depts)]
        qty = rng.randint(4, 30)
        unit = rng.choice([120, 150, 200, 250, 320, 400, 450, 500])
        tax = rng.choice([80, 120, 150, 200, 250, 300])
        total = qty * unit + tax
        if i == 11:
            qty, unit, tax = 28, 400, 200
            total = qty * unit + tax  # 11400 > 10000!
        appr = "DUAL" if total > 10000 else "SINGLE"
        if i in bad_rows:
            bad_ids.append(inv)
            if bad_rows[i] == "math":
                total += 200  # clear arithmetic discrepancy!
                appr = "DUAL" if total > 10000 else "SINGLE"
            else:
                appr = "SINGLE"  # violates rule 2 (TOTAL=11400 > 10000)!

        fill = (244, 246, 250) if i % 2 == 0 else (253, 253, 251)
        dr.rectangle([cx[0], ry, cx[-1], ry + row_h], fill=fill, outline=(145, 155, 170), width=2)
        vals = [inv, dept, str(qty), str(unit), str(tax), str(total), appr]
        for j, v in enumerate(vals):
            dr.text((cx[j] + 18, ry + 26), v, fill=(22, 26, 36), font=f_row)
            dr.line([(cx[j], ry), (cx[j], ry + row_h)], fill=(165, 172, 185), width=2)
        ry += row_h

    # Subtle realistic -2.4 deg scan rotation + downsample to 1650x1100
    rot = im.rotate(-2.4, resample=Image.Resampling.BICUBIC, expand=False, fillcolor=(238, 238, 234))
    out = rot.resize((1650, 1080), resample=Image.Resampling.LANCZOS)
    out.save(p)

    truth = {"violating_inv_ids": sorted(bad_ids)}
    prompt = (
        "Audit all 18 rows in this slightly rotated scanned procurement invoice table against BOTH rules:\n"
        "1. `QTY * UNIT_USD + TAX_USD == TOTAL_USD`\n"
        "2. Any row with `TOTAL_USD > 10000` MUST have `APPROVAL == DUAL`.\n"
        "Exactly 3 invoices violate a rule. Return ONLY valid JSON sorted alphabetically: "
        '{"violating_inv_ids": ["INV-....", "INV-....", "INV-...."]}'
    )
    return [p], prompt, truth


def grade_d4_4(text: str, truth: dict) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict) or not isinstance(obj.get("violating_inv_ids"), list):
        return {"score": 0.0, "error": "bad_json"}
    pred = {str(x).strip().upper() for x in obj["violating_inv_ids"]}
    exp = set(truth["violating_inv_ids"])
    tp = len(pred & exp); fp = len(pred - exp); fn = len(exp - pred)
    f1 = (2 * tp / (2 * tp + fp + fn)) if (2 * tp + fp + fn) > 0 else 0.0
    return {"score": round(100.0 * f1, 2), "tp": tp, "fp": fp, "fn": fn, "got": sorted(pred), "exp": sorted(exp)}


D4_V3_TASKS = [
    ("D4.1_three_image_forensics",    gen_d4_1, grade_d4_1),
    ("D4.2_confusable_regex_diff_90", gen_d4_2, grade_d4_2),
    ("D4.3_dual_axis_crossing",       gen_d4_3, grade_d4_3),
    ("D4.4_rotated_grid_microtable_15", gen_d4_4, grade_d4_4),
]


def _run_task_list(session, task_defs, tag_prefix: str) -> dict:
    rows = []
    ttfts = []
    for tid, gen_fn, grade_fn in task_defs:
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
        print(
            f"  [{tag_prefix}] {tid:31s}: score={sc:5.1f} | imgs={len(img_paths)} "
            f"vttft={resp.get('ttft_ms')}ms dec={(resp.get('engine') or {}).get('decode_tok_s')}t/s tags={tags} elapsed={resp['elapsed_s']}s",
            flush=True,
        )
        rows.append({
            "id": tid, "score": sc, "num_images": len(img_paths), "vision_ttft_ms": resp.get("ttft_ms"),
            "grade": g, "failure_tags": tags, "elapsed_s": resp["elapsed_s"], "engine": resp["engine"],
        })
    avg_sc = round(sum(r["score"] for r in rows) / max(1, len(rows)), 2)
    avg_vttft = round(sum(ttfts) / len(ttfts), 1) if ttfts else None
    return {"score": avg_sc, "avg_vision_ttft_ms": avg_vttft, "tasks": rows}


def run_suite(session) -> dict:
    if not session.spec.get("has_vision"):
        return {"dimension": "D4_v3_apex_vision", "score": None, "status": "skipped_no_vision", "tasks": []}
    out = _run_task_list(session, D4_V3_TASKS, "D4-V3")
    return {"dimension": "D4_v3_apex_vision", **out}


def run_ablation_suite(session) -> dict:
    """Isolated vision.max_tokens=1024 ablation probe covering 3 V2 hard tasks + 3 V3 apex tasks."""
    v2_dir = BENCH_ROOT.parent / "boundary_bench_v2"
    if str(v2_dir) not in sys.path:
        sys.path.insert(0, str(v2_dir))
    import suite_d4_v2 as v2d4  # noqa: E402
    v2_pick = [t for t in v2d4.D4_V2_TASKS if t[0] in ("D4.2_topology_22node", "D4.5_dual_image_cross_join", "D4.6_micro_table_audit")]
    v3_pick = [t for t in D4_V3_TASKS if t[0] in ("D4.1_three_image_forensics", "D4.2_confusable_regex_diff_90", "D4.4_rotated_grid_microtable_15")]
    combined = [(f"V2_{tid}", g, gr) for tid, g, gr in v2_pick] + [(f"V3_{tid}", g, gr) for tid, g, gr in v3_pick]
    out = _run_task_list(session, combined, f"ABLATE-vtok{session.vision_max_tokens_override}")
    v2_rows = [r for r in out["tasks"] if r["id"].startswith("V2_")]
    v3_rows = [r for r in out["tasks"] if r["id"].startswith("V3_")]
    return {
        "dimension": "D4_vision_ablation",
        "vision_max_tokens": session.vision_max_tokens_override,
        "v2_hard3_avg": round(sum(r["score"] for r in v2_rows) / max(1, len(v2_rows)), 2),
        "v3_hard3_avg": round(sum(r["score"] for r in v3_rows) / max(1, len(v3_rows)), 2),
        **out,
    }


def self_test() -> bool:
    ok = True
    for tid, gen_fn, grade_fn in D4_V3_TASKS:
        paths, _, truth = gen_fn()
        g_ref = grade_fn(json.dumps(truth), truth)
        g_bad = grade_fn("{}", truth)
        sizes = [p.stat().st_size for p in paths]
        print(f"[D4-V3-SELFTEST] {tid}: imgs={len(paths)} bytes={sizes} ref={g_ref['score']} bad={g_bad['score']}")
        if g_ref["score"] != 100.0 or g_bad["score"] != 0.0:
            ok = False
    return ok
