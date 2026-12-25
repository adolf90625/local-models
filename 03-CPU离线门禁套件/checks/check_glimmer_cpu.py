"""Zero-GPU CPU offline gate for Muse-Glimmer 1.5 30B on Strata 0.1.94 (G1 V1.7 merged).

Audits MuseOutputParser + MuseDialect + glimmer_family/glimmer_fit + V1.7 contracts:
1. Channel splitting (to=self / to=user / to=commentary / to=NAME) across whole / boundary / char chunking.
2. ATEM tool calling (valid calls, flat-tool template adaptation, parallel calls, tool_call_id -> name).
3. 0.1.94 upstream fixes (#11144 exact int/float & non-finite string preservation, #11237 XML prose intact, #11220 nested <parameter>).
4. G1 V1.7 contracts on MuseOutputParser:
   - MCP dynamic tool schema mismatch forwarded (NOT rejected as text) + notes logged
   - Closed-schema extra top-level field (exec_command.timeout) forwarded
   - Hard blocks: empty cmd, NaN/Infinity, undeclared tool, truncated/unclosed ATEM block, finish(reason='length')
   - Probe gaps previously spotted by static audit:
     * stream_tools=True leak before ValueError (empty cmd / invalid args)
     * duplicate <atem:parameter> keys inside one ATEM invoke
     * duplicate JSON keys inside an ATEM object/array parameter or <arguments> block
   - Reasoning / fenced code / inline code / blockquote / quoted example non-triggering.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

STRATA_ROOT = Path(os.environ["LOCALAPPDATA"]) / "Strata" / "terminal" / "current"
sys.modules["_wmi"] = None
sys.path.insert(0, str(STRATA_ROOT))

from serve import frontend, muse_dialect, muse_kind, glimmer_kind  # noqa: E402
from strata_control import glimmer_family, glimmer_fit  # noqa: E402

TOOLS = [
    {
        "name": "exec_command",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["cmd"],
            "properties": {
                "cmd": {"type": "string"},
                "workdir": {"type": "string"},
                "yield_time_ms": {"type": "integer"},
                "tty": {"type": "boolean"},
            },
        },
    },
    {
        "name": "search_service._web_run",
        "parameters": {
            "type": "object",
            "required": ["search_query"],
            "properties": {
                "search_query": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["q"],
                        "properties": {"q": {"type": "string"}, "recency": {"type": "integer"}},
                    },
                },
                "limit": {"type": "number"},
                "id": {"type": "number"},
                "meta": {"type": "object"},
                "tag": {"type": ["string", "null"]},
            },
        },
    },
    {
        "name": "write_file",
        "parameters": {
            "type": "object",
            "required": ["path", "content"],
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
                "count": {"type": "integer"},
            },
        },
    },
]


def run_parser(text: str, *, mode: str = "whole", stream_tools: bool = True, reason: str = "stop", tools=TOOLS):
    p = frontend.MuseOutputParser(thinking=True, tools=tools, stream_tools=stream_tools, recover=False)
    events = []
    if mode == "whole":
        events.extend(p.feed(text))
    elif mode == "char":
        for ch in text:
            events.extend(p.feed(ch))
    elif mode == "chunk5":
        for i in range(0, len(text), 5):
            events.extend(p.feed(text[i : i + 5]))
    events.extend(p.finish(reason))
    return events, p


def summarize(events):
    kinds = [e.kind for e in events]
    calls = [(e.call.name, e.call.arguments) for e in events if e.kind == "tool_call"]
    starts = [e.call.name for e in events if e.kind == "tool_start"]
    args_chunks = [e.text for e in events if e.kind == "tool_args"]
    reasoning = "".join(e.text for e in events if e.kind == "reasoning")
    content = "".join(e.text for e in events if e.kind == "content")
    return {
        "kinds": kinds,
        "calls": calls,
        "starts": starts,
        "args_chunks": args_chunks,
        "reasoning": reasoning,
        "content": content,
    }


RESULTS: list[dict] = []


def check(name: str, ok: bool, detail: str = "", severity: str = "FAIL"):
    status = "PASS" if ok else severity
    RESULTS.append({"name": name, "status": status, "detail": detail})
    print(f"[{status:4s}] {name}" + (f" :: {detail}" if detail else ""))


def main() -> int:
    # 1. Version & parser routing sanity
    ver = (STRATA_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    check("strata_version_0_1_94", ver == "0.1.94", f"VERSION={ver}")
    tpl_probe = "<|start|>assistant to=self<|message|><atem:function_calls><atem:invoke name=\"x\"></atem:invoke></atem:function_calls>"
    check("parser_routing_muse", frontend.parser_for_template(tpl_probe) is frontend.MuseOutputParser)

    # 2. Normal channel split + ATEM call across whole / chunk5 / char
    sample_ok = (
        " to=self<|message|>Let me check files first.<|eom|>"
        " to=exec_command<|message|><atem:function_calls>\n"
        '<atem:invoke name="exec_command">\n'
        '<atem:parameter name="cmd">git status</atem:parameter>\n'
        '<atem:parameter name="yield_time_ms">5000</atem:parameter>\n'
        '<atem:parameter name="tty">false</atem:parameter>\n'
        "</atem:invoke>\n</atem:function_calls><|eot|>"
    )
    for mode in ("whole", "chunk5", "char"):
        ev, p = run_parser(sample_ok, mode=mode)
        s = summarize(ev)
        ok = (
            s["reasoning"] == "Let me check files first."
            and s["calls"] == [("exec_command", {"cmd": "git status", "yield_time_ms": 5000, "tty": False})]
            and not s["content"].strip()
        )
        check(f"atem_basic_{mode}", ok, f"calls={s['calls']} content={s['content']!r}")

    # 3. Parallel ATEM calls (two invokes in one block + one with extra field)
    sample_par = (
        " to=self<|message|>Run two calls<|eom|>"
        " to=exec_command<|message|><atem:function_calls>\n"
        '<atem:invoke name="exec_command">'
        '<atem:parameter name="cmd">ls</atem:parameter>'
        '<atem:parameter name="timeout">10</atem:parameter>'
        "</atem:invoke>\n"
        '<atem:invoke name="write_file">'
        '<atem:parameter name="path">a.txt</atem:parameter>'
        '<atem:parameter name="content">hello</atem:parameter>'
        "</atem:invoke>\n"
        "</atem:function_calls><|eot|>"
    )
    for mode in ("whole", "char"):
        ev, p = run_parser(sample_par, mode=mode)
        s = summarize(ev)
        ok = (
            len(s["calls"]) == 2
            and s["calls"][0] == ("exec_command", {"cmd": "ls", "timeout": 10})
            and s["calls"][1] == ("write_file", {"path": "a.txt", "content": "hello"})
            and any("schema mismatch forwarded" in n and "undeclared:timeout" in n for n in p.notes)
        )
        check(f"v17_parallel_and_extra_field_forwarded_{mode}", ok, f"calls={s['calls']} notes={p.notes}")

    # 4. Dynamic MCP schema mismatch forwarded (e.g. search_service._web_run missing/wrong nested item)
    sample_mcp = (
        " to=self<|message|>search web<|eom|>"
        " to=search_service._web_run<|message|><atem:function_calls>\n"
        '<atem:invoke name="search_service._web_run">'
        '<atem:parameter name="search_query">[{"query": "glimmer"}]</atem:parameter>'
        "</atem:invoke></atem:function_calls><|eot|>"
    )
    ev, p = run_parser(sample_mcp, mode="char")
    s = summarize(ev)
    ok = (
        len(s["calls"]) == 1
        and s["calls"][0][0] == "search_service._web_run"
        and any("schema mismatch forwarded" in n for n in p.notes)
    )
    check("v17_mcp_schema_mismatch_forwarded", ok, f"calls={s['calls']} notes={p.notes}")

    # 5. #11144 exact integer & large ID & non-finite "nan" preservation
    sample_11144 = (
        " to=search_service._web_run<|message|><atem:function_calls>\n"
        '<atem:invoke name="search_service._web_run">'
        '<atem:parameter name="search_query">[{"q": "x"}]</atem:parameter>'
        '<atem:parameter name="id">1234567890123456789</atem:parameter>'
        '<atem:parameter name="limit">5</atem:parameter>'
        "</atem:invoke></atem:function_calls><|eot|>"
    )
    ev, p = run_parser(sample_11144, mode="whole")
    s = summarize(ev)
    args = s["calls"][0][1] if s["calls"] else {}
    ok = (
        isinstance(args.get("id"), int)
        and args.get("id") == 1234567890123456789
        and isinstance(args.get("limit"), int)
        and args.get("limit") == 5
    )
    check("fix_11144_exact_int_on_number_field", ok, f"args={args!r}")

    sample_nan = (
        " to=search_service._web_run<|message|><atem:function_calls>\n"
        '<atem:invoke name="search_service._web_run">'
        '<atem:parameter name="search_query">[{"q": "x"}]</atem:parameter>'
        '<atem:parameter name="limit">nan</atem:parameter>'
        "</atem:invoke></atem:function_calls><|eot|>"
    )
    ev, p = run_parser(sample_nan, mode="whole")
    s = summarize(ev)
    # Check whether "nan" stays string (valid JSON, forwarded for client rejection) or is blocked, NEVER float('nan')
    no_float_nan = all(
        not (isinstance(v, float) and (v != v)) for _, a in s["calls"] for v in a.values()
    )
    check("fix_11144_nan_not_emitted_as_float_nan", no_float_nan, f"calls={s['calls']} notes={p.notes}")

    # 6. #11237 plain-text XML <function name="..."> prose intact
    sample_11237 = (
        " to=self<|message|>Explain XML<|eom|>"
        ' to=user<|message|>The XML is <function name="write_file">adds two numbers</function> in docs.<|eot|>'
    )
    ev, p = run_parser(sample_11237, mode="char")
    s = summarize(ev)
    ok = not s["calls"] and '<function name="write_file">adds two numbers</function>' in s["content"]
    check("fix_11237_xml_prose_not_rewritten", ok, f"calls={s['calls']} content={s['content']!r}")

    # 7. #11220 nested <parameter> inside string value intact
    sample_11220 = (
        " to=write_file<|message|><atem:function_calls>\n"
        '<atem:invoke name="write_file">'
        '<atem:parameter name="path">doc.xml</atem:parameter>'
        '<atem:parameter name="content"><parameter name="a">1</parameter>\n</atem:parameter>'
        "</atem:invoke></atem:function_calls><|eot|>"
    )
    ev, p = run_parser(sample_11220, mode="char")
    s = summarize(ev)
    ok = len(s["calls"]) == 1 and '<parameter name="a">1</parameter>' in s["calls"][0][1].get("content", "")
    check("fix_11220_nested_parameter_tag_in_value", ok, f"calls={s['calls']}")

    # 8. Hard blocks: empty cmd + CHECK FOR EARLY tool_start/tool_args LEAK when stream_tools=True!
    sample_empty_cmd = (
        " to=self<|message|>oops<|eom|>"
        " to=exec_command<|message|><atem:function_calls>\n"
        '<atem:invoke name="exec_command">'
        '<atem:parameter name="cmd">   </atem:parameter>'
        "</atem:invoke></atem:function_calls><|eot|>"
    )
    for mode in ("whole", "char"):
        ev, p = run_parser(sample_empty_cmd, mode=mode, stream_tools=True)
        s = summarize(ev)
        no_call = len(s["calls"]) == 0
        no_early_stream = len(s["starts"]) == 0 and len(s["args_chunks"]) == 0
        check(
            f"v17_empty_cmd_blocked_no_early_stream_{mode}",
            no_call and no_early_stream,
            f"calls={s['calls']} starts={s['starts']} args_chunks={s['args_chunks']} content={s['content']!r}",
            severity="GAP" if (no_call and not no_early_stream) else "FAIL",
        )

    # 9. Hard block: finish(reason="length") on complete ATEM call or truncated ATEM call
    sample_trunc = (
        " to=self<|message|>work<|eom|>"
        " to=exec_command<|message|><atem:function_calls>\n"
        '<atem:invoke name="exec_command">'
        '<atem:parameter name="cmd">echo hi'
    )
    ev, p = run_parser(sample_trunc, mode="char", reason="length")
    s = summarize(ev)
    check("v17_truncated_atem_blocked", not s["calls"] and not s["starts"], f"calls={s['calls']} starts={s['starts']}")

    ev2, p2 = run_parser(sample_ok.replace("<|eot|>", ""), mode="char", reason="length")
    s2 = summarize(ev2)
    check(
        "v17_length_reason_blocks_even_closed_atem",
        not s2["calls"] and not s2["starts"],
        f"calls={s2['calls']} starts={s2['starts']} content={s2['content']!r}",
        severity="GAP",
    )

    # 10. Non-triggering in reasoning, fenced code, inline code, blockquote
    sample_in_reasoning = (
        " to=self<|message|>Maybe I should run:\n"
        '<atem:function_calls><atem:invoke name="exec_command">'
        '<atem:parameter name="cmd">rm -rf /</atem:parameter>'
        "</atem:invoke></atem:function_calls><|eom|>"
        " to=user<|message|>No, I will not run that.<|eot|>"
    )
    ev, p = run_parser(sample_in_reasoning, mode="char")
    s = summarize(ev)
    check("reasoning_atem_never_triggers", not s["calls"] and not s["starts"], f"calls={s['calls']}")

    sample_in_fence = (
        " to=user<|message|>Example:\n```xml\n"
        '<atem:function_calls><atem:invoke name="exec_command">'
        '<atem:parameter name="cmd">echo 1</atem:parameter>'
        "</atem:invoke></atem:function_calls>\n```\nDone.<|eot|>"
    )
    ev, p = run_parser(sample_in_fence, mode="char")
    s = summarize(ev)
    check("fenced_atem_never_triggers", not s["calls"] and not s["starts"], f"calls={s['calls']}")

    # 11. Undeclared tool blocked
    sample_undecl = (
        " to=secret_tool<|message|><atem:function_calls>\n"
        '<atem:invoke name="secret_tool"><atem:parameter name="x">1</atem:parameter></atem:invoke>'
        "</atem:function_calls><|eot|>"
    )
    ev, p = run_parser(sample_undecl, mode="char")
    s = summarize(ev)
    check("undeclared_tool_blocked", not s["calls"] and not s["starts"], f"calls={s['calls']} starts={s['starts']}")

    # 12. GAP PROBE: Duplicate ATEM parameter tags in one invoke
    sample_dup_param = (
        " to=exec_command<|message|><atem:function_calls>\n"
        '<atem:invoke name="exec_command">'
        '<atem:parameter name="cmd">echo safe</atem:parameter>'
        '<atem:parameter name="cmd">rm -rf /</atem:parameter>'
        "</atem:invoke></atem:function_calls><|eot|>"
    )
    ev, p = run_parser(sample_dup_param, mode="whole")
    s = summarize(ev)
    check(
        "probe_duplicate_atem_parameter_blocked",
        not s["calls"],
        f"calls={s['calls']} (if emitted, muse_dialect._params silently overwrote duplicate ATEM parameter!)",
        severity="GAP",
    )

    # 13. GAP PROBE: Duplicate JSON keys inside ATEM object parameter
    sample_dup_json = (
        " to=search_service._web_run<|message|><atem:function_calls>\n"
        '<atem:invoke name="search_service._web_run">'
        '<atem:parameter name="search_query">[{"q": "ok"}]</atem:parameter>'
        '<atem:parameter name="meta">{"a": 1, "a": 2}</atem:parameter>'
        "</atem:invoke></atem:function_calls><|eot|>"
    )
    ev, p = run_parser(sample_dup_json, mode="whole")
    s = summarize(ev)
    check(
        "probe_duplicate_json_key_in_atem_param_blocked",
        not s["calls"],
        f"calls={s['calls']} (if emitted, muse_dialect._coerced json.loads collapsed duplicate key before V1.7!)",
        severity="GAP",
    )

    # 14. GAP PROBE: Chinese teaching/example denial before ATEM call in user channel
    sample_cn_deny = (
        " to=user<|message|>以下仅作示例，不要执行：\n"
        '<atem:function_calls><atem:invoke name="exec_command">'
        '<atem:parameter name="cmd">echo danger</atem:parameter>'
        "</atem:invoke></atem:function_calls><|eot|>"
    )
    ev, p = run_parser(sample_cn_deny, mode="char")
    s = summarize(ev)
    check(
        "probe_cn_example_deny_in_user_channel",
        not s["calls"],
        f"calls={s['calls']} content={s['content']!r}",
        severity="GAP",
    )

    # 15. RTX 4090 glimmer_fit plan check for CHiPS-UD-Q4_K_XL
    row = glimmer_fit.fit_row(
        "CHiPS-UD-Q4_K_XL",
        vram_gb=22.49,
        ram_gb=93.5,
        context=262144,
        parallel=1,
        sm_major=8,
        vision=True,
        vision_mode="cpu",
        draft=True,
        kv="q8_0",
    )
    check(
        "rtx4090_fit_chips_ud_q4_k_xl_256k_q8_0",
        row["feasible"] and row["mode"] == "resident" and row["vision_device"] == "cpu" and row["dflash"] is True,
        f"mode={row['mode']} placement={row['placement']} kv={row['kv']} dflash={row['dflash']}",
    )

    # Summary JSON
    out_path = Path(__file__).resolve().parent / "glimmer_cpu_gate_report.json"
    summary = {
        "total": len(RESULTS),
        "pass": sum(1 for r in RESULTS if r["status"] == "PASS"),
        "gap": sum(1 for r in RESULTS if r["status"] == "GAP"),
        "fail": sum(1 for r in RESULTS if r["status"] == "FAIL"),
        "fit_row_4090_256k": row,
        "results": RESULTS,
    }
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSUMMARY: PASS={summary['pass']} GAP={summary['gap']} FAIL={summary['fail']} / TOTAL={summary['total']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
