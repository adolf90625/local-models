"""Codex-only local model launcher (Qwen4 / Qwen3.8 / Glimmer 1.5 30B). Run with the Python bundled with Strata."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import tomllib
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
BASE = ROOT.parent / "dsh-optimized-v1"
STRATA = Path(os.environ["LOCALAPPDATA"]) / "Strata"
TERM = STRATA / "terminal/current"
STATE = STRATA / "codex-local-v1"
MAGPIE = Path.home() / ".config/magpie"
PWSH = Path(os.environ["ProgramFiles"]) / "PowerShell/7/pwsh.exe"
sys.path.insert(0, str(TERM))
sys.modules["_wmi"] = None  # Same workaround as strata.py for the bundled Windows Python.
from strata_control import engine_component, profiles, runtime, shape_engine

MODELS = {
    "qwen4": ("Qwen4", 8095, "strata-qwen4-1m", "qwen4-35b-a3b-ud-q4_k_xl", "high"),
    "qwen38": ("Qwen3.8", 8096, "strata-qwen3-8-flash-next-sc117-512k", "qwen3.8-flash-next-iq3_s", "high"),
    "glimmer": ("Glimmer 1.5 30B", 8098, "strata-glimmer-1-5-30b", "glimmer-chips-ud-q4_k_xl", "high"),
}
DEFAULT_KV = {"qwen4": "fp16", "qwen38": "int8", "glimmer": "q8_0"}
KVS = ("fp16", "int8", "k8v4", "q4_0")
MODEL_KVS = {
    "qwen4": KVS,
    "qwen38": KVS,
    "glimmer": ("q8_0", "q4_1", "fp16"),
}
GLIMMER_KV_MAP = {"fp16": "fp16", "int8": "q8_0", "k8v4": "q4_1", "q4_0": "q4_1", "q8_0": "q8_0", "q4_1": "q4_1"}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def provider_key(model):
    _, port, provider, model_id, _ = MODELS[model]
    entries = read_json(MAGPIE / "providers.json")["providers"]
    match = [p for p in entries if p.get("id") == provider]
    require(len(match) == 1, f"请检查 magpie 中的供应商 {provider}")
    cfg = match[0]
    require(cfg.get("chat", "").rstrip("/") == f"http://127.0.0.1:{port}/v1"
            and model_id in cfg.get("models", []), "magpie 的本机端口或模型 ID 已变更。")
    key = cfg.get("key")
    require(isinstance(key, str) and key.strip().lower() not in ("", "none"), "缺少本机接口凭据。")
    return key


def name_of(model):
    return {
        "qwen4": "codex-local-qwen4-1m",
        "qwen38": "codex-local-qwen38-256k",
        "glimmer": "codex-local-glimmer-256k",
    }[model]


def guard_glimmer():
    """Supplement dsh-optimized-v1/guard.ps1 for Glimmer (strata-glimmer.exe + port 8098)."""
    probe = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq strata-glimmer.exe", "/NH"],
        capture_output=True, encoding="utf-8", errors="replace", timeout=10,
    )
    require("strata-glimmer.exe" not in probe.stdout.lower(),
            "检测到正在运行的 strata-glimmer.exe，请先停止现有模型。")
    with socket.socket() as client:
        client.settimeout(1)
        require(client.connect_ex(("127.0.0.1", 8098)) != 0,
                "端口 8098 已被占用，请先停止现有 Glimmer 服务。")


@contextmanager
def local_env(folder, key=None):
    # Isolate Strata's automatic profile repair from the original launcher's profiles.
    values = {"STRATA_PROFILE_DIR": str(folder / "profiles"), "STRATA_NO_ACQUIRE": "1",
              "PYTHONNOUSERSITE": "1", "PYTHONUTF8": "1", "PYTHONPATH": "", "PYTHONHOME": ""}
    if key is not None:
        values["STRATA_API_KEY"] = key
    old = {k: os.environ.get(k) for k in values}
    try:
        os.environ.update(values)
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def run_helper(script, *args):
    subprocess.run([PWSH, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                    BASE / script, *args], check=True)


def _expand_vars(obj):
    if isinstance(obj, str):
        return os.path.expandvars(obj)
    if isinstance(obj, list):
        return [_expand_vars(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _expand_vars(v) for k, v in obj.items()}
    return obj


def prepare(model, kv, folder):
    """Build only this launcher's runtime file, then ask Strata for its no-start plan."""
    label, port, _, model_id, effort = MODELS[model]
    name = name_of(model)
    require(kv in MODEL_KVS[model] and profiles.profile_dir() == folder / "profiles", "配置目录或 KV 档位错误。")
    cfg = _expand_vars(profiles.read_run_config(ROOT / (model + ".json")))
    require(cfg["model_name"] == model_id and cfg["host"] == "127.0.0.1" and cfg["port"] == port
            and cfg["reasoning_effort"] == effort and not cfg.get("api_key"), "模型模板与预期不一致。")
    if model == "qwen4":
        engine = shape_engine.find("q4_lite")
    elif model == "glimmer":
        engine = shape_engine.find("glimmer")
    else:
        engine = engine_component.resolve()
    cfg["log"] = str(folder / f"{name}.engine.log")
    args = cfg["args"]
    args[args.index("--kv") + 1] = kv
    paths = [engine.exe, cfg["cwd"], cfg["tokenizer"]]
    if model == "glimmer":
        for key in ("glimmer_mmproj", "glimmer_draft"):
            if cfg.get(key):
                paths.append(cfg[key])
    else:
        cfg["vision"]["exe"] = str(engine.exe.with_name("strata-vision.exe"))
        paths.extend([cfg["vision"]["exe"], cfg["vision"]["mmproj"]])
        if cfg.get("qwen4_mtp"):
            paths.append(cfg["qwen4_mtp"])
    paths.extend(a for a in args if Path(a).is_absolute())
    for path in paths:
        require(Path(path).exists(), f"缺少本地资源 {path}")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.json"
    saved = profiles.profile_dir() / (name + ".json")
    if saved.exists():
        profile, _ = profiles.load(name)
        require(Path(profile["source_config"]) == path.resolve() and not profile["overrides"],
                "同名配置已被改动，请检查独立运行目录。")
    # The JSON here is generated, never a source or an old DSH launch file.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as output:
        json.dump(cfg, output, ensure_ascii=False, indent=2)
    Path(output.name).replace(path)
    if not saved.exists():
        profiles.create(name, str(path))
    # Public CLI --plan calls the same planner as runtime.start, without starting a host.
    result = subprocess.run([sys.executable, "-B", "-s", TERM / "strata.py", "runtime", "start",
                             "--profile", name, "--plan", "--json"], capture_output=True,
                            encoding="utf-8", timeout=60)
    require(result.returncode == 0, f"Strata 无法规划 {name}，请检查 {path}。")
    info = json.loads(result.stdout)["plan"]
    plan = info["launch"]
    effective, argv = plan["effective"], plan["engine_argv"]
    require(plan["model_name"] == model_id and effective["host"] == "127.0.0.1"
            and effective["port"] == port and effective["offline"], "本机端口或离线选项异常。")
    if model == "glimmer":
        require(effective["parallel"] == 1, "Glimmer 必须使用一个并发槽位。")
        flags = {"--ctx": "262144", "--kv": kv, "--parallel": "1", "--draft-k": "7", "--vision-mode": "cpu"}
        for flag, value in flags.items():
            require(argv.count(flag) == 1 and argv[argv.index(flag) + 1] == value, f"{flag} 与预期不一致。")
        for req_path_flag in ("--model", "--draft", "--mmproj"):
            require(argv.count(req_path_flag) == 1 and Path(argv[argv.index(req_path_flag) + 1]).is_file(),
                    f"Glimmer 缺少或重复参数 {req_path_flag}。")
        print(f"[通过] {label}  127.0.0.1:{port}  256K  KV {kv}  DFlash-2(k=7)  "
              f"思考 {effort}  单路  CPU 视觉  引擎 {engine.version}", flush=True)
    else:
        max_ctx = "1048576" if model == "qwen4" else "262144"
        ctx_label = "1M" if model == "qwen4" else "256K"
        flags = {"--max-context": max_ctx, "--kv": kv, "--prefill": "auto",
                 "--kv-resident": "20480", "--conversation-cache-mib": "0"}
        if model == "qwen4":
            flags["--batch"] = "1"
        else:
            require(effective["parallel"] == 1, "Qwen3.8 必须使用一个并发槽位。")
            flags["--draft"] = "dflash2"
            flags["--spec"] = "6"
            flags["--draft-conf"] = "0.7"
        for flag, value in flags.items():
            require(argv.count(flag) == 1 and argv[argv.index(flag)+1] == value, f"{flag} 与预期不一致。")
        require("--rope-scaling" not in argv and "--rope-scale" not in argv, f"{ctx_label} 配置仍有额外位置缩放。")
        draft_tag = "  DFlash2(selq4)" if model == "qwen38" else ""
        print(f"[通过] {label}  127.0.0.1:{port}  {ctx_label}  KV {kv}  驻留 {flags['--kv-resident']}  "
              f"会话缓存 0MiB{draft_tag}  思考 {effort}  单路  CPU 视觉  引擎 {engine.version}", flush=True)
    return info


def check():
    for path in (PWSH, BASE / "brain.ps1", BASE / "guard.ps1"):
        require(path.is_file(), f"缺少 {path}")
    with tempfile.TemporaryDirectory(prefix="codex-strata-plan-") as tmp:
        for model in MODELS:
            with local_env(Path(tmp), provider_key(model)):
                for kv in MODEL_KVS[model]:
                    prepare(model, kv, Path(tmp))
    print("离线预检完成。只检查文件和启动计划，未加载模型。")


def active():
    with local_env(STATE):
        result = {}
        for model in MODELS:
            status = runtime.status(name_of(model))
            if status["state"] != "stopped":
                result[model] = status
        return result


def show_status():
    found = active()
    for model, state in found.items():
        path = STATE / (name_of(model) + ".json")
        args = read_json(path)["args"] if path.is_file() else []
        kv = args[args.index("--kv")+1] if "--kv" in args else "?"
        print(f"Codex {MODELS[model][0]}   {state['state']}   KV {kv}")
    if not found:
        print("没有 Codex 版实例。")
    for port in (8080, 8095, 8096, 8097, 8098, 8189):
        with socket.socket() as client:
            client.settimeout(1)
            print(f"  {port}  " + ("正在监听" if client.connect_ex(("127.0.0.1", port)) == 0 else "未连接"))
    sys.stdout.flush()
    subprocess.run(["nvidia-smi", "--query-gpu=name,memory.used,memory.free", "--format=csv"], check=True)


def start(model, kv):
    label, port, provider, model_id, effort = MODELS[model]
    name = name_of(model)
    if model == "glimmer" and kv == "fp16":
        print("提示：4090 上 Glimmer 256K FP16 会触发 22.3 GiB 显存缩容悬崖（复用归零），日常强烈推荐 q8_0。")
    print(f"将启动 {label}。原显存脚本会暂停 ComfyUI，可能结束 SoVITS。请先保存工作。")
    if input("输入 Y 继续，直接回车取消 > ").strip().lower() != "y":
        return
    with local_env(STATE):
        # A shared lock across all Codex models closes the two-menu startup race.
        with profiles._lock("codex-menu"):
            # A dead owner's stale record is reclaimed by Strata after the resource checks.
            running = active()
            require(all(s["state"] == "stale" for s in running.values()),
                    "已存在 Codex 版实例。请先用 5 查看、4 停止。")
            run_helper("guard.ps1")
            guard_glimmer()
            key = provider_key(model)
            with local_env(STATE, key):
                plan = prepare(model, kv, STATE)
            run_helper("brain.ps1", "free-vram")
            run_helper("guard.ps1")
            guard_glimmer()
            print("正在加载权重并验证本机服务，请稍候…", flush=True)
            with local_env(STATE, key):
                state = runtime.start(name, wait=300, expected_source_sha256=plan["source_sha256"],
                                      expected_profile_revision=plan["launch"]["profile_revision"])
            require(state.get("state") == "ready",
                    f"未就绪（{state.get('state')}），请用 5 查看。日志见 {STRATA / 'runtime' / (name+'.server.log')}")
    ctx_label = "1M" if model == "qwen4" else "256K"
    extra = "DFlash-2 k=7，CPU 视觉，" if model == "glimmer" else "会话缓存 0MiB，"
    print(f"已就绪 http://127.0.0.1:{port}/v1\n桌面 Codex 请选择 {provider}/{model_id}，思考选 {effort}。")
    print(f"当前服务上限为 {ctx_label}（KV {kv}，{extra}已启用 G1 V1.7 双通道解析器）。可用 1 打开专用 CLI。")


def stop():
    running = active()
    if not running:
        print("没有 Codex 版实例。原菜单启动的模型请用原菜单停止。")
        return
    for model, current in running.items():
        owner = current.get("owner_id")
        require(owner and current["state"] in ("ready", "starting", "failed"),
                "无法核实进程归属，已跳过。请用 5 查看。")
        if input(f"停止 Codex 版 {MODELS[model][0]}？会中断其请求。输入 Y 确认 > ").strip().lower() != "y":
            continue
        with local_env(STATE):
            result = runtime.stop(name_of(model), timeout=180, expected_owner_id=owner,
                                  expected_instance_id=current.get("instance_id"))
        require(result.get("ok"), "实例可能已改变或尚未退出，请用 5 核对。")
        print("已停止。若需恢复 ComfyUI，请选 7。")


def cli_args(model, project):
    _, _, provider, model_id, effort = MODELS[model]
    ctx_win, compact_lim = (1048576, 262144) if model == "qwen4" else (262144, 196608)
    return ["-C", str(project), "-m", f"{provider}/{model_id}", "-c", 'model_provider="magpie"',
            "-c", f"model_context_window={ctx_win}", "-c", f"model_auto_compact_token_limit={compact_lim}",
            "-c", f'model_reasoning_effort="{effort}"', "--sandbox", "workspace-write",
            "--ask-for-approval", "on-request"]


def open_cli():
    ready = [m for m, s in active().items() if s["state"] == "ready"]
    require(len(ready) == 1, "请先选择 2、3 或 G，等 Codex 版模型启动成功。")
    model = ready[0]
    provider_key(model)
    config = tomllib.loads((Path.home()/".codex/config.toml").read_text("utf-8-sig"))
    url = urlsplit(config["model_providers"]["magpie"]["base_url"])
    require(url.hostname == "127.0.0.1" and f"127.0.0.1:{url.port}" == read_json(MAGPIE/"gateway.json")["addr"],
            "请检查 magpie 的本机网关和 Codex 配置。")
    with socket.create_connection((url.hostname, url.port), timeout=2):
        pass
    if model == "qwen4":
        print("本次 CLI 使用 1M 工作窗口、256K 自动压缩、high 思考。Qwen4 可写工作区，建议选隔离副本。")
    elif model == "glimmer":
        print("本次 CLI 使用 256K 工作窗口、192K 自动压缩、high 思考。Glimmer 使用 workspace-write 隔离可写，建议选隔离副本。")
    else:
        print("本次 CLI 使用 256K 工作窗口、192K 自动压缩、high 思考。Qwen3.8 使用 workspace-write 隔离可写，建议选隔离副本。")
    raw = input("输入或拖入本地项目目录，回车取消 > ").strip().strip('"')
    if not raw:
        return
    project = Path(raw).resolve(strict=True)
    require(project.is_dir(), "请选择目录。")
    command = "(Get-AppxPackage -Name OpenAI.Codex | Select-Object -First 1).InstallLocation"
    app = subprocess.check_output([PWSH, "-NoProfile", "-Command", command], encoding="utf-8").strip()
    exe = Path(app) / "app/resources/codex.exe"
    require(exe.is_absolute() and exe.is_file(), "未找到 Codex CLI。仍可从桌面应用选择本地模型。")
    subprocess.run([exe, *cli_args(model, project)], cwd=project, check=True)


def menu():
    kv_override = None
    while True:
        kv_label = f"手动 {kv_override}" if kv_override else "自动推荐(Q4:fp16 / Q3.8:int8 / GL:q8_0)"
        print(f"""
  Codex 本地模型  |  Qwen4 1M / Qwen3.8 256K / Glimmer 256K · KV {kv_label} · G1 V1.7
  ──────────────────────────────────────────────────────────────────────────────────
  1   打开 Codex CLI  ·  先启动模型，再选项目目录
  2   启动 Qwen4      ·  极速编程主力    8095    1M · fp16 · high · 缓存0
  3   启动 Qwen3.8    ·  重型深度攻坚    8096    256K · int8 · DFlash2 · high · 缓存0
  G   启动 Glimmer    ·  轻量去审查识图  8098    256K · q8_0 · DFlash2 · high · 38G内存
  4   只停止 Codex 版模型            5   查看端口与显存
  6   释放显存                      7   恢复 ComfyUI
  8   选择下次启动的 KV 精度         9   离线预检（不加载模型）
  0   退出菜单，保留运行中的模型
  ──────────────────────────────────────────────────────────────────────────────────
  两套入口共用显卡和端口。请用启动该模型的菜单停止它。
  选项 1：Qwen4 1M/256K压缩，Qwen3.8 & Glimmer 256K/192K压缩（均为隔离可写 workspace-write）。""")
        choice = input("选择 > ").strip().lower()
        try:
            if choice == "0":
                return
            if choice in ("2", "3", "g", "10"):
                target = {"2": "qwen4", "3": "qwen38", "g": "glimmer", "10": "glimmer"}[choice]
                if kv_override:
                    kv = GLIMMER_KV_MAP[kv_override] if target == "glimmer" else kv_override
                else:
                    kv = DEFAULT_KV[target]
                start(target, kv)
            elif choice == "8":
                print("0  自动推荐（Qwen4=FP16 / Qwen3.8=INT8 / Glimmer=Q8_0，4090实测黄金档）")
                print("1  FP16    2  INT8(Glimmer→Q8_0)    3  K8V4(Glimmer→Q4_1)    4  Q4_0(Glimmer→Q4_1)")
                option = input("本菜单内生效，重启菜单恢复自动推荐 > ").strip()
                if option == "0":
                    kv_override = None
                elif option in ("1", "2", "3", "4"):
                    kv_override = KVS[int(option)-1]
            elif choice == "6":
                if input("可能结束 ComfyUI 和 SoVITS。已保存工作？输入 Y 继续 > ").strip().lower() == "y":
                    run_helper("brain.ps1", "free-vram")
            elif choice == "7":
                run_helper("guard.ps1")
                guard_glimmer()
                run_helper("brain.ps1", "restore-comfyui")
            elif choice in ("1", "4", "5", "9"):
                {"1": open_cli, "4": stop, "5": show_status, "9": check}[choice]()
            else:
                print("请输入 0 至 9 或 G。")
        except subprocess.CalledProcessError as exc:
            print(f"操作未完成，退出码 {exc.returncode}。请检查上方提示。")
        except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired) as exc:
            print(f"操作未完成。{exc}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--status", action="store_true")
    options = parser.parse_args()
    try:
        if options.check:
            check()
        elif options.status:
            show_status()
        else:
            menu()
    except (KeyboardInterrupt, EOFError):
        print("\n已退出菜单。")
