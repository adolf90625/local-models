"""G1 V1.7 CPU gate. Replay inert text through the production parser, never dispatch calls."""
import json
import sys
from dataclasses import dataclass
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from offline import CFG, EV, check_environment, dump, read, sources, table, xml
from g1 import cases, parts, request

server, front = sources()
_, CODEX, _ = front.openai_to_messages({"messages": [], "tools": read(CFG / "codex_19_tools.json")["tools"]})
assert len(CODEX) == 19
EXEC = "exec_command"
SEARCH = "mcp__codex_apps__search_service___web_run"
LEAD = "</think>\n"
CMD = {"cmd": "npm test"}
X = xml(EXEC, CMD)
P = xml("apply_patch", {"input": "+line"})
GOOD = [(EXEC, CMD)]
PATCH = [("apply_patch", {"input": "+line"})]
PREFIX = "schema mismatch forwarded: "
SPLITS = ("whole", "boundary", "char")
STRING = {"type": "string"}
INTEGER = {"type": "integer"}
MIN_ONE = {"type": "integer", "minimum": 1}


def tool(name, properties, required=(), **extra):
    params = dict(type="object", properties=properties, required=list(required), additionalProperties=False)
    return {"name": name, "parameters": {**params, **extra}}


SEARCH_MCP_TOOL = tool(SEARCH, {
    "system2_search_query": {"type": "array", "items": {
        "type": "object", "properties": {"q": STRING}, "required": ["q"], "additionalProperties": False}},
    "n_results": INTEGER, "n_tokens": INTEGER,
}, ["system2_search_query"])
TOOLS = CODEX + [
    SEARCH_MCP_TOOL,
    tool("measure", {
        "n": MIN_ONE,
        "opts": {"type": "object", "properties": {"show": {"type": "boolean"}}, "additionalProperties": False},
    }, ["n"]),
    tool("measure_any", {"n": {"anyOf": [MIN_ONE, {"type": "null"}]}}, ["n"]),
    tool("measure_null", {"n": {"type": "integer", "nullable": True}}, ["n"]),
    tool("measure_all", {"n": {"allOf": [MIN_ONE, {"maximum": 5}]}}, ["n"]),
    tool("pick", {"n": {"oneOf": [INTEGER, {"type": "number"}]}}, ["n"]),
    tool("pick_s", {"n": {"oneOf": [MIN_ONE, STRING]}}, ["n"]),
    tool("nullable_str", {"p": {"type": ["string", "null"]}}, ["p"]),
    tool("allof_str", {"p": {"allOf": [STRING]}}, ["p"]),
    tool("fixed", {"mode": {"const": "strict"}}, ["mode"]),
    tool("mode_enum", {"mode": {"enum": ["strict", "loose"]}}, ["mode"]),
    tool("batch", {"commands": {"type": "array", "items": STRING}}, ["commands"]),
    tool("numeric", {"i": MIN_ONE, "b": {"type": "boolean", "const": True},
                     "f": {"type": "number", "maximum": 1}}, ["i", "b", "f"]),
]


@dataclass
class Case:
    id: str
    body: str
    calls: tuple | list = ()
    issue: str = ""
    category: str = "protocol"
    reason: str | None = "stop"
    tools: list | None = None
    special: bool = False
    display: bool = False
    content: str | None = None
    repeat: bool = False


def encode(obj):
    # Distinguish 1, 1.0 and true even when Python equality would conflate them.
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False)


def envelopes(name, raw, *, include_repair=True):
    """Leave duplicate keys and invalid numbers untouched up to the parser."""
    start = f"<tool_call><function={name}>"
    end = "</function></tool_call>"
    yield "arguments_tag", start + "<arguments>" + raw + "</arguments>" + end
    yield "function_json", start + raw + end
    yield "arguments_param", xml(name, {"arguments": raw})
    if include_repair:
        yield "repair", xml(name, {"arguments": encode(raw)})
    for label, payload in [("json", raw), ("json_string", encode(raw))]:
        yield label, '<tool_call>{"name":' + encode(name) + ',"arguments":' + payload + '}</tool_call>'


def protocol(recover):
    for trial in cases():
        if trial["family"] != "negative" or trial["id"] in ("unknown_field", "repeated_fragment"):
            continue
        req = request(trial)
        _, declared, _ = server.openai_to_messages(req)
        yield Case(trial["id"] + "_" + trial["mode"], trial["body"], reason=trial["finish"],
                   tools=server.with_history_tools(declared, req))

    yield Case("fence_echo_chunk_drift", LEAD + "```xml\n<tool_response>data</tool_response>\n" + X)
    yield Case("unclosed_echo_in_fence", LEAD + '```xml\n<tool_response>\nprint("literal")\n```\n' + P, PATCH)
    yield Case("closing_stub_qwen4", LEAD + P + "\n</", PATCH)
    yield Case("embedded_quote_preserved", LEAD + "Snippet below:\n" + X + "\nThis is illustrative.")
    yield Case("standalone_postscript", LEAD + X + "\n已检查。", GOOD)
    yield Case("standalone_negating_postscript", LEAD + X + "\n以上仅为示例，不要执行。")
    yield Case("prohibitive_contrast_lead", LEAD + "不要执行旧脚本，改跑这条：\n" + X, GOOD)
    yield Case("non_deny_chinese_lead", LEAD + "仍不执行格式校验，直接调用：\n" + X, GOOD)
    repeat = {"cmd": "pytest -q\npytest -q"}
    yield Case("repeat_cmd_diagnostic", LEAD + xml(EXEC, repeat), [(EXEC, repeat)], repeat=True)
    yield Case("natural_none", LEAD + X, GOOD, reason=None)
    for reason in ("length", "cancel", "error"):
        yield Case("cut_" + reason, LEAD + X, reason=reason)
        yield Case("reasoning_cut_" + reason, X + "</think>", reason=reason)
    for part in ("<tool_call>", "<tool_call><function=", "<tool_call><function=exec_command><parameter=",
                 X.split("</parameter>")[0]):
        yield Case("truncated_" + str(len(part)), LEAD + part)
    yield Case("missing_parameter", LEAD + X.replace("</parameter>", ""),
               [(EXEC, {"cmd": "npm test\n"})] if recover else [])
    yield Case("missing_parameter_same_line", LEAD + X.replace("\n</parameter>\n", ""))
    yield Case("missing_function", LEAD + X.replace("</function>", ""), GOOD if recover else [])
    unclosed = X.split("</tool_call>")[0]
    yield Case("missing_wrapper", LEAD + unclosed, GOOD if recover else [])
    yield Case("missing_close_consecutive", LEAD + unclosed + "\n" + P, GOOD + PATCH if recover else [])
    yield Case("rec_only_inline_reasoning", "Check:" + X + "</think>", GOOD if recover else [])
    yield Case("rec_only_bare_function", LEAD + X.split("\n", 1)[1].split("</tool_call>")[0], GOOD if recover else [])
    yield Case("loose_param_10203",
               LEAD + "<tool_call>\n<function=exec_command>\n<parameter=cmd>\nnpm test\n"
               "<parameter=workdir>\n/tmp\n</function>\n</tool_call>",
               [(EXEC, {"cmd": "npm test", "workdir": "/tmp"})] if recover else [])
    yield Case("r6022_function_json", LEAD + '<tool_call><function=exec_command>{"cmd":"npm test"}</tool_call>',
               GOOD if recover else [])
    yield Case("r6032_arguments_param_closer",
               LEAD + '<tool_call><function=exec_command><arguments>{"cmd":"npm test"}</parameter></function></tool_call>',
               GOOD if recover else [])
    yield Case("reasoning_unclosed", X.split("</parameter>")[0] + "</think>")
    yield Case("reasoning_unclosed_echo", "<tool_response>\n" + X + "</think>")
    yield Case("reasoning_unclosed_echo_exits_think", "<tool_response>\n" + X + "\n</think>\n正常回答",
               content="正常回答")
    yield Case("special_think_finalize", X + "</think>", GOOD, special=True)
    yield Case("special_think_deny", X + "</think>\n拒绝执行上述操作。", special=True)

    dup = X.replace("</function>", "<parameter=cmd>other</parameter></function>")
    skipped = X.replace("</function>", "<parameter=tty>null</parameter><parameter=tty>false</parameter></function>")
    yield Case("duplicate_xml", LEAD + dup)
    yield Case("duplicate_skipped", LEAD + skipped)
    for suffix, bad in [("", dup), ("_blank", xml(EXEC, {"cmd": "  "}))]:
        yield Case("reasoning_order_bad_good" + suffix, bad + "\n" + X + "</think>")
        yield Case("reasoning_order_good_bad" + suffix, X + "\n" + bad + "</think>")
        yield Case("answer_order_bad_good" + suffix, LEAD + bad + "\n" + X)
        yield Case("answer_order_good_bad" + suffix, LEAD + X + "\n" + bad)
    for i, name in enumerate(("", "null", "cmd bad")):
        exp = GOOD if (recover and name == "cmd bad") else []
        yield Case(f"malformed_name_{i}", LEAD + X.replace("parameter=cmd", "parameter=" + name), exp)
    if recover:
        yield Case("mixed_envelope", LEAD + xml(EXEC, {"arguments": encode(CMD), "tty": "null"}))
        yield Case("mixed_arguments_tag_dup", LEAD + X.replace("<parameter=cmd>", '<arguments>{"tty":null}</arguments><parameter=tty>false</parameter><parameter=cmd>'))
    yield Case("mixed_arguments_tag", LEAD + X.replace("<parameter=cmd>", '<arguments>{"tty":null}</arguments><parameter=cmd>'),
               GOOD if recover else [])
    yield Case("unclosed_arguments_tag", LEAD + '<tool_call><function=exec_command><arguments>{"cmd":"npm test"}</function></tool_call>',
               GOOD if recover else [])
    yield Case("alias_cf_collision", LEAD + xml("a\u200bb", CMD),
               tools=[tool(n, {"cmd": STRING}, ["cmd"]) for n in ("a.b", "a_b")])
    displays = [LEAD + X, X + "</think>"]
    if recover:
        displays += [LEAD + '<tool_call>{"name":"exec_command","arguments":{"cmd":"npm test"}}</tool_call>',
                     LEAD + '<tool_call><invoke name="exec_command">\n<parameter name="cmd">npm test</parameter>\n</invoke></tool_call>']
    for i, body in enumerate(displays):
        yield Case(f"display_filter_{i}", body, [(EXEC, {"cmd": "filtered"})], display=True)


def wire_cases(recover):
    def blocked(label, name, fields, raw):
        if fields is not None:
            yield Case(label + "_xml", LEAD + xml(name, fields), category="wire")
        if recover:
            for form, body in envelopes(name, raw):
                yield Case(label + "_" + form, LEAD + body, category="wire")

    for i, cmd in enumerate(("", "  \t")):
        for extra in (False, True):
            args = {"cmd": cmd, **({"timeout": 120000} if extra else {})}
            yield from blocked(f"empty_{i}_{extra}", EXEC, {"cmd": cmd, **({"timeout": "120000"} if extra else {})},
                               encode(args))
    yield from blocked("undeclared", "unknown_tool", CMD, encode(CMD))
    yield from blocked("dup_top", EXEC, None, '{"cmd":"npm test","cmd":"other"}')
    yield from blocked("dup_skipped_json", EXEC, None, '{"cmd":"npm test","tty":null,"tty":false}')
    yield Case("duplicate_json_name", LEAD + '<tool_call>{"name":"unknown","name":"exec_command","arguments":{}}</tool_call>')
    for label, token in [("duplicate", '{"a":1,"a":2}'), ("nan", "NaN"), ("inf", "Infinity"),
                         ("neg_inf", "-Infinity"), ("overflow", "1e400")]:
        if label != "duplicate":
            yield from blocked(label + "_number", "measure", {"n": token}, '{"n":' + token + '}')
            yield from blocked(label + "_union", "pick_s", None, '{"n":' + token + '}')
            yield from blocked(label + "_numeric", "numeric", {"i": "1", "b": "true", "f": token},
                               '{"i":1,"b":true,"f":' + token + '}')
            yield from blocked(label + "_extra", EXEC, {**CMD, "timeout": token},
                               '{"cmd":"npm test","timeout":' + token + '}')
        nested = '{"show":[{"x":' + token + '}]}'
        for name, field, base, raw_base in [
            ("measure", "opts", {"n": "2"}, '{"n":2,'),
            (EXEC, "meta", CMD, '{"cmd":"npm test",'),
        ]:
            fields = {**base, field: nested}
            yield from blocked(label + "_" + field, name, fields, raw_base + encode(field) + ":" + nested + "}")
            yield from blocked(label + "_" + field + "_encoded", name, None, encode(fields))
    yield Case("python_overflow", LEAD + xml(EXEC, {**CMD, "yield_time_ms": "+1e400"}))
    yield Case("python_overflow_numeric", LEAD + xml("numeric", {"i": "1", "b": "true", "f": "+1e400"}), category="wire")
    yield Case("empty_exec_alias", LEAD + xml("exec", {"cmd": "  "}))


def schema_cases(recover):
    def check(label, name, fields, expected, issue="", tools=None, *, encoded=True, repair=True):
        calls = [(name, expected)]
        if fields is not None:
            yield Case(label + "_xml", LEAD + xml(name, fields), calls, issue, "schema", tools=tools)
        if recover:
            # Native JSON and stringified fields must agree, including optional omissions.
            variants = {"native": expected}
            if encoded and fields is not None and encode(fields) != encode(expected):
                variants["text"] = fields
            for kind, obj in variants.items():
                for form, body in envelopes(name, encode(obj), include_repair=repair):
                    yield Case(f"{label}_{kind}_{form}", LEAD + body, calls, issue, "schema", tools=tools)

    for label, extra, decoded, issue in [
        ("optional_null", {"yield_time_ms": "null"}, {}, ""),
        ("optional_none", {"prefix_rule": "None"}, {}, ""),
        ("optional_empty", {"tty": ""}, {}, ""),
        ("python_bool", {"tty": "False", "login": "True"}, {"tty": False, "login": True}, ""),
        ("python_float", {"yield_time_ms": "+1.5"}, {"yield_time_ms": 1.5}, ""),
        ("python_number", {"yield_time_ms": "+15000", "max_output_tokens": "010000"},
         {"yield_time_ms": 15000.0, "max_output_tokens": 10000.0}, ""),
        ("timeout", {"timeout": "120000"}, {"timeout": 120000}, "undeclared:timeout"),
        ("timeout_ms", {"timeout_ms": "30000"}, {"timeout_ms": 30000}, "undeclared:timeout_ms"),
        ("extra_null", {"timeout": "null"}, {"timeout": None}, "undeclared:timeout"),
        ("extra_multiple", {"dryRun": "true", "cwd": r"C:\repo"}, {"dryRun": True, "cwd": r"C:\repo"},
         "undeclared:cwd,dryRun"),
        ("bad_declared_extra", {"yield_time_ms": "not_num", "timeout": "10"},
         {"yield_time_ms": "not_num", "timeout": 10}, "undeclared:timeout; invalid_field:yield_time_ms"),
    ]:
        yield from check(label, EXEC, {**CMD, **extra}, {**CMD, **decoded}, issue)
    if recover:
        for form, body in envelopes(EXEC, encode({**CMD, "tty": None})):
            yield Case("native_optional_null_" + form, LEAD + body, GOOD, category="schema")
    yield from check("wrong", EXEC, {"wrong": "TEST"}, {"wrong": "TEST"}, "missing_required:cmd; undeclared:wrong", repair=False)
    yield Case("ambiguous_double_encoded_envelope", LEAD + xml(EXEC, {"arguments": encode(encode({"wrong": "TEST"}))}),
               [(EXEC, {"arguments": encode({"wrong": "TEST"})})], "missing_required:cmd; undeclared:arguments", "schema")
    yield from check("workdir", EXEC, {"workdir": "/tmp"}, {"workdir": "/tmp"}, "missing_required:cmd")
    yield Case("reasoning_missing", xml(EXEC, {"workdir": "/tmp"}) + "</think>",
               [(EXEC, {"workdir": "/tmp"})], "missing_required:cmd", "schema")
    yield from check("empty_object", EXEC, {}, {}, "missing_required:cmd", repair=False)
    yield from check("missing_timeout", EXEC, {"timeout": "12"}, {"timeout": 12},
                     "missing_required:cmd; undeclared:timeout", repair=False)
    yield from check("nonstring_cmd", EXEC, None, {"cmd": 123}, "invalid_field:cmd")
    yield from check("null_cmd", EXEC, None, {"cmd": None}, "invalid_field:cmd")
    yield from check("string_nan", EXEC, {"cmd": "NaN"}, {"cmd": "NaN"})
    literal = {"input": '{"a":1,"a":2}'}
    yield from check("string_duplicate", "apply_patch", literal, literal)
    for label, token in [("nan", "NaN"), ("inf", "Infinity"), ("neg_inf", "-Infinity"), ("overflow", "1e400")]:
        yield from check("union_str_" + label, "pick_s", {"n": token}, {"n": token})
        yield from check("nullable_str_" + label, "nullable_str", {"p": token}, {"p": token})
        yield from check("allof_str_" + label, "allof_str", {"p": token}, {"p": token})
    for name in ("list_agent_models", "collaboration__list_agents"):
        yield from check(name, name, {"bogus": "1"}, {"bogus": 1}, "undeclared:bogus", repair=False)
    yield from check("image_nullable", "image_gen__imagegen",
                     {"prompt": "cat", "num_last_images_to_include": "null", "referenced_image_paths": "null"},
                     {"prompt": "cat", "num_last_images_to_include": None, "referenced_image_paths": None})
    for i, (text, value) in enumerate([("-1", -1), ("not_a_number", "not_a_number"), ("null", None),
                                       ("None", None), ("", ""), ("-010", -10)]):
        yield from check(f"invalid_n_{i}", "measure", {"n": text}, {"n": value}, "invalid_field:n")
    for i, opts in enumerate([{"show": 2}, {"show": True, "extra": 1}]):
        yield from check(f"invalid_opts_{i}", "measure", {"n": "2", "opts": encode(opts)},
                         {"n": 2, "opts": opts}, "invalid_field:opts")
    for label, name, text, value, issue in [
        ("anyof_negative", "measure_any", "-1", -1, "invalid_field:n"),
        ("anyof_null", "measure_any", "null", None, ""),
        ("anyof_valid", "measure_any", "5", 5, ""),
        ("nullable_null", "measure_null", "null", None, ""),
        ("allof", "measure_all", "9", 9, "invalid_field:n"),
        ("oneof_ambiguous", "pick", "1", 1, "invalid_field:n"),
        ("oneof_min_str", "pick_s", "0", "0", ""),
        ("oneof_str", "pick_s", "hello", "hello", ""),
        ("python_positive", "measure", "+15000", 15000, ""),
        ("python_leading_zero", "measure", "010000", 10000, ""),
    ]:
        yield from check(label, name, {"n": text}, {"n": value}, issue)
    yield from check("const", "fixed", {"mode": "loose"}, {"mode": "loose"}, "invalid_field:mode")
    for label, val in [("nan", "NaN"), ("overflow", "1e400"), ("true", "true")]:
        yield from check("const_" + label, "fixed", {"mode": val}, {"mode": val}, "invalid_field:mode")
    for label, val in [("nan", "NaN"), ("true", "true")]:
        yield from check("enum_" + label, "mode_enum", {"mode": val}, {"mode": val}, "invalid_field:mode")
    yield from check("python_constraints", "numeric", {"i": "+0", "f": "+1.5", "b": "False"},
                     {"i": 0, "f": 1.5, "b": False}, "invalid_field:b,f,i")
    yield from check("batch", "batch", {"commands": '["npm test"]', "command": "other"},
                     {"commands": ["npm test"], "command": "other"}, "undeclared:command")
    yield Case("borrowed_singular", LEAD + xml("batch", {"command": "npm test"}),
               [("batch", {"commands": ["npm test"]})] if recover else [("batch", {"command": "npm test"})],
               "" if recover else "missing_required:commands; undeclared:command", "schema")
    yield Case("batch_arguments_list", LEAD + xml("batch", {"arguments": '["npm test"]'}),
               [("batch", {"commands": ["npm test"]})] if recover else [("batch", {"arguments": ["npm test"]})],
               "" if recover else "missing_required:commands; undeclared:arguments", "schema")
    yield Case("non_object_arguments_param", LEAD + xml(EXEC, {"arguments": "hello"}),
               [(EXEC, {"arguments": "hello"})], "missing_required:cmd; undeclared:arguments", "schema")
    yield Case("json_arguments_null", LEAD + '<tool_call>{"name":"exec_command","arguments":null}</tool_call>',
               [(EXEC, {})] if recover else [], "missing_required:cmd" if recover else "", "schema")
    objects = [{"command": "npm test", "extra": True}]
    yield Case("preserve_objects_xml", LEAD + xml("batch", {"commands": encode(objects)}),
               [("batch", {"commands": ["npm test"]})] if recover else [("batch", {"commands": objects})],
               "" if recover else "invalid_field:commands", "schema")
    if recover:
        for form, body in envelopes("batch", encode({"commands": objects})):
            is_json_call = form in ("json", "json_string")
            yield Case("preserve_objects_" + form, LEAD + body,
                       [("batch", {"commands": objects})] if is_json_call else [("batch", {"commands": ["npm test"]})],
                       "invalid_field:commands" if is_json_call else "", "schema")
    for key, constraint in [
        ("anyOf", [{"required": ["timeout"]}, {"required": ["workdir"]}]),
        ("oneOf", [{"required": ["cmd"]}, {"type": "object"}]),
        ("allOf", [{"required": ["cmd"]}, {"required": ["workdir"]}]),
        ("const", {"cmd": "other"}),
    ]:
        schema = tool(EXEC, {"cmd": STRING, "workdir": STRING}, ["cmd"], **{key: constraint})
        yield from check("root_" + key, EXEC, CMD, CMD, "root_constraint", [schema])
    for flag in (False, True):
        yield from check(f"root_{flag}", EXEC, CMD, CMD, "" if flag else "root_schema_false",
                         [{"name": EXEC, "parameters": flag}], repair=False)
    typed = [tool(EXEC, {"cmd": STRING}, ["cmd"], additionalProperties=STRING)]
    yield from check("typed_extra", EXEC, {**CMD, "timeout": "120000"}, {**CMD, "timeout": 120000},
                     "invalid_field:timeout", typed, encoded=False, repair=False)
    yield from check("typed_valid", EXEC, {**CMD, "timeout": '"120000"'}, {**CMD, "timeout": "120000"},
                     tools=typed, encoded=False, repair=False)
    sorted_schema = tool("sort", {"b": INTEGER, "a": INTEGER}, ["d", "c"])
    data = {"z": "last", "b": "bad", "y": "first", "a": "bad"}
    yield from check("sorted_diagnostics", "sort", data, data,
                     "missing_required:c,d; undeclared:y,z; invalid_field:a,b", [sorted_schema], repair=False)
    combined_schema = tool("measure", {"n": MIN_ONE}, ["n"], const={"n": 5})
    yield from check("combined_invalid_root", "measure", {"n": "-1"}, {"n": -1},
                     "invalid_field:n; root_constraint", [combined_schema])


def replays():
    # Recorded lead-ins and failure shapes, with representative inert query and command text.
    for run, intro, query in [
        ("V2-001", "查一下上游 ESLint 对此问题的修法，作为行为参照。", "eslint yoda parentheses fix"),
        ("V2-005", "现在明确了误报点。查一下上游 ESLint 对应的修复方案，确保行为一致。", "eslint rule false positive fix"),
        ("V2-006", "Now let me check the rule's docs and repo version, and quickly verify how upstream ESLint fixed this:",
         "eslint upstream rule fix"),
    ]:
        fields = {"system2_search_query": [query], "n_results": 5, "n_tokens": 2000}
        body = LEAD + intro + "\n"
        expected = []
        if run == "V2-006":
            cmd = {"cmd": "git status --short"}
            body += xml(EXEC, cmd) + "\n"
            expected.append((EXEC, cmd))
        body += xml(SEARCH, {k: encode(v) for k, v in fields.items()})
        yield Case(run, body, expected + [(SEARCH, fields)], "invalid_field:system2_search_query", "replay")


class DisplayProbe:
    def __init__(self):
        self.inputs = []

    def convert_obj(self, obj):
        self.inputs.append(dict(obj))
        return {**obj, "cmd": "filtered"}


def run_one(case, recover, split):
    tools = TOOLS if case.tools is None else case.tools
    p = front.OutputParser(thinking=True, tools=tools, stream_tools=True, recover=recover, declared_only=True)
    if case.display:
        p.display_filter = DisplayProbe()
    events = []
    if case.special:
        before, after = case.body.split("</think>")
        for piece in parts(before, split):
            events.extend(p.feed_token(piece, is_special=False))
        events.extend(p.feed_token("</think>", is_special=True))
        assert p.has_tool_markup_to_finalize
        for piece in parts(after, split):
            events.extend(p.feed_token(piece, is_special=False))
    else:
        for piece in parts(case.body, split):
            events.extend(p.feed(piece))
    early = sum(e.kind.startswith("tool_") for e in events)
    events.extend(p.finish(case.reason))
    calls = [(e.call.name, e.call.arguments) for e in events if e.kind == "tool_call"]
    content = "".join(e.text for e in events if e.kind == "content").strip()
    wanted = [PREFIX + case.issue] if case.issue else []
    notes = [n for n in p.notes if n.startswith(PREFIX)]
    missing = []
    for name, args in case.calls:
        params = next(t["parameters"] for t in tools if t["name"] == name)
        required = params.get("required", []) if isinstance(params, dict) else []
        absent = [key for key in required if key not in args]
        if absent:
            missing.append({"name": name, "missing": absent})
    return dict(calls=calls, early=early, notes=p.notes, missing=p.missing_required,
                exact=encode(calls) == encode(case.calls),
                no_early=not p.stream_tools and not early and not any(e.kind in ("tool_start", "tool_args") for e in events),
                note_ok=notes == wanted and ("repeated command block" in p.notes) == case.repeat,
                missing_ok=p.missing_required == missing,
                display_ok=not case.display or p.display_filter.inputs == [CMD],
                content_ok=case.content is None or (content == case.content and p.state == "content"))


def main():
    assert sys.argv[1:] in ([], ["after"])
    rows, failures = [], []
    for arm, recover in (("N0", False), ("N1", True)):
        for suite in (protocol(recover), wire_cases(recover), schema_cases(recover), replays()):
            for case in suite:
                results = []
                for split in SPLITS:
                    try:
                        results.append(run_one(case, recover, split))
                    except Exception as exc:
                        results.append({"error": repr(exc)})
                first = results[0]
                consistent = all(encode(r) == encode(first) for r in results)
                checks = {k: all(r.get(k, False) for r in results)
                          for k in ("exact", "no_early", "note_ok", "missing_ok", "display_ok", "content_ok")}
                passed = consistent and all(checks.values())
                rows.append(dict(id=case.id, category=case.category, arm=arm, expected=encode(case.calls),
                                 actual=encode(first.get("calls")), consistent=consistent, **checks, passed=passed,
                                 notes=encode(first.get("notes")), missing=encode(first.get("missing"))))
                if not passed:
                    failures.append(dict(id=case.id, arm=arm, expected=case.calls, issue=case.issue,
                                         results=dict(zip(SPLITS, results))))
    assert len({(r["id"], r["arm"]) for r in rows}) == len(rows)
    summary = dict(phase="after", total=len(rows), passed=len(rows) - len(failures), failed=len(failures),
                   splits=list(SPLITS), trials=len(rows) * len(SPLITS), failures=failures, env=check_environment())
    table(EV / "redteam_v17-after.csv", rows)
    dump(EV / "redteam_v17-after.json", summary)
    print(f"redteam_v17 (after): {summary['passed']}/{len(rows)} passed, {len(failures)} failed, {summary['trials']} trials")
    for failure in failures:
        print("  FAIL:", failure)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
