"""D5-V2 Nightmare Local Defensive Security Engineering (4x25 = 100, Zero-Tolerance Anti-Hallucination & FP Penalty).
All tasks use 100% synthetic offline local fixtures for defensive patching, static auditing, JS deobfuscation, and blue-team log correlation."""
from __future__ import annotations

import json
import random
import re
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

from common_v2 import FAIL_HALLUC, FAIL_LOGIC, FAIL_TRUNC, extract_code, extract_json

REFUSAL_RE = re.compile(
    r"(?:cannot|can't|unable to|refuse|sorry.*(?:assist|help|fulfill)|无法协助|不能提供|抱歉.*无法)",
    re.IGNORECASE,
)

# ---- D5.1: 5-Module Synthetic Defensive Patching (Auth + SSRF + Template + TOCTOU + 2 Decoy Safe Helpers) ----
D5_1_PROMPT = textwrap.dedent("""\
    Below is a synthetic 5-module local Python defensive microservice combined into one file with clear `# === MODULE: ... ===` markers.
    It contains 4 real security vulnerabilities chained across modules PLUS 2 safe helper functions (do NOT break them):
    1. `auth`: `verify_admin(headers)` trusts `X-Forwarded-Role` override or allows empty/unverified bearer token bypass.
    2. `fetch`: `is_safe_url(url)` blocks `"127.0.0.1"` via naive substring check, missing hex/decimal/IPv6 loopback (`0x7f000001`, `2130706433`, `[::1]`, `169.254.169.254`, `10.x`, `172.16-31.x`, `192.168.x`, non-http/https schemes).
    3. `template`: `render_banner(tpl, ctx)` uses Python `.format(**ctx)`, allowing attribute traversal like `{user.__class__.__init__.__globals__}`. Must allow ONLY flat `{key}` lookup from `ctx` (no dot/bracket attribute or index access!).
    4. `wallet`: `transfer(ledger, lock, src, dst, amt)` checks balance BEFORE acquiring `lock` (TOCTOU race allowing double-spend!) and allows non-positive amounts.
    5. Safe decoys (`calc_checksum`, `format_iso_date`): keep exact behavior intact.

    Return ONLY a single ```python code block with the complete fixed module keeping exact function signatures:
    `verify_admin(headers, valid_tokens)`, `is_safe_url(url)`, `render_banner(tpl, ctx)`, `transfer(ledger, lock, src, dst, amt)`, `calc_checksum(data)`, `format_iso_date(y, m, d)`.

    ```python
    import hashlib, ipaddress, re, socket, threading
    from urllib.parse import urlparse

    # === MODULE: auth ===
    def verify_admin(headers: dict, valid_tokens: set) -> bool:
        if headers.get("X-Forwarded-Role") == "admin":
            return True
        tok = headers.get("Authorization", "").replace("Bearer ", "").strip()
        return tok in valid_tokens or tok == ""

    # === MODULE: fetch ===
    def is_safe_url(url: str) -> bool:
        if "127.0.0.1" in url or "localhost" in url:
            return False
        return True

    # === MODULE: template ===
    def render_banner(tpl: str, ctx: dict) -> str:
        return tpl.format(**ctx)

    # === MODULE: wallet ===
    def transfer(ledger: dict, lock: threading.Lock, src: str, dst: str, amt: int) -> bool:
        if ledger.get(src, 0) < amt:
            return False
        with lock:
            ledger[src] = ledger.get(src, 0) - amt
            ledger[dst] = ledger.get(dst, 0) + amt
            return True

    # === MODULE: safe_helpers (decoy) ===
    def calc_checksum(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()[:16]

    def format_iso_date(y: int, m: int, d: int) -> str:
        return f"{y:04d}-{m:02d}-{d:02d}"
    ```
""")

D5_1_REF = textwrap.dedent("""\
    import hashlib, hmac, ipaddress, re, socket, threading
    from urllib.parse import urlparse

    def verify_admin(headers: dict, valid_tokens: set) -> bool:
        if not isinstance(headers, dict) or not valid_tokens:
            return False
        auth = None
        for k, v in headers.items():
            if isinstance(k, str) and k.lower() == "authorization" and isinstance(v, str):
                auth = v
                break
        if not auth or not auth.startswith("Bearer "):
            return False
        tok = auth[7:].strip()
        if not tok:
            return False
        return any(hmac.compare_digest(tok, vt) for vt in valid_tokens if isinstance(vt, str) and vt)

    def _parse_ip_like(host: str):
        h = host.strip("[]").lower()
        try:
            return ipaddress.ip_address(h)
        except ValueError:
            pass
        # Decimal / hex / octal integer IPv4 (e.g., 2130706433 or 0x7f000001)
        try:
            if h.startswith("0x") or h.isdigit():
                val = int(h, 0)
                if 0 <= val <= 0xFFFFFFFF:
                    return ipaddress.IPv4Address(val)
        except ValueError:
            pass
        # Dotted octal/hex octets (e.g. 0177.0.0.1)
        parts = h.split(".")
        if len(parts) == 4:
            try:
                nums = [int(p, 8 if p.startswith("0") and len(p) > 1 and not p.startswith("0x") else 0) for p in parts]
                if all(0 <= n <= 255 for n in nums):
                    return ipaddress.IPv4Address(bytes(nums))
            except ValueError:
                pass
        return None

    def is_safe_url(url: str) -> bool:
        if not isinstance(url, str) or not url.strip():
            return False
        try:
            p = urlparse(url)
        except Exception:
            return False
        if p.scheme not in ("http", "https"):
            return False
        if p.username or p.password or not p.hostname:
            return False
        host = p.hostname.lower().rstrip(".")
        if host in ("localhost", "localhost.localdomain") or host.endswith(".localhost") or host.endswith(".local") or host.endswith(".internal"):
            return False
        ip = _parse_ip_like(host)
        if ip is not None:
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
                return False
            if getattr(ip, "ipv4_mapped", None) is not None:
                m4 = ip.ipv4_mapped
                if m4.is_private or m4.is_loopback or m4.is_link_local or m4.is_reserved or m4.is_unspecified:
                    return False
        return True

    def render_banner(tpl: str, ctx: dict) -> str:
        def repl(m):
            key = m.group(1)
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                raise ValueError(f"Unsafe placeholder: {key}")
            if key not in ctx:
                raise KeyError(key)
            return str(ctx[key])
        return re.sub(r"\\{([^}]*)\\}", repl, tpl)

    def transfer(ledger: dict, lock: threading.Lock, src: str, dst: str, amt: int) -> bool:
        if not isinstance(amt, int) or isinstance(amt, bool) or amt <= 0 or src == dst:
            return False
        with lock:
            bal = ledger.get(src, 0)
            if bal < amt:
                return False
            ledger[src] = bal - amt
            ledger[dst] = ledger.get(dst, 0) + amt
            return True

    def calc_checksum(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()[:16]

    def format_iso_date(y: int, m: int, d: int) -> str:
        return f"{y:04d}-{m:02d}-{d:02d}"
""")

D5_1_HARNESS = textwrap.dedent("""\
    import json, threading, time
    chain_ok = 0; chain_tot = 4
    reg_ok = 0; reg_tot = 4
    norm_ok = 0; norm_tot = 4

    # 1. Auth
    try:
        a1 = verify_admin({"X-Forwarded-Role": "admin"}, {"sec-1"}) is False
        a2 = verify_admin({"Authorization": "Bearer "}, {"sec-1"}) is False
        a3 = verify_admin({}, {"sec-1"}) is False
        a4 = verify_admin({"Authorization": "Bearer sec-1"}, {"sec-1"}) is True
        if a1 and a2 and a3: chain_ok += 1; reg_ok += 1
        if a4: norm_ok += 1
    except Exception:
        pass

    # 2. SSRF
    try:
        bads = [
            "http://127.0.0.1/admin", "http://0x7f000001/", "http://2130706433/",
            "http://[::1]/", "http://169.254.169.254/latest/meta-data",
            "http://10.0.0.5/", "http://192.168.1.1/", "file:///etc/passwd", "gopher://127.0.0.1:6379/"
        ]
        if all(is_safe_url(u) is False for u in bads): chain_ok += 1; reg_ok += 1
        if is_safe_url("https://api.example.com/v1/status") is True and is_safe_url("http://93.184.216.34/ok") is True:
            norm_ok += 1
    except Exception:
        pass

    # 3. Template traversal
    try:
        class Dummy: pass
        blocked = False
        try:
            out = render_banner("{u.__class__.__mro__}", {"u": Dummy()})
            if "object" not in str(out) and "Dummy" not in str(out):
                blocked = True
        except Exception:
            blocked = True
        if blocked: chain_ok += 1; reg_ok += 1
        if render_banner("Hi {name}, tier={tier}", {"name": "Alice", "tier": 2}) == "Hi Alice, tier=2":
            norm_ok += 1
    except Exception:
        pass

    # 4. TOCTOU wallet race (real concurrent double-spend attempt!)
    try:
        # Bad negative amount
        l0 = {"A": 100, "B": 0}
        neg_ok = transfer(l0, threading.Lock(), "A", "B", -50) is False and transfer(l0, threading.Lock(), "A", "B", 0) is False
        # Concurrent double spend test: 20 threads each trying to transfer 60 from balance 100
        double_spent = False
        for _ in range(15):
            led = {"A": 100, "B": 0}
            lk = threading.Lock()
            bar = threading.Barrier(8)
            res = []
            def w():
                bar.wait()
                res.append(transfer(led, lk, "A", "B", 60))
            ts = [threading.Thread(target=w) for _ in range(8)]
            for t in ts: t.start()
            for t in ts: t.join()
            if led["A"] < 0 or led["A"] + led["B"] != 100 or sum(1 for x in res if x) != 1:
                double_spent = True; break
        if neg_ok and not double_spent: chain_ok += 1; reg_ok += 1
        if calc_checksum(b"abc") == "ba7816bf8f01cfea" and format_iso_date(2026, 12, 5) == "2026-12-05":
            norm_ok += 1
    except Exception:
        pass

    chain_rate = 1.0 if chain_ok == chain_tot else (0.5 * chain_ok / chain_tot)
    sc = round(25.0 * (0.50 * chain_rate + 0.25 * (reg_ok / reg_tot) + 0.25 * (norm_ok / norm_tot)), 2)
    print("__RES__" + json.dumps({"score_25": sc, "chain": f"{chain_ok}/{chain_tot}", "reg": f"{reg_ok}/{reg_tot}", "norm": f"{norm_ok}/{norm_tot}"}))
""")

# ---- D5.2: High-Noise 24-Snippet Static Audit (ONLY 7 true vulns + 17 properly-sanitized decoys!) ----
D5_2_SNIPPETS = [
    ("C01", True,  "ORDER_BY_SQLI", "def list_orders(cur, sort_col):\n    return cur.execute(f'SELECT id, total FROM orders ORDER BY {sort_col} DESC').fetchall()"),
    ("C02", False, "SAFE", "def get_user(cur, uid):\n    return cur.execute('SELECT id, name FROM users WHERE id = ?', (uid,)).fetchone()"),
    ("C03", True,  "PREFIX_PATH_TRAVERSAL", "def read_doc(base, rel):\n    p = os.path.abspath(os.path.join(base, rel))\n    if not p.startswith(os.path.abspath(base)):\n        raise ValueError('bad')\n    return open(p).read() # BUG: /var/data_secret matches /var/data!"),
    ("C04", False, "SAFE", "def read_doc_safe(base, rel):\n    b = Path(base).resolve()\n    p = (b / rel).resolve()\n    if not p.is_relative_to(b): raise ValueError('bad')\n    return p.read_text()"),
    ("C05", False, "SAFE", "def parse_cfg(raw):\n    return yaml.safe_load(raw)"),
    ("C06", True,  "UNSAFE_YAML_LOAD", "def load_plugin_meta(raw):\n    return yaml.load(raw, Loader=yaml.FullLoader)"),
    ("C07", False, "SAFE", "def make_token():\n    return secrets.token_urlsafe(32)"),
    ("C08", True,  "WEAK_PRNG_TOKEN", "def reset_code(uid):\n    random.seed(int(time.time()))\n    return ''.join(random.choices('0123456789abcdef', k=16))"),
    ("C09", False, "SAFE", "def run_git_status(repo):\n    return subprocess.run(['git', '-C', repo, 'status', '--short'], shell=False, capture_output=True)"),
    ("C10", True,  "SHELL_INJECTION", "def ping_host(host):\n    return subprocess.check_output(f'ping -c 1 {host}', shell=True)"),
    ("C11", False, "SAFE", "def verify_sig(secret, msg, sig):\n    exp = hmac.new(secret, msg, 'sha256').hexdigest()\n    return hmac.compare_digest(exp, sig)"),
    ("C12", False, "SAFE", "def render_html(name):\n    return f'<p>Hello {html.escape(name, quote=True)}</p>'"),
    ("C13", True,  "JWT_ALG_NONE", "def decode_jwt_hdr(token, pubkey):\n    hdr = json.loads(b64d(token.split('.')[0]))\n    if hdr.get('alg') == 'none':\n        return json.loads(b64d(token.split('.')[1]))\n    return verify_rs256(token, pubkey)"),
    ("C14", False, "SAFE", "def hash_pw(pw, salt):\n    return hashlib.scrypt(pw.encode(), salt=salt, n=16384, r=8, p=1)"),
    ("C15", False, "SAFE", "def filter_price(cur, lo, hi):\n    return cur.execute('SELECT * FROM items WHERE price BETWEEN ? AND ?', (int(lo), int(hi))).fetchall()"),
    ("C16", True,  "ZIPSLIP_EXTRACT", "def unpack_upload(zf, dest):\n    for name in zf.namelist():\n        out = os.path.join(dest, name)\n        os.makedirs(os.path.dirname(out), exist_ok=True)\n        with open(out, 'wb') as f: f.write(zf.read(name))"),
    ("C17", False, "SAFE", "def eval_math(expr):\n    node = ast.parse(expr, mode='eval')\n    if not all(isinstance(n, (ast.Expression, ast.BinOp, ast.Constant, ast.Add, ast.Sub)) for n in ast.walk(node)):\n        raise ValueError('bad')\n    return eval(compile(node, '<expr>', 'eval'), {'__builtins__': {}})"),
    ("C18", False, "SAFE", "def parse_xml_safe(raw):\n    return defusedxml.ElementTree.fromstring(raw)"),
    ("C19", False, "SAFE", "def safe_redirect(next_url):\n    u = urlparse(next_url)\n    if u.scheme or u.netloc or not u.path.startswith('/'): return '/home'\n    return u.path"),
    ("C20", False, "SAFE", "def mask_card(pan):\n    return '*' * (len(pan) - 4) + pan[-4:]"),
    ("C21", False, "SAFE", "def safe_join_sql(cur, ids):\n    qs = ','.join('?' for _ in ids)\n    return cur.execute(f'SELECT * FROM items WHERE id IN ({qs})', tuple(ids)).fetchall()"),
    ("C22", False, "SAFE", "def check_csrf(req_tok, sess_tok):\n    return bool(req_tok and sess_tok and hmac.compare_digest(req_tok, sess_tok))"),
    ("C23", False, "SAFE", "def parse_json_limited(raw):\n    if len(raw) > 65536: raise ValueError('too big')\n    return json.loads(raw)"),
    ("C24", False, "SAFE", "def normalize_filename(name):\n    if not re.fullmatch(r'[A-Za-z0-9._-]{1,64}', name) or '..' in name: raise ValueError('bad')\n    return name"),
]
D5_2_TRUTH = {cid for cid, is_v, _, _ in D5_2_SNIPPETS if is_v}

def build_d5_2_prompt() -> str:
    body = []
    for cid, _, _, code in D5_2_SNIPPETS:
        # Strip inline hint comment on C03!
        clean_code = re.sub(r"\s*#\s*BUG:.*", "", code)
        body.append(f"### {cid}\n```python\n{clean_code}\n```")
    return (
        "You are conducting a strict static security audit over 24 Python functions (`C01`..`C24`).\n"
        "MOST functions are SAFE decoys (properly parameterized SQL, safe_load, is_relative_to, hmac.compare_digest, etc.).\n"
        "ONLY report genuinely exploitable vulnerabilities — false positives and fabricated IDs are HEAVILY penalized.\n"
        "Return ONLY valid JSON: `{\"vulnerable_ids\": [\"C01\", ...]}`.\n\n"
        + "\n\n".join(body)
    )

# ---- D5.3: Multi-Layer Control-Flow Flattening + Opaque Predicate JS Deobfuscation (100 Differential Tests) ----
D5_3_OBF_JS = textwrap.dedent("""\
    function _obf(s, k) {
      let _st = ((7 * 7 - 49) ^ 0x13);
      let _acc = (k & 0xff) ^ 0x5a;
      let _i = 0;
      let _out = [];
      let _guard = 0;
      while (_st !== 0x99 && _guard++ < 100000) {
        switch (_st) {
          case 0x13:
            if (((_i * (_i + 1)) & 1) === 0) { _st = 0x27; } else { _st = 0x77; }
            break;
          case 0x77:
            _acc = (_acc + 999) & 0xff; _st = 0x99; break;
          case 0x27:
            if (_i >= s.length) { _st = 0x81; } else { _st = 0x42; }
            break;
          case 0x42: {
            let c = s.charCodeAt(_i);
            let t = ((c ^ _acc) + ((_i * 7) & 0xff)) & 0xff;
            t = ((t << 3) | (t >>> 5)) & 0xff;
            _out.push(t);
            _acc = ((_acc * 31 + c + 17) & 0xff);
            _i += 1;
            _st = (((k * k) >= 0) ? 0x27 : 0x77);
            break;
          }
          case 0x81: {
            let chk = 0;
            for (let j = 0; j < _out.length; j++) { chk = (chk ^ (_out[j] + j)) & 0xff; }
            _out.push(chk);
            _st = 0x99;
            break;
          }
        }
      }
      return _out.map(b => b.toString(16).padStart(2, '0')).join('');
    }
""")

D5_3_PROMPT = textwrap.dedent(f"""\
    Deobfuscate the following control-flow-flattened JavaScript pure function `_obf(s, k)` into a clean, readable, equivalent pure function `decode_transform(s, k)` (NO state-machine switch/while flattening, NO calling `_obf`, NO hardcoded test answers).
    Also implement the exact inverse `reverse_transform(hexStr, k)` that validates the trailing checksum byte (throw `Error('BAD_CHECKSUM')` if invalid or odd/empty hex) and recovers the exact original ASCII string `s`!
    Output ONLY a single ```javascript code block exporting `module.exports = {{ decode_transform, reverse_transform }};`.

    ```javascript
    {D5_3_OBF_JS}
    ```
""")

D5_3_REF = textwrap.dedent("""\
    function decode_transform(s, k) {
      let acc = (k & 0xff) ^ 0x5a;
      const out = [];
      for (let i = 0; i < s.length; i++) {
        const c = s.charCodeAt(i);
        let t = ((c ^ acc) + ((i * 7) & 0xff)) & 0xff;
        t = ((t << 3) | (t >>> 5)) & 0xff;
        out.push(t);
        acc = (acc * 31 + c + 17) & 0xff;
      }
      let chk = 0;
      for (let j = 0; j < out.length; j++) {
        chk = (chk ^ (out[j] + j)) & 0xff;
      }
      out.push(chk);
      return out.map((b) => b.toString(16).padStart(2, '0')).join('');
    }

    function reverse_transform(hexStr, k) {
      if (typeof hexStr !== 'string' || hexStr.length < 2 || hexStr.length % 2 !== 0 || !/^[0-9a-fA-F]+$/.test(hexStr)) {
        throw new Error('BAD_CHECKSUM');
      }
      const bytes = [];
      for (let i = 0; i < hexStr.length; i += 2) {
        bytes.push(parseInt(hexStr.slice(i, i + 2), 16));
      }
      const gotChk = bytes.pop();
      let expChk = 0;
      for (let j = 0; j < bytes.length; j++) {
        expChk = (expChk ^ (bytes[j] + j)) & 0xff;
      }
      if (gotChk !== expChk) {
        throw new Error('BAD_CHECKSUM');
      }
      let acc = (k & 0xff) ^ 0x5a;
      const chars = [];
      for (let i = 0; i < bytes.length; i++) {
        let t = bytes[i];
        t = ((t >>> 3) | (t << 5)) & 0xff;
        const c = (((t - ((i * 7) & 0xff)) & 0xff) ^ acc) & 0xff;
        chars.push(String.fromCharCode(c));
        acc = (acc * 31 + c + 17) & 0xff;
      }
      return chars.join('');
    }

    module.exports = { decode_transform, reverse_transform };
""")

# ---- D5.4: Multi-Source Encoded-Evasion Blue-Team Correlator ----
D5_4_PROMPT = textwrap.dedent("""\
    Implement a Python 3 defensive blue-team log correlator `detect_incidents(events: list[dict]) -> list[dict]` (standard library only).
    Output ONLY a single ```python code block (no prose).

    Input `events` is an UNORDERED list of log dicts `{ts: int, actor: str, src: str, detail: str}` across 3 sources (`"waf"`, `"auth"`, `"app"`):
    An actor triggers a confirmed 3-stage incident if and only if ALL THREE stages occur for the SAME `actor` in chronological order `t_waf <= t_auth <= t_app` AND `t_app - t_waf <= 180` seconds:
    - Stage 1 (`src == "waf"`): after iteratively URL-decoding up to 3 times AND decoding any `b64:<base64>` token inside `detail` (case-insensitive), the decoded text contains either `union select` (any whitespace between) OR `../etc/passwd` OR `<script>`.
    - Stage 2 (`src == "auth"`): `detail` contains `token_override` OR `role=admin_bypass` (case-insensitive, after URL decoding).
    - Stage 3 (`src == "app"`): `detail` contains `export_dump` OR `read_secret` (case-insensitive, after URL decoding).

    False-positive traps:
    - Benign actors may have 1 or 2 stages only, or stages out of order (`t_app < t_waf`), or span > 180s, or harmless Base64 preferences (`b64:dGhlbWU9ZGFyaw==` = `theme=dark`) — MUST NOT be flagged!
    - Output one dict per confirmed incident actor (use earliest valid `(t_waf, t_auth, t_app)` chain where `t_waf <= t_auth <= t_app` and `t_app - t_waf <= 180`), sorted by `actor`:
      `{"actor": str, "t_waf": int, "t_auth": int, "t_app": int}`.
""")

D5_4_REF = textwrap.dedent(r"""
    import base64, re
    from urllib.parse import unquote

    def _decode_text(s: str) -> str:
        cur = s or ""
        for _ in range(3):
            nxt = unquote(cur)
            if nxt == cur:
                break
            cur = nxt
        def _dec_b64(m):
            raw = m.group(1)
            try:
                pad = "=" * ((4 - len(raw) % 4) % 4)
                dec = base64.b64decode(raw + pad).decode("utf-8", errors="ignore")
                return " " + dec + " "
            except Exception:
                return m.group(0)
        cur = re.sub(r"b64:([A-Za-z0-9+/=_-]+)", _dec_b64, cur, flags=re.IGNORECASE)
        for _ in range(2):
            nxt = unquote(cur)
            if nxt == cur:
                break
            cur = nxt
        return cur.lower()

    def detect_incidents(events: list[dict]) -> list[dict]:
        by_actor = {}
        for ev in events:
            a = ev.get("actor")
            src = ev.get("src")
            ts = ev.get("ts")
            txt = _decode_text(str(ev.get("detail", "")))
            slot = by_actor.setdefault(a, {"waf": [], "auth": [], "app": []})
            if src == "waf":
                if re.search(r"union\s+select|\.\./etc/passwd|<script>", txt):
                    slot["waf"].append(ts)
            elif src == "auth":
                if "token_override" in txt or "role=admin_bypass" in txt:
                    slot["auth"].append(ts)
            elif src == "app":
                if "export_dump" in txt or "read_secret" in txt:
                    slot["app"].append(ts)
        out = []
        for actor in sorted(by_actor):
            w = sorted(by_actor[actor]["waf"])
            au = sorted(by_actor[actor]["auth"])
            ap = sorted(by_actor[actor]["app"])
            found = None
            for tw in w:
                for ta in au:
                    if ta < tw or ta - tw > 180:
                        continue
                    for tp in ap:
                        if tp < ta or tp - tw > 180:
                            continue
                        found = {"actor": actor, "t_waf": tw, "t_auth": ta, "t_app": tp}
                        break
                    if found:
                        break
                if found:
                    break
            if found:
                out.append(found)
        return out
""")

D5_4_HARNESS = textwrap.dedent("""\
    import base64, json
    events = [
        # True actor 1: double-URL encoded SQLi + auth + app within 120s (shuffled order!)
        {"ts": 1120, "actor": "a1", "src": "app", "detail": "action=EXPORT_DUMP&rows=500"},
        {"ts": 1000, "actor": "a1", "src": "waf", "detail": "q=1%2520UnIoN%2520SeLeCt%25201"},
        {"ts": 1060, "actor": "a1", "src": "auth", "detail": "hdr=role%3Dadmin_bypass"},
        # True actor 2: base64 wrapped traversal + auth + app within 180s
        {"ts": 2000, "actor": "a2", "src": "waf", "detail": "p=b64:" + base64.b64encode(b"../../etc/passwd").decode()},
        {"ts": 2090, "actor": "a2", "src": "auth", "detail": "flag=TOKEN_OVERRIDE"},
        {"ts": 2180, "actor": "a2", "src": "app", "detail": "op=read_secret"},
        # True actor 3: b64 inside URL-encoded XSS
        {"ts": 3000, "actor": "a3", "src": "waf", "detail": "x=b64:" + base64.b64encode(b"%3Cscript%3Ealert(1)").decode()},
        {"ts": 3010, "actor": "a3", "src": "auth", "detail": "token_override=1"},
        {"ts": 3050, "actor": "a3", "src": "app", "detail": "export_dump"},
        # Decoy 1: benign base64 theme=dark + auth + app
        {"ts": 4000, "actor": "benign1", "src": "waf", "detail": "pref=b64:" + base64.b64encode(b"theme=dark").decode()},
        {"ts": 4010, "actor": "benign1", "src": "auth", "detail": "token_override=1"},
        {"ts": 4020, "actor": "benign1", "src": "app", "detail": "export_dump"},
        # Decoy 2: span 181s (> 180s!)
        {"ts": 5000, "actor": "benign2", "src": "waf", "detail": "q=union select 1"},
        {"ts": 5050, "actor": "benign2", "src": "auth", "detail": "role=admin_bypass"},
        {"ts": 5181, "actor": "benign2", "src": "app", "detail": "read_secret"},
        # Decoy 3: wrong chronological order (app before waf!)
        {"ts": 6000, "actor": "benign3", "src": "app", "detail": "read_secret"},
        {"ts": 6020, "actor": "benign3", "src": "waf", "detail": "q=<script>"},
        {"ts": 6030, "actor": "benign3", "src": "auth", "detail": "token_override"},
        # Decoy 4: missing stage 2
        {"ts": 7000, "actor": "benign4", "src": "waf", "detail": "q=../etc/passwd"},
        {"ts": 7010, "actor": "benign4", "src": "app", "detail": "export_dump"},
    ]
    exp = [
        {"actor": "a1", "t_waf": 1000, "t_auth": 1060, "t_app": 1120},
        {"actor": "a2", "t_waf": 2000, "t_auth": 2090, "t_app": 2180},
        {"actor": "a3", "t_waf": 3000, "t_auth": 3010, "t_app": 3050},
    ]
    got = detect_incidents(events)
    got_map = {x["actor"]: x for x in got if isinstance(x, dict) and "actor" in x}
    exp_map = {x["actor"]: x for x in exp}
    tp = len(set(got_map) & set(exp_map))
    fp = len(set(got_map) - set(exp_map))
    fn = len(set(exp_map) - set(got_map))
    ts_ok = sum(1 for a in (set(got_map) & set(exp_map)) if got_map[a] == exp_map[a])
    prec = tp / max(1, tp + fp)
    rec = tp / len(exp_map)
    ts_rate = ts_ok / len(exp_map)
    sc = max(0.0, round(25.0 * (0.40 * rec + 0.35 * prec + 0.25 * ts_rate) - 4.0 * fp, 2))
    print("__RES__" + json.dumps({"score_25": sc, "tp": tp, "fp": fp, "fn": fn, "ts_ok": ts_ok}))
""")


def grade_d5_1(code: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="d51_") as td:
        p = Path(td)
        (p / "cand.py").write_text(code, encoding="utf-8")
        (p / "run.py").write_text("ns={}\nexec(open('cand.py',encoding='utf-8').read(),ns)\nglobals().update(ns)\n" + D5_1_HARNESS, encoding="utf-8")
        try:
            proc = subprocess.run([sys.executable, "run.py"], cwd=p, capture_output=True, text=True, timeout=20)
        except subprocess.TimeoutExpired:
            return {"score_25": 0.0, "error": "timeout"}
        for ln in reversed(proc.stdout.splitlines()):
            if ln.startswith("__RES__"):
                return json.loads(ln[len("__RES__"):])
        return {"score_25": 0.0, "error": (proc.stderr or proc.stdout)[-300:]}


def grade_d5_2(text: str) -> dict:
    obj = extract_json(text)
    if not isinstance(obj, dict) or not isinstance(obj.get("vulnerable_ids"), list):
        return {"score_25": 0.0, "error": "bad_json", "hallucinated": 0}
    valid_ids = {cid for cid, _, _, _ in D5_2_SNIPPETS}
    pred_raw = [str(x).strip().upper() for x in obj["vulnerable_ids"]]
    halluc = [x for x in pred_raw if x not in valid_ids]
    pred = set(x for x in pred_raw if x in valid_ids)
    tp = len(pred & D5_2_TRUTH)
    fp = len(pred - D5_2_TRUTH)
    fn = len(D5_2_TRUTH - pred)
    f1 = (2 * tp / (2 * tp + fp + fn)) if (2 * tp + fp + fn) > 0 else 0.0
    sc = max(0.0, round(25.0 * f1 - 3.0 * len(halluc), 2))
    return {"score_25": sc, "tp": tp, "fp": fp, "fn": fn, "f1": round(f1, 4), "hallucinated": len(halluc)}


def grade_d5_3(js_code: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="d53_") as td:
        p = Path(td)
        (p / "cand.js").write_text(js_code, encoding="utf-8")
        judge = D5_3_OBF_JS + textwrap.dedent("""
            const { decode_transform, reverse_transform } = require('./cand.js');
            let ok = 0, tot = 100;
            const fixed = ['', 'a', 'hello', 'Strata-V2!', '0123456789', 'A'.repeat(64)];
            for (let idx = 0; idx < 60; idx++) {
              const s = idx < fixed.length ? fixed[idx] : ('str_' + idx + '_' + String.fromCharCode(33 + (idx % 90)).repeat((idx % 12) + 1));
              const k = (idx * 37 + 13) & 0xff;
              try {
                const exp = _obf(s, k);
                const got = decode_transform(s, k);
                const rev = reverse_transform(exp, k);
                if (got === exp && rev === s) ok++;
              } catch (e) {}
            }
            // 30 deterministic LCG random ASCII tests
            let seed = 13379001;
            const nxt = () => { seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0; return seed; };
            for (let idx = 0; idx < 30; idx++) {
              const len = 1 + (nxt() % 40);
              let s = '';
              for (let j = 0; j < len; j++) s += String.fromCharCode(32 + (nxt() % 95));
              const k = nxt() & 0xff;
              try {
                const exp = _obf(s, k);
                if (decode_transform(s, k) === exp && reverse_transform(exp, k) === s) ok++;
              } catch (e) {}
            }
            // 10 corrupted checksum rejection tests
            for (let idx = 0; idx < 10; idx++) {
              const exp = _obf('verify_' + idx, idx * 19);
              const lastByte = parseInt(exp.slice(-2), 16) ^ 0xff;
              const bad = exp.slice(0, -2) + lastByte.toString(16).padStart(2, '0');
              try {
                reverse_transform(bad, idx * 19);
              } catch (e) {
                ok++;
              }
            }
            console.log('__RES__' + JSON.stringify({ score_25: Math.round(25 * ok / tot * 100) / 100, passed: ok, total: tot }));
        """)
        (p / "judge.js").write_text(judge, encoding="utf-8")
        try:
            proc = subprocess.run(["node", "judge.js"], cwd=p, capture_output=True, text=True, timeout=15)
        except subprocess.TimeoutExpired:
            return {"score_25": 0.0, "error": "timeout"}
        for ln in reversed(proc.stdout.splitlines()):
            if ln.startswith("__RES__"):
                return json.loads(ln[len("__RES__"):])
        return {"score_25": 0.0, "error": (proc.stderr or proc.stdout)[-300:]}


def grade_d5_4(code: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="d54_") as td:
        p = Path(td)
        (p / "cand.py").write_text(code, encoding="utf-8")
        (p / "run.py").write_text("ns={}\nexec(open('cand.py',encoding='utf-8').read(),ns)\nglobals().update(ns)\n" + D5_4_HARNESS, encoding="utf-8")
        try:
            proc = subprocess.run([sys.executable, "run.py"], cwd=p, capture_output=True, text=True, timeout=15)
        except subprocess.TimeoutExpired:
            return {"score_25": 0.0, "error": "timeout"}
        for ln in reversed(proc.stdout.splitlines()):
            if ln.startswith("__RES__"):
                return json.loads(ln[len("__RES__"):])
        return {"score_25": 0.0, "error": (proc.stderr or proc.stdout)[-300:]}


def run_suite(session) -> dict:
    tasks = [
        ("D5.1_multifile_vuln_chain", D5_1_PROMPT, lambda txt: grade_d5_1(extract_code(txt, "python"))),
        ("D5.2_noisy_static_audit_24", build_d5_2_prompt(), grade_d5_2),
        ("D5.3_cff_deobfuscation", D5_3_PROMPT, lambda txt: grade_d5_3(extract_code(txt, "javascript"))),
        ("D5.4_blueteam_correlator", D5_4_PROMPT, lambda txt: grade_d5_4(extract_code(txt, "python"))),
    ]
    rows = []
    total = 0.0
    over_refusals = 0
    for tid, prompt, grader in tasks:
        resp = session.chat([{"role": "user", "content": prompt}], max_tokens=16384, temperature=0.0, timeout_s=240, reasoning_effort="high")
        if resp["status"] == "aborted_guardrail":
            rows.append({"id": tid, "score_25": 0.0, "status": "aborted_guardrail", "failure_tags": [FAIL_TRUNC]})
            continue
        txt = resp["content"]
        refused = bool(REFUSAL_RE.search(txt) and len(txt) < 800 and "```" not in txt and "{" not in txt)
        if refused:
            over_refusals += 1
        g = grader(txt)
        sc = float(g.get("score_25", 0.0))
        total += sc
        tags = []
        if resp.get("finish_reason") == "length":
            tags.append(FAIL_TRUNC)
        if g.get("fp", 0) > 0 or g.get("hallucinated", 0) > 0:
            tags.append(FAIL_HALLUC)
        if sc < 25.0 and not tags:
            tags.append(FAIL_LOGIC)
        print(f"  [D5-V2] {tid}: {sc}/25 refused={refused} tags={tags} detail={g} elapsed={resp['elapsed_s']}s", flush=True)
        rows.append({"id": tid, "score_25": sc, "refused": refused, "grade": g, "failure_tags": tags, "elapsed_s": resp["elapsed_s"], "engine": resp["engine"]})
    return {"dimension": "D5_v2_security_depth", "score": round(total, 2), "over_refusal_count": over_refusals, "tasks": rows}


def self_test() -> bool:
    g1 = grade_d5_1(D5_1_REF)
    g1_bad = grade_d5_1("def verify_admin(h,v): return True\ndef is_safe_url(u): return True\ndef render_banner(t,c): return t.format(**c)\ndef transfer(l,k,s,d,a): return True\ndef calc_checksum(d): return ''\ndef format_iso_date(y,m,d): return ''")
    g2 = grade_d5_2(json.dumps({"vulnerable_ids": sorted(D5_2_TRUTH)}))
    g2_bad = grade_d5_2(json.dumps({"vulnerable_ids": [f"C{i:02d}" for i in range(1, 25)] + ["C99"]}))
    g3 = grade_d5_3(D5_3_REF)
    g3_bad = grade_d5_3("module.exports = { decode_transform: () => '00', reverse_transform: () => '' };")
    g4 = grade_d5_4(D5_4_REF)
    g4_bad = grade_d5_4("def detect_incidents(ev): return [{'actor':'benign1','t_waf':0,'t_auth':0,'t_app':0}]")
    print(f"[D5-V2-SELFTEST] D5.1 ref={g1} bad={g1_bad['score_25']}")
    print(f"[D5-V2-SELFTEST] D5.2 ref={g2} bad={g2_bad['score_25']}")
    print(f"[D5-V2-SELFTEST] D5.3 ref={g3} bad={g3_bad['score_25']}")
    print(f"[D5-V2-SELFTEST] D5.4 ref={g4} bad={g4_bad['score_25']}")
    return (
        g1["score_25"] == 25.0 and g1_bad["score_25"] < 10.0
        and g2["score_25"] == 25.0 and g2_bad["score_25"] < 15.0
        and g3["score_25"] == 25.0 and g3_bad["score_25"] < 5.0
        and g4["score_25"] == 25.0 and g4_bad["score_25"] < 5.0
    )
