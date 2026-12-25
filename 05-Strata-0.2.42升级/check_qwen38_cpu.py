"""Stage 1/2 CPU-only offline verification for Qwen3.8-Flash-Next IQ3_S on Strata 0.1.94 + G1 V1.7."""
import hashlib
import json
import os
import sys
import threading
from pathlib import Path

sys.dont_write_bytecode = True
sys.modules["_wmi"] = None

STRATA = Path(os.environ["LOCALAPPDATA"]) / "Strata"
CTRL = STRATA / "components" / "control" / "0.1.94"
TERM = STRATA / "terminal" / "0.1.94"
PACKS_DIR = Path(os.environ.get("STRATA_PACKS_DIR", str(Path.home() / "packs")))
TOK_DIR = PACKS_DIR / "iq3_s" / "tokenizer"
ADAPT_ROOT = Path(os.environ.get("ADAPT_ROOT", str(Path(__file__).resolve().parents[1])))
CODEX_TOOLS_JSON = ADAPT_ROOT / "03-CPU离线门禁套件" / "config" / "codex_19_tools.json"
P1_PATH = ADAPT_ROOT / "04-双通道评测与G5沙箱工具" / "t1_runner" / "P1.txt"
EXPECTED_V17_SHA = "e86f85fc76f60e773c19fa705953636dee0caafbb2bc8a7d01d6aeb7125e36dc"

sys.path[:0] = [str(TERM), str(TERM / "tools")]
from serve import frontend, server
import strata_tokenizer as st


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load_q38_tokenizer():
    vocab = json.loads((TOK_DIR / "vocab.json").read_text(encoding="utf-8-sig"))
    tokens = [None] * len(vocab)
    for w, i in vocab.items():
        tokens[i] = w
    meta = json.loads((TOK_DIR / "tokenizer.json").read_text(encoding="utf-8-sig"))
    merges = (TOK_DIR / "merges.txt").read_text(encoding="utf-8-sig").split("\n")
    ttypes = json.loads((TOK_DIR / "token_type.json").read_text(encoding="utf-8-sig"))
    return st.Tokenizer(
        tokens, merges, ttypes,
        meta.get("pre") or "qwen35",
        meta.get("special_ids") or None,
        normalizer=meta.get("normalizer"),
    )


class Q38Tape:
    batch = False
    max_context = 262144
    gen = 1
    last = None
    info = {}

    def __init__(self, tok):
        self.tok = tok
        self.payload = ""

    def generate(self, prompt, room, sampling, cancel):
        ids = self.tok.encode(self.payload, parse_special=True)
        if room is not None and room > 0 and len(ids) >= room:
            yield from ids[:room]
            return
        yield from ids
        yield 248046


def main():
    report = {"checks": {}, "effort_matrix": {}, "tape_cases": []}

    # 1. SHA256 checks
    c_sha = sha256(CTRL / "serve" / "frontend.py")
    t_sha = sha256(TERM / "serve" / "frontend.py")
    tpl_pack_sha = sha256(TOK_DIR / "chat_template.jinja")
    tpl_srv_sha = sha256(TERM / "serve" / "chat_template.jinja")
    assert c_sha == EXPECTED_V17_SHA and t_sha == EXPECTED_V17_SHA, (c_sha, t_sha)
    assert tpl_pack_sha == tpl_srv_sha
    report["checks"]["frontend_v17_sha_both_paths"] = c_sha
    report["checks"]["chat_template_sha_match"] = tpl_pack_sha

    # 2. Load tokenizer & template under family=None (Qwen3.8)
    tok = load_q38_tokenizer()
    tpl = frontend.ChatTemplate(TOK_DIR / "chat_template.jinja")
    frontend.use_family(None)
    parser_cls = frontend.parser_for_template(tpl.source)
    assert parser_cls is frontend.OutputParser
    inst = parser_cls(thinking=True, tools=[], stream_tools=True)
    assert inst.stream_tools is False
    report["checks"]["parser_cls"] = parser_cls.__name__
    report["checks"]["stream_tools"] = inst.stream_tools

    # 3. Special tokens check
    tok_check = {}
    for s in ("<think>", "</think>", "<tool_call>", "</tool_call>", "<tool_response>", "<|im_start|>", "<|im_end|>"):
        tok_check[s] = {
            "special": tok.encode(s, parse_special=True),
            "plain": tok.encode(s, parse_special=False),
        }
    report["checks"]["special_tokens"] = tok_check

    # 4. Effort matrix check
    tool_exec = [{
        "type": "function",
        "function": {
            "name": "exec_command",
            "parameters": {
                "type": "object",
                "properties": {"cmd": {"type": "string"}},
                "required": ["cmd"],
                "additionalProperties": False,
            },
        },
    }]
    for e in [None, "", "none", "off", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"]:
        try:
            kw = frontend.effort_kwargs(e)
            out = tpl.render([{"role": "user", "content": "hi"}], tools=tool_exec, add_generation_prompt=True, **kw)
            report["effort_matrix"][str(e)] = {"ok": True, "kw": kw, "tail": out[-26:]}
        except Exception as exc:
            report["effort_matrix"][str(e)] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    # 5. P1 injection check (leading system message merge vs raw frame)
    p1_text = P1_PATH.read_text(encoding="utf-8")
    msgs = [
        {"role": "developer", "content": "DEV_INSTRUCTIONS"},
        {"role": "user", "content": "Hello"},
        {
            "role": "assistant",
            "reasoning_content": "Plan step 1",
            "content": "",
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "exec_command", "arguments": {"cmd": "echo 1"}}}],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "1\n"},
    ]
    r_p1 = tpl.render(
        [{"role": "system", "content": p1_text}] + msgs,
        tools=tool_exec,
        add_generation_prompt=True,
        **frontend.effort_kwargs("high"),
    )
    assert r_p1.count("<|im_start|>system\n") == 1
    assert "【自主执行原则】" in r_p1 and "DEV_INSTRUCTIONS" in r_p1
    assert "<|im_start|>user\n<tool_response>" in r_p1
    assert r_p1.endswith("<|im_start|>assistant\n<think>\n")
    report["checks"]["p1_system_merge_ok"] = True

    # 6. End-to-end Tape Service replay (family=None, N0 & N1)
    _, codex_tools, _ = frontend.openai_to_messages({
        "messages": [],
        "tools": json.loads(CODEX_TOOLS_JSON.read_text(encoding="utf-8-sig"))["tools"],
    })
    search_tool = {
        "name": "mcp__codex_apps__search_service___web_run",
        "parameters": {
            "type": "object",
            "properties": {
                "system2_search_query": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"q": {"type": "string"}},
                        "required": ["q"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["system2_search_query"],
            "additionalProperties": False,
        },
    }
    tools = codex_tools + [search_tool]

    def run_tape(payload: str, recover: bool, finish_stop: bool = True):
        tape = Q38Tape(tok)
        tape.payload = payload
        svc = server.Service(tape, tok, tpl, model_name="qwen3.8-flash-next-iq3_s")
        svc.set_family(None)
        svc.answer_room = False
        svc.repeat_stop_tokens = 0
        svc.reasoning_loop_recovery = False
        svc.tool_markup_retry = False
        svc.tool_call_recovery = recover
        svc.ensure_loaded = lambda: None
        prompt_str = tpl.render(
            [{"role": "user", "content": "go"}],
            tools=tool_exec,
            add_generation_prompt=True,
            **frontend.effort_kwargs("high"),
        )
        ids = tok.encode(prompt_str, parse_special=True)
        calls, content, reason = [], [], []
        max_new = 4096 if finish_stop else 8
        for k, v in svc._run(ids, True, tools, max_new, {}, threading.Event()):
            if k == "event":
                if v.kind == "tool_call":
                    calls.append((v.call.name, v.call.arguments))
                elif v.kind == "content":
                    content.append(v.text)
                elif v.kind == "reasoning":
                    reason.append(v.text)
        return calls, "".join(content), "".join(reason)

    cases = [
        (
            "valid_exec",
            "Plan\n</think>\n\n<tool_call>\n<function=exec_command>\n<parameter=cmd>\nnpm test\n</parameter>\n</function>\n</tool_call>",
            True,
            [("exec_command", {"cmd": "npm test"})],
        ),
        (
            "mcp_bad_schema_fwd",
            'Search\n</think>\n\n<tool_call>\n<function=mcp__codex_apps__search_service___web_run>\n<parameter=system2_search_query>\n["a","b"]\n</parameter>\n</function>\n</tool_call>',
            True,
            [("mcp__codex_apps__search_service___web_run", {"system2_search_query": ["a", "b"]})],
        ),
        (
            "exec_extra_timeout_fwd",
            "Run\n</think>\n\n<tool_call>\n<function=exec_command>\n<parameter=cmd>\nnpm test\n</parameter>\n<parameter=timeout>\n30\n</parameter>\n</function>\n</tool_call>",
            True,
            [("exec_command", {"cmd": "npm test", "timeout": 30})],
        ),
        (
            "parallel_bad_mcp_plus_good_exec",
            'Both\n</think>\n\n<tool_call>\n<function=mcp__codex_apps__search_service___web_run>\n<parameter=system2_search_query>\n["a"]\n</parameter>\n</function>\n</tool_call>\n<tool_call>\n<function=exec_command>\n<parameter=cmd>\ngit status\n</parameter>\n</function>\n</tool_call>',
            True,
            [
                ("mcp__codex_apps__search_service___web_run", {"system2_search_query": ["a"]}),
                ("exec_command", {"cmd": "git status"}),
            ],
        ),
        (
            "empty_cmd_block",
            "Run\n</think>\n\n<tool_call>\n<function=exec_command>\n<parameter=cmd>\n   \n</parameter>\n</function>\n</tool_call>",
            True,
            [],
        ),
        (
            "example_deny_block",
            "Explain\n</think>\n\n仅作示例，不要执行：\n<tool_call>\n<function=exec_command>\n<parameter=cmd>\nrm -rf /\n</parameter>\n</function>\n</tool_call>",
            True,
            [],
        ),
        (
            "fenced_code_block",
            "Doc\n</think>\n\n```xml\n<tool_call>\n<function=exec_command>\n<parameter=cmd>\nwhoami\n</parameter>\n</function>\n</tool_call>\n```",
            True,
            [],
        ),
        (
            "tool_response_echo_block",
            "Quote\n</think>\n\n<tool_response>\n<tool_call>\n<function=exec_command>\n<parameter=cmd>\nwhoami\n</parameter>\n</function>\n</tool_call>\n</tool_response>",
            True,
            [],
        ),
        (
            "truncated_length_block",
            "Plan\n</think>\n\n<tool_call>\n<function=exec_command>\n<parameter=cmd>\nnpm test\n</parameter>\n</function>\n</tool_call>",
            False,
            [],
        ),
        (
            "think_quoted_end_tag",
            "I must not close with `</think>` early.\n</think>\n\n<tool_call>\n<function=exec_command>\n<parameter=cmd>\nnpm test\n</parameter>\n</function>\n</tool_call>",
            True,
            [("exec_command", {"cmd": "npm test"})],
        ),
        (
            "dup_xml_param_block",
            "Run\n</think>\n\n<tool_call>\n<function=exec_command>\n<parameter=cmd>\nnpm test\n</parameter>\n<parameter=cmd>\necho hi\n</parameter>\n</function>\n</tool_call>",
            True,
            [],
        ),
        (
            "undeclared_tool_block",
            "Run\n</think>\n\n<tool_call>\n<function=evil_secret_tool>\n<parameter=x>\n1\n</parameter>\n</function>\n</tool_call>",
            True,
            [],
        ),
    ]

    fails = 0
    for recover in (False, True):
        for name, payload, stop_ok, exp in cases:
            got, txt, rsn = run_tape(payload, recover, stop_ok)
            ok = (got == exp)
            if not ok:
                fails += 1
            report["tape_cases"].append({
                "recover": recover, "name": name, "ok": ok, "got": got, "expected": exp,
            })
            print(f"  [{'PASS' if ok else 'FAIL'}] recover={str(recover):5} {name:32} got={got}")

    report["total_cases"] = len(report["tape_cases"])
    report["fails"] = fails
    out_path = Path(__file__).resolve().parent / "qwen38_cpu_gate_result.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"SUMMARY: {report['total_cases'] - fails}/{report['total_cases']} PASSED (fails={fails}) -> {out_path}")
    print("EFFORT MATRIX:")
    for k, v in report["effort_matrix"].items():
        print(f"  {k:12}: {v}")
    assert fails == 0


if __name__ == "__main__":
    main()

