"""Per-group isolated Strata Control 0.1.93 + q4_lite 0.1.93 + G1 V1.7 service for G3 & T1.
Enforces:
- Fresh Service & engine PID per group (G3)
- --conversation-cache-mib 0 (prevents host RAM/Commit staircase observed in G2 Argus telemetry)
- Exact arm control (N0: tool_call_recovery=False, N1: tool_call_recovery=True)
- P1.txt system prompt injection on requests carrying the active group's QJ-* tag
- Live G4 recent_reasoning & auxiliary-request telemetry + per-token heartbeat for Stall Watchdog
Zero edits to official Strata or prior experiment directories."""
from pathlib import Path
import sys, os, json, hashlib, time, threading, http.client, datetime, re, secrets, _thread, argparse
import psutil

ROOT = Path(__file__).resolve().parent
PROJ = ROOT.parent
V17_CANDIDATE = PROJ / "M5remake-G1-CPU-V1.7-20261224" / "candidate"
V17_EXPECTED_FRONT_SHA = "5de9307cdcaea90c507254f84a24dbf4360ca1b5314c210a3ecc401873d8e682"
ENGINE_0193_DIR = Path(os.environ["LOCALAPPDATA"]) / "Strata" / "components" / "shapes" / "q4_lite" / "engine" / "0.1.93-windows-x86_64-cuda-cuda13"
CONTROL = Path(os.environ["LOCALAPPDATA"]) / "Strata" / "components" / "control" / "0.1.93"
P1_PATH = PROJ / "M5remake-V2-work" / "config" / "P1.txt"
MAGPIE_PROVIDERS = Path.home() / ".config" / "magpie" / "providers.json"
MODEL = "qwen4-35b-a3b-ud-q4_k_xl"

sys.path[:0] = [str(V17_CANDIDATE), str(CONTROL), str(CONTROL / "tools")]
from serve import server, frontend


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")


def read_json(p: Path):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def write_json(p: Path, obj):
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    tmp.replace(p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", required=True)
    ap.add_argument("--arm", choices=("N0", "N1"), required=True)
    ap.add_argument("--tag", required=True, help="Active group QJ-xxxxxxxxxx tag for P1 injection")
    ap.add_argument("--conv-cache-mib", type=int, default=0)
    args = ap.parse_args()

    # Verify exact module resolution (V1.7 frontend + official 0.1.93 server)
    front_path = Path(frontend.__file__).resolve()
    srv_path = Path(server.__file__).resolve()
    assert front_path == (V17_CANDIDATE / "serve" / "frontend.py").resolve(), f"Wrong frontend: {front_path}"
    assert srv_path == (V17_CANDIDATE / "serve" / "server.py").resolve(), f"Wrong server: {srv_path}"
    front_sha = sha(front_path)
    srv_sha = sha(srv_path)
    assert front_sha == V17_EXPECTED_FRONT_SHA, f"V1.7 frontend.py sha drift: {front_sha}"
    assert srv_sha == sha(CONTROL / "serve" / "server.py"), "server.py drift from 0.1.93"

    # Load P1.txt
    p1_text = P1_PATH.read_bytes().decode("utf-8")
    p1_sha = hashlib.sha256(p1_text.encode("utf-8")).hexdigest()
    p1_frame = "<|im_start|>system\n" + p1_text + "<|im_end|>\n"

    # Verify Magpie gateway & key (in-memory only)
    sockets = psutil.net_connections("tcp")
    gw = [s for s in sockets if s.status == "LISTEN" and s.laddr.port == 3425]
    assert gw and gw[0].laddr.ip == "127.0.0.1", "Magpie gateway 3425 not listening"
    assert not any(s.status == "LISTEN" and s.laddr.port == 8095 for s in sockets), "Port 8095 already in use"
    prov = next(v for v in read_json(MAGPIE_PROVIDERS)["providers"] if v["id"] == "strata-qwen4-1m")
    assert prov["chat"].rstrip("/") == "http://127.0.0.1:8095/v1" and MODEL in prov["models"] and prov["key"]
    api_key = prov["key"]

    # Build isolated run directory & config
    group_dir = ROOT / "runs" / args.group
    svc_dir = group_dir / "service"
    svc_dir.mkdir(parents=True, exist_ok=True)
    base_cfg_path = PROJ / "M5remake-V2-work" / "config" / args.arm / "run.json"
    cfg = read_json(base_cfg_path)
    assert cfg["tool_call_recovery"] is (args.arm == "N1"), "Arm config mismatch"
    cfg["exe"] = str(ENGINE_0193_DIR / "strata.exe")
    cfg["cwd"] = str(CONTROL)
    if isinstance(cfg.get("vision"), dict):
        cfg["vision"]["exe"] = str(ENGINE_0193_DIR / "strata-vision.exe")
    assert Path(cfg["exe"]).is_file(), f"Missing 0.1.93 engine: {cfg['exe']}"
    assert Path(cfg["vision"]["exe"]).is_file(), f"Missing 0.1.93 vision: {cfg['vision']['exe']}"
    cfg["port"] = 8095
    cfg["log"] = str(svc_dir / "engine.log")
    # Explicitly cap/disable host RAM conversation cache to protect Commit headroom
    eng_args = list(cfg.get("args") or [])
    if "--conversation-cache-mib" not in eng_args:
        eng_args.extend(["--conversation-cache-mib", str(args.conv_cache_mib)])
    cfg["args"] = eng_args

    run_json = svc_dir / "run.json"
    write_json(run_json, cfg)
    write_json(svc_dir / "run.shared-settings.json", {"max_tokens": 393216})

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
    hb = {"group": args.group, "arm": args.arm, "tag": args.tag, "last_activity_ts": time.time(),
          "last_token_ts": None, "active_requests": 0, "total_requests": 0, "total_aux_requests": 0,
          "recent_reasoning_keys": 0, "server_restored_total": 0}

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

    # Read-only parser rejection forensics: captures exact ValueError & raw rejected tail
    # without altering a single byte of frontend.py or any parser return value.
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
            emitted_calls = [{"name": e.call.name, "args_keys": sorted(e.call.arguments.keys()) if isinstance(e.call.arguments, dict) else []}
                             for e in events if getattr(e, "kind", None) == "tool_call" and getattr(e, "call", None) is not None]
            emit("v17_schema_forwarded", matched=getattr(loc, "matched", False),
                 arm=args.arm, notes=fwd_notes, calls=emitted_calls)
            print(f"[T1-V17-FWD] ({args.group}/{args.arm}): {fwd_notes} | calls={emitted_calls}", flush=True)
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
            print(f"[T1-FORENSICS] parser_rejected ({args.group}/{args.arm}): err={getattr(loc, 'last_parse_err', None)} | emitted={emitted_text[:120]!r}", flush=True)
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
            original = super().render_prompt(msgs, tools, kw)
            matched = getattr(loc, "matched", False)
            is_aux = not tools
            result = original
            p1_injected = False
            if matched and not is_aux:
                split = original.find("<|im_start|>user\n")
                if split >= 0 and p1_frame not in original:
                    result = original[:split] + p1_frame + original[split:]
                    assert result.count(p1_frame) == 1 and result.replace(p1_frame, "", 1) == original
                    p1_injected = True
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
        "started_at": now(),
        "status": "loading",
        "server_pid": os.getpid(),
        "frontend_sha256": front_sha,
        "server_sha256": srv_sha,
        "p1_sha256": p1_sha,
        "tool_call_recovery": cfg["tool_call_recovery"],
        "conv_cache_mib": args.conv_cache_mib,
        "ram_before_free_gb": round(psutil.virtual_memory().available / (1024**3), 2),
    }
    write_json(state_file, info)
    touch_hb(last_phase="loading")
    print(f"[T1-SVC] Starting {args.group} ({args.arm}, tag={args.tag}, conv_cache={args.conv_cache_mib} MiB) ...", flush=True)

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
            eng = next((c for c in children if c.name().lower() in ("strata.exe", "strata-q4-lite.exe")), None)
            cmdline = eng.cmdline() if eng else []
            flags = {}
            for k in ("--max-context", "--kv", "--kv-resident", "--batch", "--prefill", "--spec", "--conversation-cache-mib"):
                flags[k] = [cmdline[i + 1] for i in range(len(cmdline) - 1) if cmdline[i] == k]
            has_mmap = any("mmap" in x.lower() for x in cmdline)
            codes = []
            for hdr in ({}, {"Authorization": f"Bearer {api_key}"}):
                conn = http.client.HTTPConnection("127.0.0.1", 8095, timeout=10)
                conn.request("GET", "/v1/models", headers=hdr)
                resp = conn.getresponse()
                resp.read()
                codes.append(resp.status)
                conn.close()
            svc_obj = svc_holder.get("svc")
            init_g4_keys = len(svc_obj.recent_reasoning) if svc_obj is not None else -1
            assert codes == [401, 200], f"Auth failed: {codes}"
            assert init_g4_keys == 0, f"Initial recent_reasoning not empty: {init_g4_keys}"
            assert not has_mmap, "Unexpected mmap flag"
            assert flags["--max-context"] == ["1048576"] and flags["--kv"] == ["fp16"] and flags["--kv-resident"] == ["20480"] and flags["--batch"] == ["1"] and flags["--spec"] == ["3"], f"Flag drift: {flags}"
            assert flags["--conversation-cache-mib"] == [str(args.conv_cache_mib)], f"Conv cache flag drift: {flags}"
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
                "has_mmap": has_mmap,
                "initial_recent_reasoning_keys": init_g4_keys,
                "auth_probe_codes": codes,
                "ram_after_load_free_gb": round(vm.available / (1024**3), 2),
                "ram_after_load_used_pct": vm.percent,
            })
            write_json(state_file, info)
            touch_hb(last_phase="ready", recent_reasoning_keys=init_g4_keys)
            print(f"[T1-SVC] READY {args.group} ({args.arm}) in {load_sec}s | EnginePID={info['engine_pid']} | G4Keys={init_g4_keys} | Flags={flags} | FreeRAM={info['ram_after_load_free_gb']}GB", flush=True)
            while not stop_event.wait(0.6):
                if stop_file.exists():
                    info.update({"status": "stopping", "updated_at": now()})
                    write_json(state_file, info)
                    print(f"[T1-SVC] STOP received for {args.group}, shutting down...", flush=True)
                    _thread.interrupt_main()
                    return
        except Exception as exc:
            info.update({"status": "watcher_error", "error": repr(exc), "updated_at": now()})
            write_json(state_file, info)
            print(f"[T1-SVC] Watcher error: {exc!r}", flush=True)
            _thread.interrupt_main()

    threading.Thread(target=watcher, daemon=True).start()

    sys.argv = [
        "serve.server",
        "--engine", "strata",
        "--config", str(run_json),
        "--tokenizer", cfg["tokenizer"],
        "--host", "127.0.0.1",
        "--port", "8095",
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
        })
        write_json(state_file, info)
        print(f"[T1-SVC] STOPPED {args.group} (exit={exit_code}, reqs={hb['total_requests']}, aux={hb['total_aux_requests']}, g4_keys={info['final_recent_reasoning_keys']}, restored={hb['server_restored_total']})", flush=True)


if __name__ == "__main__":
    main()
