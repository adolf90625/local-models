"""Per-group isolated Strata 0.1.93 + G1 V1.7 service for Qwen3.8-Flash-Next IQ3_S (G3 & T1).
Enforces:
- Fresh Service & engine PID per group on port 8096
- G2-calibrated golden engine flags loaded from g2_selected.json (incl. --conversation-cache-mib 0 & DFlash2)
- Exact arm control (N0: tool_call_recovery=False, N1: tool_call_recovery=True)
- Template-native P1.txt leading system message injection for Qwen3.8 chat_template.jinja
- Live V1.7 schema-forward & parser-rejection forensics + G4 telemetry + per-token heartbeat
Zero edits to official Strata or 本地模型适配流程."""
import argparse
import ctypes
import datetime
import hashlib
import http.client
import json
import os
import re
import secrets
import sys
import threading
import time
import _thread
from pathlib import Path

sys.dont_write_bytecode = True
sys.modules["_wmi"] = None

ROOT = Path(__file__).resolve().parent
BENCH_WORK = ROOT.parent
G2_SELECTED_DEFAULT = BENCH_WORK / "g2_bench" / "g2_selected.json"

STRATA = Path(os.environ["LOCALAPPDATA"]) / "Strata"
TERM = STRATA / "terminal" / "0.1.93"
CONTROL = STRATA / "components" / "control" / "0.1.93"
ENGINE_DIR = STRATA / "components" / "engine" / "0.1.93-windows-x86_64-cuda-cuda13"
ENGINE_EXE = ENGINE_DIR / "strata.exe"
VISION_EXE = ENGINE_DIR / "strata-vision.exe"
EXPERT_PROFILE = TERM / "data" / "expert-profile.bin"

ADAPT_ROOT = Path(os.environ.get("ADAPT_ROOT", str(Path(__file__).resolve().parents[2])))
P1_PATH = ADAPT_ROOT / "04-双通道评测与G5沙箱工具" / "t1_runner" / "P1.txt"
EXPECTED_V17_SHA = "5de9307cdcaea90c507254f84a24dbf4360ca1b5314c210a3ecc401873d8e682"
MAGPIE_PROVIDERS = Path.home() / ".config" / "magpie" / "providers.json"

PROVIDER_ID = "strata-qwen3-8-flash-next-sc117-512k"
MODEL = "qwen3.8-flash-next-iq3_s"
PORT = 8096

MODELS_DIR = Path(os.environ.get("STRATA_MODELS_DIR", str(Path.home() / "models")))
PACKS_DIR = Path(os.environ.get("STRATA_PACKS_DIR", str(Path.home() / "packs")))
DFLASH2_DIR = Path(os.environ.get("STRATA_DFLASH2_DIR", str(Path.home() / "dflash2")))
PACK_DIR = str(PACKS_DIR / "iq3_s")
SHARD1 = str(MODELS_DIR / "IQ3_S_sc117" / "IQ3_S" / "Qwen3.8-Flash-Next-GSQ-RCO-abliterated-IQ3_S-00001-of-00002.gguf")
SHARD2 = str(MODELS_DIR / "IQ3_S_sc117" / "IQ3_S" / "Qwen3.8-Flash-Next-GSQ-RCO-abliterated-IQ3_S-00002-of-00002.gguf")
MMPROJ = str(MODELS_DIR / "mmproj-Qwen3.8-Flash-Next-BF16.gguf")
DFLASH2_SELQ4 = str(DFLASH2_DIR / "qwen3.8-flash-next-dflash2.q4_0-selq4.pack")
DFLASH2_Q4 = str(DFLASH2_DIR / "qwen3.8-flash-next-dflash2.q4_0.pack")
DFLASH2_VOCAB = str(DFLASH2_DIR / "draft_vocab.bin")

sys.path[:0] = [str(TERM), str(TERM / "tools")]
import psutil
from serve import server, frontend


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


def win_commit_gb():
    pi = PERFORMANCE_INFORMATION()
    pi.cb = ctypes.sizeof(pi)
    if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb):
        return {}
    ps = pi.PageSize
    gib = 1024 ** 3
    return {
        "commit_used_gb": round(pi.CommitTotal * ps / gib, 2),
        "commit_limit_gb": round(pi.CommitLimit * ps / gib, 2),
        "commit_free_gb": round((pi.CommitLimit - pi.CommitTotal) * ps / gib, 2),
    }


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")


def read_json(p: Path):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def write_json(p: Path, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    tmp.replace(p)


def build_engine_args(sel: dict) -> list[str]:
    eng_args = [
        "--pack", PACK_DIR,
        "--native", SHARD1,
        "--ple-gguf", SHARD2,
        "--expert-profile", str(EXPERT_PROFILE),
        "--expert-cache", "auto",
        "--prefill", "auto",
        "--max-context", str(sel["max_context"]),
        "--kv", str(sel["kv"]),
        "--kv-resident", str(sel["kv_resident"]),
        "--vision",
        "--prompt-cache-spread",
        "--conversation-cache-mib", str(sel.get("conv_cache_mib", 0)),
    ]
    draft = sel.get("draft", "off")
    if draft in ("dflash2_selq4", "dflash2_q4"):
        pack = DFLASH2_SELQ4 if draft == "dflash2_selq4" else DFLASH2_Q4
        eng_args.extend([
            "--draft", "dflash2",
            "--draft-model", pack,
            "--draft-fallback", "none",
            "--mtp-draft-vocab", DFLASH2_VOCAB,
            "--spec", str(sel.get("spec", 6)),
            "--draft-conf", str(sel.get("draft_conf", 0.7)),
        ])
    else:
        eng_args.extend(["--spec", str(sel.get("spec", 4))])
    return eng_args


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", required=True)
    ap.add_argument("--arm", choices=("N0", "N1"), required=True)
    ap.add_argument("--tag", required=True, help="Active group QJ-xxxxxxxxxx tag for P1 injection")
    ap.add_argument("--profile-json", default=str(G2_SELECTED_DEFAULT))
    args = ap.parse_args()

    # Verify exact module resolution (production V1.7 frontend + official 0.1.93 server)
    front_path = Path(frontend.__file__).resolve()
    srv_path = Path(server.__file__).resolve()
    assert front_path == (TERM / "serve" / "frontend.py").resolve(), f"Wrong frontend: {front_path}"
    assert srv_path == (TERM / "serve" / "server.py").resolve(), f"Wrong server: {srv_path}"
    front_sha = sha(front_path)
    srv_sha = sha(srv_path)
    assert front_sha == EXPECTED_V17_SHA, f"V1.7 frontend.py sha drift: {front_sha}"
    assert srv_sha == sha(CONTROL / "serve" / "server.py"), "server.py drift between terminal and control"

    sel = read_json(Path(args.profile_json))

    # Load P1.txt
    p1_text = P1_PATH.read_bytes().decode("utf-8")
    p1_sha = hashlib.sha256(p1_text.encode("utf-8")).hexdigest()

    # Verify Magpie gateway & Qwen3.8 provider (in-memory key only)
    sockets = psutil.net_connections("tcp")
    gw = [s for s in sockets if s.status == "LISTEN" and s.laddr.port == 3425]
    assert gw and gw[0].laddr.ip == "127.0.0.1", "Magpie gateway 3425 not listening"
    assert not any(s.status == "LISTEN" and s.laddr.port == PORT for s in sockets), f"Port {PORT} already in use"
    prov = next(v for v in read_json(MAGPIE_PROVIDERS)["providers"] if v["id"] == PROVIDER_ID)
    assert prov["chat"].rstrip("/") == f"http://127.0.0.1:{PORT}/v1" and MODEL in prov["models"] and prov["key"]
    api_key = prov["key"]

    # Build isolated run directory & config
    group_dir = ROOT / "runs" / args.group
    svc_dir = group_dir / "service"
    svc_dir.mkdir(parents=True, exist_ok=True)

    eng_args = build_engine_args(sel)
    cfg = {
        "exe": str(ENGINE_EXE),
        "args": eng_args,
        "cwd": str(TERM),
        "tokenizer": PACK_DIR + r"\tokenizer",
        "model_name": MODEL,
        "lib_dirs": [],
        "port": PORT,
        "log": str(svc_dir / "engine.log"),
        "vision": {
            "exe": str(VISION_EXE),
            "mmproj": MMPROJ,
            "model": SHARD1,
            "gpu": False,
            "max_tokens": 300,
            "threads": 8,
        },
        "gpu": 0,
        "gpus_asked": True,
        "host": "127.0.0.1",
        "mtp": False,
        "drafting": "off" if sel.get("draft", "off") == "off" else "dflash2",
        "engine_ready_s": 600,
        "open_browser": False,
        "offline": True,
        "reasoning_effort": sel.get("reasoning_effort", "high"),
        "parallel": 1,
        "tool_call_recovery": (args.arm == "N1"),
    }
    assert Path(cfg["exe"]).is_file(), f"Missing 0.1.93 engine: {cfg['exe']}"
    assert Path(cfg["vision"]["exe"]).is_file(), f"Missing 0.1.93 vision: {cfg['vision']['exe']}"

    run_json = svc_dir / "run.json"
    write_json(run_json, cfg)
    max_tok_cap = min(int(sel["max_context"]) // 2, 131072)
    write_json(svc_dir / "run.shared-settings.json", {"max_tokens": max_tok_cap})

    os.environ["STRATA_API_KEY"] = api_key
    os.environ["STRATA_NO_ACQUIRE"] = "1"
    os.environ["STRATA_PROFILE_DIR"] = str(svc_dir / "profiles")
    os.environ["STRATA_RUNTIME_DIR"] = str(svc_dir)

    ready_file = svc_dir / "ready.json"
    state_file = svc_dir / "service_state.json"
    trace_file = svc_dir / "trace.jsonl"
    heartbeat_file = svc_dir / "heartbeat.json"
    stop_file = svc_dir / "STOP"
    if stop_file.exists():
        stop_file.unlink()

    lock = threading.Lock()
    loc = threading.local()
    active_reqs = set()
    svc_holder = {}
    hb = {
        "group": args.group, "arm": args.arm, "tag": args.tag,
        "last_activity_ts": time.time(), "last_token_ts": None,
        "active_requests": 0, "total_requests": 0, "total_aux_requests": 0,
        "recent_reasoning_keys": 0, "server_restored_total": 0,
    }

    def emit(phase, **fields):
        rec = dict(at=now(), request=getattr(loc, "rid", None), phase=phase, **fields)
        with lock:
            with trace_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def touch_hb(**updates):
        with lock:
            hb["last_activity_ts"] = time.time()
            hb.update(updates)
            hb["active_requests"] = len(active_reqs)
            write_json(heartbeat_file, hb)

    old_make_handler = server.make_handler

    # Read-only parser rejection & V1.7 forward forensics
    _orig_parse_tool_call = frontend.parse_tool_call
    _orig_finish = frontend.OutputParser.finish

    def _observed_parse_tool_call(body, schema=None, notes=None, recover=False):
        try:
            return _orig_parse_tool_call(body, schema=schema, notes=notes, recover=recover)
        except Exception as exc:
            loc.last_parse_err = {
                "exc_type": type(exc).__name__,
                "exc_msg": str(exc)[:300],
                "recover": bool(recover),
                "body_len": len(body) if isinstance(body, str) else None,
                "body_preview": (body[:600] if isinstance(body, str) else repr(body)[:600]),
            }
            raise

    def _observed_finish(self, reason=None):
        unread_before = getattr(self, "unread", 0)
        notes_before = len(getattr(self, "notes", []))
        raw_tail = "".join(self._mixed_tail) if getattr(self, "_mixed_tail", None) is not None else self.buf
        loc.last_parse_err = None
        events = _orig_finish(self, reason=reason)
        unread_after = getattr(self, "unread", 0)
        new_notes = list(getattr(self, "notes", []))[notes_before:]
        fwd_notes = [n for n in new_notes if "schema mismatch forwarded" in str(n)]
        if fwd_notes:
            emitted_calls = [
                {
                    "name": e.call.name,
                    "args_keys": sorted(e.call.arguments.keys()) if isinstance(e.call.arguments, dict) else [],
                }
                for e in events
                if getattr(e, "kind", None) == "tool_call" and getattr(e, "call", None) is not None
            ]
            emit("v17_schema_forwarded", matched=getattr(loc, "matched", False),
                 arm=args.arm, notes=fwd_notes, calls=emitted_calls)
            print(f"[Q38-V17-FWD] ({args.group}/{args.arm}): {fwd_notes} | calls={emitted_calls}", flush=True)
        if unread_after > unread_before or getattr(loc, "last_parse_err", None) is not None:
            emitted_text = "".join(e.text for e in events if getattr(e, "kind", None) == "content")
            emit("parser_rejected", matched=getattr(loc, "matched", False),
                 arm=args.arm, reason=reason,
                 unread_delta=unread_after - unread_before,
                 unread_names=list(getattr(self, "unread_names", [])),
                 parse_err=getattr(loc, "last_parse_err", None),
                 raw_tail_len=len(raw_tail) if isinstance(raw_tail, str) else None,
                 raw_tail_preview=(raw_tail[:800] if isinstance(raw_tail, str) else ""),
                 emitted_preview=emitted_text[:200])
            print(f"[Q38-FORENSICS] parser_rejected ({args.group}/{args.arm}): err={getattr(loc, 'last_parse_err', None)} | emitted={emitted_text[:120]!r}", flush=True)
        return events

    frontend.parse_tool_call = _observed_parse_tool_call
    frontend.OutputParser.finish = _observed_finish

    def patched_make_handler(svc):
        svc_holder["svc"] = svc
        base_cls = old_make_handler(svc)

        class ObservedHandler(base_cls):
            def _openai(self, req):
                loc.rid = secrets.token_hex(8)
                msgs = req.get("messages") or []
                raw_str = str(msgs)
                tags = sorted(set(re.findall(r"QJ-[a-f0-9]{10}", raw_str)))
                loc.matched = (args.tag in tags)
                tools = req.get("tools") or []
                is_aux = (len(tools) == 0)
                with lock:
                    active_reqs.add(loc.rid)
                    hb["total_requests"] += 1
                    if is_aux:
                        hb["total_aux_requests"] += 1
                touch_hb(last_phase="post", last_req_matched=loc.matched, last_req_aux=is_aux)
                emit("post", group=args.group, arm=args.arm, matched=loc.matched, tags=tags,
                     route=self.path.split("?")[0], model_ok=(req.get("model") == MODEL),
                     messages=len(msgs), tools=len(tools), is_auxiliary=is_aux,
                     effort=req.get("reasoning_effort") or (req.get("reasoning") or {}).get("effort"),
                     prior_results=sum(1 for m in msgs if isinstance(m, dict) and m.get("role") == "tool"))
                try:
                    return super()._openai(req)
                finally:
                    emit("return_http", matched=loc.matched, is_auxiliary=is_aux)
                    with lock:
                        active_reqs.discard(loc.rid)
                    touch_hb(last_phase="return_http")

        return ObservedHandler

    server.make_handler = patched_make_handler

    class ObservedService(server.Service):
        def _restore_reasoning(self, messages, log=True):
            keys_before = len(self.recent_reasoning)
            client_before = sum(1 for m in messages if isinstance(m, dict)
                                and m.get("role") == "assistant" and m.get("reasoning_content"))
            res = super()._restore_reasoning(messages, log=log)
            after_count = sum(1 for m in messages if isinstance(m, dict)
                              and m.get("role") == "assistant" and m.get("reasoning_content"))
            restored_now = max(0, after_count - client_before)
            if restored_now:
                with lock:
                    hb["server_restored_total"] += restored_now
            emit("g4_restore", matched=getattr(loc, "matched", False),
                 keys_before=keys_before, client_provided=client_before, server_restored=restored_now)
            return res

        def render_prompt(self, msgs, tools, kw):
            matched = getattr(loc, "matched", False)
            is_aux = not tools
            p1_injected = False
            use_msgs = msgs
            if matched and not is_aux:
                already = any(
                    isinstance(m, dict) and m.get("role") in ("system", "developer")
                    and "【自主执行原则】" in str(m.get("content", ""))
                    for m in (msgs or [])
                )
                if not already:
                    use_msgs = [{"role": "system", "content": p1_text}] + list(msgs or [])
                    p1_injected = True
            result = super().render_prompt(use_msgs, tools, kw)
            if p1_injected:
                assert "【自主执行原则】" in result
            emit("template", matched=matched, is_auxiliary=is_aux, p1_injected=p1_injected,
                 p1_sha=p1_sha if p1_injected else None, effort=kw.get("reasoning_effort"),
                 tools_count=len(tools or []), memory=("MEMORY_SUMMARY BEGINS" in result),
                 full_access=("danger-full-access" in result))
            return result

        def _run(self, ids, thinking, tools, max_new, sampling, *a, **kw):
            it = super()._run(ids, thinking, tools, max_new, sampling, *a, **kw)
            t0 = time.monotonic()
            ttft = None
            last_hb_t = 0.0
            emit("generation", matched=getattr(loc, "matched", False), is_auxiliary=(not tools),
                 input_tokens=len(ids), thinking=thinking, max_new=max_new,
                 context=self.engine.max_context, mtp=bool(self.has_mtp),
                 tool_recovery=self.tool_call_recovery,
                 recent_reasoning_keys=len(self.recent_reasoning))
            try:
                for k, v in it:
                    now_m = time.monotonic()
                    if k == "event":
                        if ttft is None:
                            ttft = round((now_m - t0) * 1000.0, 1)
                        if now_m - last_hb_t >= 2.0:
                            last_hb_t = now_m
                            touch_hb(last_token_ts=time.time(), last_phase="streaming",
                                     recent_reasoning_keys=len(self.recent_reasoning))
                    elif k == "done":
                        touch_hb(last_token_ts=time.time(), last_phase="done",
                                 recent_reasoning_keys=len(self.recent_reasoning))
                        emit("done", matched=getattr(loc, "matched", False), is_auxiliary=(not tools),
                             finish=v.get("finish"), reasoning_tokens=v.get("reasoning_tokens"),
                             output_tokens=v.get("completion_tokens"), ttft_ms=ttft,
                             seconds=round(now_m - t0, 3),
                             recent_reasoning_keys_after=len(self.recent_reasoning))
                    yield k, v
            finally:
                it.close()

    server.Service = ObservedService

    info = {
        "group": args.group,
        "arm": args.arm,
        "tag": args.tag,
        "model": MODEL,
        "port": PORT,
        "started_at": now(),
        "status": "loading",
        "server_pid": os.getpid(),
        "frontend_sha256": front_sha,
        "server_sha256": srv_sha,
        "p1_sha256": p1_sha,
        "tool_call_recovery": cfg["tool_call_recovery"],
        "g2_selected": sel,
        "ram_before_free_gb": round(psutil.virtual_memory().available / (1024 ** 3), 2),
        **win_commit_gb(),
    }
    write_json(state_file, info)
    touch_hb(last_phase="loading")
    print(f"[Q38-SVC] Starting {args.group} ({args.arm}, tag={args.tag}, ctx={sel['max_context']}, kv={sel['kv']}, draft={sel.get('draft')}) ...", flush=True)

    stop_event = threading.Event()

    def watcher():
        t0 = time.monotonic()
        while not stop_event.is_set() and not ready_file.exists():
            time.sleep(0.4)
        if stop_event.is_set():
            return
        try:
            rdy = read_json(ready_file)
            load_sec = round(time.monotonic() - t0, 2)
            children = psutil.Process().children(recursive=True)
            eng = next((c for c in children if c.name().lower() == "strata.exe"), None)
            cmdline = eng.cmdline() if eng else []
            flags = {}
            for k in ("--max-context", "--kv", "--kv-resident", "--prefill", "--spec", "--draft", "--draft-conf", "--conversation-cache-mib"):
                flags[k] = [cmdline[i + 1] for i in range(len(cmdline) - 1) if cmdline[i] == k]
            codes = []
            for hdr in ({}, {"Authorization": f"Bearer {api_key}"}):
                conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
                conn.request("GET", "/v1/models", headers=hdr)
                resp = conn.getresponse()
                resp.read()
                codes.append(resp.status)
                conn.close()
            svc_obj = svc_holder.get("svc")
            init_g4_keys = len(svc_obj.recent_reasoning) if svc_obj is not None else -1
            assert codes == [401, 200], f"Auth failed: {codes}"
            assert init_g4_keys == 0, f"Initial recent_reasoning not empty: {init_g4_keys}"
            assert flags["--max-context"] == [str(sel["max_context"])], f"ctx drift: {flags}"
            assert flags["--kv"] == [str(sel["kv"])], f"kv drift: {flags}"
            assert flags["--kv-resident"] == [str(sel["kv_resident"])], f"kv-res drift: {flags}"
            assert flags["--conversation-cache-mib"] == [str(sel.get("conv_cache_mib", 0))], f"conv-cache drift: {flags}"
            eng_exe = eng.exe() if eng else ""
            assert "0.1.93" in eng_exe, f"Wrong engine version: {eng_exe}"

            vm = psutil.virtual_memory()
            info.update({
                "status": "ready",
                "ready_at": now(),
                "load_seconds": load_sec,
                "ready_payload": rdy,
                "engine_pid": eng.pid if eng else None,
                "engine_exe": eng_exe,
                "engine_flags": flags,
                "initial_recent_reasoning_keys": init_g4_keys,
                "auth_probe_codes": codes,
                "ram_after_load_free_gb": round(vm.available / (1024 ** 3), 2),
                "ram_after_load_used_pct": vm.percent,
                "commit_after_load": win_commit_gb(),
            })
            write_json(state_file, info)
            touch_hb(last_phase="ready", recent_reasoning_keys=init_g4_keys)
            print(f"[Q38-SVC] READY {args.group} ({args.arm}) in {load_sec}s | EnginePID={info['engine_pid']} | Flags={flags} | FreeRAM={info['ram_after_load_free_gb']}GB | Commit={info['commit_after_load']}", flush=True)
            while not stop_event.wait(0.6):
                if stop_file.exists():
                    info.update({"status": "stopping", "updated_at": now()})
                    write_json(state_file, info)
                    print(f"[Q38-SVC] STOP received for {args.group}, shutting down...", flush=True)
                    _thread.interrupt_main()
                    return
        except Exception as exc:
            info.update({"status": "watcher_error", "error": repr(exc), "updated_at": now()})
            write_json(state_file, info)
            print(f"[Q38-SVC] Watcher error: {exc!r}", flush=True)
            _thread.interrupt_main()

    threading.Thread(target=watcher, daemon=True).start()

    sys.argv = [
        "serve.server",
        "--engine", "strata",
        "--config", str(run_json),
        "--tokenizer", cfg["tokenizer"],
        "--host", "127.0.0.1",
        "--port", str(PORT),
        "--offline",
        "--strict-model",
        "--shutdown-timeout", "60",
        "--ready-file", str(ready_file),
    ]
    exit_code = None
    try:
        exit_code = server.main()
    finally:
        stop_event.set()
        svc_obj = svc_holder.get("svc")
        info.update({
            "status": "stopped",
            "stopped_at": now(),
            "exit_code": exit_code,
            "final_recent_reasoning_keys": len(svc_obj.recent_reasoning) if svc_obj is not None else None,
            "total_requests": hb["total_requests"],
            "total_aux_requests": hb["total_aux_requests"],
            "server_restored_total": hb["server_restored_total"],
            "commit_after_stop": win_commit_gb(),
        })
        write_json(state_file, info)
        print(f"[Q38-SVC] STOPPED {args.group} (exit={exit_code}, reqs={hb['total_requests']}, aux={hb['total_aux_requests']}, g4_keys={info['final_recent_reasoning_keys']}, restored={hb['server_restored_total']})", flush=True)


if __name__ == "__main__":
    main()
