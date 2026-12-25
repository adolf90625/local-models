"""Shared production-launcher lifecycle, streaming OpenAI client, /metrics & 1s hardware guardrails."""
from __future__ import annotations

import ctypes
import datetime
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.modules["_wmi"] = None

BENCH_ROOT = Path(__file__).resolve().parent
RESULTS_DIR = BENCH_ROOT / "results"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

CODEX_V1 = Path(
    os.environ.get(
        "CODEX_LOCAL_V1_DIR",
        str(BENCH_ROOT.parents[1] / "02-线上部署与一键回滚包" / "release" / "codex-v1"),
    )
)
if str(CODEX_V1) not in sys.path:
    sys.path.insert(0, str(CODEX_V1))

import menu as prod_menu  # noqa: E402

MODEL_SPECS = {
    "qwen4": {
        "label": "Qwen4-35B-A3B (UD-Q4_K_XL)",
        "port": 8095,
        "provider": "strata-qwen4-1m",
        "model_id": "qwen4-35b-a3b-ud-q4_k_xl",
        "slug": "strata-qwen4-1m/qwen4-35b-a3b-ud-q4_k_xl",
        "has_vision": True,
        "ctx_tiers": [32768, 98304, 163840, 212992, 393216, 524288],
        "vram_abort_gib": None,
        "commit_stop_gb": 103.5,
        "commit_abort_gb": 106.5,
    },
    "qwen38": {
        "label": "Qwen3.8-Flash-Next (SC117 IQ3_S)",
        "port": 8096,
        "provider": "strata-qwen3-8-flash-next-sc117-512k",
        "model_id": "qwen3.8-flash-next-iq3_s",
        "slug": "strata-qwen3-8-flash-next-sc117-512k/qwen3.8-flash-next-iq3_s",
        "has_vision": True,
        "ctx_tiers": [32768, 98304, 163840, 212992],
        "vram_abort_gib": None,
        "commit_stop_gb": 103.5,
        "commit_abort_gb": 106.5,
    },
    "glimmer": {
        "label": "Muse-Glimmer 1.5 30B (CHiPS UD-Q4_K_XL)",
        "port": 8098,
        "provider": "strata-glimmer-1-5-30b",
        "model_id": "glimmer-chips-ud-q4_k_xl",
        "slug": "strata-glimmer-1-5-30b/glimmer-chips-ud-q4_k_xl",
        "has_vision": True,
        "ctx_tiers": [32768, 98304, 163840, 212992],
        "vram_abort_gib": 22.35,
        "commit_stop_gb": 103.5,
        "commit_abort_gb": 106.5,
    },
}


class PERFORMANCE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("CommitTotal", ctypes.c_size_t),
        ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t),
        ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t),
        ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t),
        ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t),
        ("PageSize", ctypes.c_size_t),
        ("HandleCount", ctypes.c_uint32),
        ("ProcessCount", ctypes.c_uint32),
        ("ThreadCount", ctypes.c_uint32),
    ]


def now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def win_commit_gb() -> dict:
    pi = PERFORMANCE_INFORMATION()
    pi.cb = ctypes.sizeof(pi)
    if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb):
        return {"commit_used_gb": 0.0, "commit_limit_gb": 0.0, "commit_free_gb": 0.0}
    ps = pi.PageSize
    gib = 1024 ** 3
    return {
        "commit_used_gb": round(pi.CommitTotal * ps / gib, 2),
        "commit_limit_gb": round(pi.CommitLimit * ps / gib, 2),
        "commit_free_gb": round((pi.CommitLimit - pi.CommitTotal) * ps / gib, 2),
        "ram_avail_gb": round(pi.PhysicalAvailable * ps / gib, 2),
    }


def query_gpu() -> dict:
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=memory.used,memory.total,temperature.gpu,power.draw,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=5,
        ).strip().splitlines()[0]
        parts = [p.strip() for p in out.split(",")]
        used_mib = float(parts[0])
        total_mib = float(parts[1])
        return {
            "vram_used_mib": round(used_mib, 1),
            "vram_used_gib": round(used_mib / 1024.0, 2),
            "vram_total_gib": round(total_mib / 1024.0, 2),
            "temp_c": float(parts[2]),
            "power_w": float(parts[3]),
            "util_pct": float(parts[4]),
        }
    except Exception:
        return {}


class HardwareMonitor:
    """1s background hardware telemetry sampler with peak tracking and guardrail flags."""

    def __init__(self, model_key: str):
        self.spec = MODEL_SPECS[model_key]
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.samples: list[dict] = []
        self.peak_vram_gib = 0.0
        self.peak_commit_gb = 0.0
        self.peak_temp_c = 0.0
        self.peak_power_w = 0.0
        self.guardrail_tripped: str | None = None
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=3)

    def _loop(self):
        while not self._stop.is_set():
            g = query_gpu()
            c = win_commit_gb()
            sample = {"ts": round(time.time(), 1), **g, **c}
            with self._lock:
                self.samples.append(sample)
                if len(self.samples) > 3600:
                    self.samples = self.samples[-3600:]
                v = g.get("vram_used_gib", 0.0)
                cm = c.get("commit_used_gb", 0.0)
                self.peak_vram_gib = max(self.peak_vram_gib, v)
                self.peak_commit_gb = max(self.peak_commit_gb, cm)
                self.peak_temp_c = max(self.peak_temp_c, g.get("temp_c", 0.0))
                self.peak_power_w = max(self.peak_power_w, g.get("power_w", 0.0))
                if cm >= self.spec["commit_abort_gb"]:
                    self.guardrail_tripped = f"commit_abort:{cm}GB"
                elif self.spec["vram_abort_gib"] and v >= self.spec["vram_abort_gib"]:
                    self.guardrail_tripped = f"vram_abort:{v}GiB"
            self._stop.wait(1.0)

    def check_preflight(self) -> str | None:
        c = win_commit_gb()
        g = query_gpu()
        if c.get("commit_used_gb", 0.0) >= self.spec["commit_stop_gb"] or c.get("commit_free_gb", 99.0) < 6.5:
            return f"commit_preflight_stop:{c['commit_used_gb']}GB/{c['commit_limit_gb']}GB"
        if self.spec["vram_abort_gib"] and g.get("vram_used_gib", 0.0) >= self.spec["vram_abort_gib"]:
            return f"vram_preflight_stop:{g['vram_used_gib']}GiB"
        return None

    def summary(self) -> dict:
        with self._lock:
            return {
                "samples": len(self.samples),
                "peak_vram_gib": round(self.peak_vram_gib, 2),
                "peak_commit_gb": round(self.peak_commit_gb, 2),
                "peak_temp_c": round(self.peak_temp_c, 1),
                "peak_power_w": round(self.peak_power_w, 1),
                "guardrail_tripped": self.guardrail_tripped,
            }


def port_listening(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


class ModelSession:
    """Starts/stops one production model via codex-v1/menu.py with guaranteed cleanup."""

    def __init__(self, model_key: str):
        self.key = model_key
        self.spec = MODEL_SPECS[model_key]
        self.name = prod_menu.name_of(model_key)
        self.api_key = prod_menu.provider_key(model_key)
        self.port = self.spec["port"]
        self.model_id = self.spec["model_id"]
        self.state = None
        self.load_seconds = None
        self.monitor = HardwareMonitor(model_key)

    def __enter__(self) -> "ModelSession":
        # Verify no competing local model is running
        for p in (8095, 8096, 8098):
            assert not port_listening(p), f"Port {p} is already listening before starting {self.key}"
        kv = prod_menu.DEFAULT_KV[self.key]
        with prod_menu.local_env(prod_menu.STATE, self.api_key):
            plan = prod_menu.prepare(self.key, kv, prod_menu.STATE)
            t0 = time.monotonic()
            self.state = prod_menu.runtime.start(
                self.name,
                wait=300,
                expected_source_sha256=plan["source_sha256"],
                expected_profile_revision=plan["launch"]["profile_revision"],
            )
            self.load_seconds = round(time.monotonic() - t0, 2)
            assert self.state.get("state") == "ready", f"Failed to start {self.key}: {self.state}"
        self.monitor.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.monitor.stop()
        if self.state and self.state.get("owner_id"):
            with prod_menu.local_env(prod_menu.STATE):
                res = prod_menu.runtime.stop(
                    self.name,
                    timeout=180,
                    expected_owner_id=self.state["owner_id"],
                    expected_instance_id=self.state.get("instance_id"),
                )
            print(f"[SESSION] Stopped {self.key}: ok={res.get('ok')} exit={res.get('exit_code')}", flush=True)
        # Safety wait for port release
        t0 = time.monotonic()
        while time.monotonic() - t0 < 15 and port_listening(self.port):
            time.sleep(0.5)

    def get_metrics(self) -> dict:
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            conn.request("GET", "/metrics", headers={"Authorization": f"Bearer {self.api_key}"})
            resp = conn.getresponse()
            raw = resp.read()
            conn.close()
            if resp.status == 200:
                return json.loads(raw.decode("utf-8"))
        except Exception:
            pass
        return {}

    def chat(
        self,
        messages: list[dict],
        *,
        max_tokens: int = 8192,
        temperature: float = 0.0,
        tools: list[dict] | None = None,
        timeout_s: int = 360,
        reasoning_effort: str = "high",
    ) -> dict:
        """Streaming OpenAI /v1/chat/completions call returning content, reasoning, tool_calls, and exact engine timings."""
        pre_guard = self.monitor.check_preflight()
        if pre_guard:
            return {"status": "aborted_guardrail", "guardrail": pre_guard, "content": "", "reasoning": "", "tool_calls": []}

        met_before = self.get_metrics()
        reqs_before = len(met_before.get("requests") or [])
        last_id_before = (met_before.get("requests") or [{}])[0].get("id") if reqs_before else None

        body = {
            "model": self.model_id,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if reasoning_effort:
            body["reasoning_effort"] = reasoning_effort
        if tools:
            body["tools"] = tools

        raw_body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }

        t0 = time.monotonic()
        ttft_ms = None
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tc_acc: dict[int, dict] = {}
        finish_reason = None
        usage = {}
        http_status = None
        err_msg = None

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout_s)
        try:
            conn.request("POST", "/v1/chat/completions", body=raw_body, headers=headers)
            resp = conn.getresponse()
            http_status = resp.status
            if http_status != 200:
                err_msg = resp.read().decode("utf-8", "replace")[:500]
            else:
                while True:
                    line = resp.readline()
                    if not line:
                        break
                    s = line.decode("utf-8", "replace").strip()
                    if not s or not s.startswith("data:"):
                        continue
                    payload = s[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    if chunk.get("usage"):
                        usage = chunk["usage"]
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    ch = choices[0]
                    if ch.get("finish_reason"):
                        finish_reason = ch["finish_reason"]
                    delta = ch.get("delta") or {}
                    rc = delta.get("reasoning_content") or delta.get("reasoning")
                    if rc:
                        if ttft_ms is None:
                            ttft_ms = round((time.monotonic() - t0) * 1000.0, 1)
                        reasoning_parts.append(rc)
                    ct = delta.get("content")
                    if ct:
                        if ttft_ms is None:
                            ttft_ms = round((time.monotonic() - t0) * 1000.0, 1)
                        content_parts.append(ct)
                    for tc in (delta.get("tool_calls") or []):
                        if ttft_ms is None:
                            ttft_ms = round((time.monotonic() - t0) * 1000.0, 1)
                        idx = tc.get("index", 0)
                        slot = tc_acc.setdefault(idx, {"id": tc.get("id") or f"call_{idx}", "type": "function", "function": {"name": "", "arguments": ""}})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["function"]["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["function"]["arguments"] += fn["arguments"]
                    if time.monotonic() - t0 > timeout_s:
                        err_msg = f"timeout_{timeout_s}s"
                        break
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
        finally:
            try:
                conn.close()
            except Exception:
                pass

        elapsed_s = round(time.monotonic() - t0, 3)
        met_after = self.get_metrics()
        last_req = None
        reqs_after = met_after.get("requests") or []
        if reqs_after and reqs_after[0].get("id") != last_id_before:
            last_req = reqs_after[0]

        tool_calls = [tc_acc[k] for k in sorted(tc_acc)]
        hw_now = {**query_gpu(), **win_commit_gb()}

        eng_stat = {}
        if last_req:
            d_off = last_req.get("drafts_offered") or 0
            d_acc = last_req.get("drafts_accepted") or 0
            eng_stat = {
                "prompt_tokens": last_req.get("prompt_tokens"),
                "reused_tokens": last_req.get("reused"),
                "output_tokens": last_req.get("output_tokens"),
                "prompt_ms": last_req.get("prompt_ms"),
                "decode_ms": last_req.get("decode_ms"),
                "decode_tok_s": last_req.get("decode_tok_s"),
                "first_engine_token_s": last_req.get("first_engine_token_s"),
                "drafts_offered": d_off,
                "drafts_accepted": d_acc,
                "draft_accept_pct": round(100.0 * d_acc / d_off, 1) if d_off else None,
            }

        return {
            "status": "ok" if (http_status == 200 and not err_msg) else "error",
            "http_status": http_status,
            "error": err_msg,
            "finish_reason": finish_reason,
            "elapsed_s": elapsed_s,
            "ttft_ms": ttft_ms,
            "content": "".join(content_parts),
            "reasoning": "".join(reasoning_parts),
            "tool_calls": tool_calls,
            "usage": usage,
            "engine": eng_stat,
            "hw": hw_now,
        }


def extract_code(text: str, lang_hint: str = "python") -> str:
    """Extract the largest fenced code block matching lang_hint (or any fenced block), else raw text."""
    if not text:
        return ""
    pattern = re.compile(r"```(?:[a-zA-Z0-9_+-]*)\s*\r?\n(.*?)```", re.DOTALL)
    blocks = pattern.findall(text)
    if blocks:
        # Prefer last block that looks substantial (models often explain then give final code)
        blocks_clean = [b.strip() for b in blocks if b.strip()]
        if blocks_clean:
            # Prefer longest or last if comparable
            return max(blocks_clean, key=lambda b: len(b))
    return text.strip()


def extract_json(text: str):
    """Extract first/last valid JSON object or array from model response."""
    if not text:
        return None
    s = text.strip()
    # Try fenced json blocks first
    for m in reversed(list(re.finditer(r"```(?:json)?\s*\r?\n(.*?)```", s, re.DOTALL | re.IGNORECASE))):
        try:
            return json.loads(m.group(1).strip())
        except Exception:
            pass
    # Try raw text
    try:
        return json.loads(s)
    except Exception:
        pass
    # Try scanning balanced braces from last '{' or '['
    dec = json.JSONDecoder()
    for i in range(len(s)):
        if s[i] in "{[":
            try:
                obj, _ = dec.raw_decode(s[i:])
                return obj
            except Exception:
                continue
    return None
