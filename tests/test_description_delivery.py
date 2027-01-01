"""Description delivery (S22): served, relayed and wire text of the server's strings."""
from __future__ import annotations

import hashlib
import json
import sys

import pytest
from fake_description_server import surface
from fake_host import CANARIES
from scenarios.crowding import experiment
from scenarios.description_delivery import description_server, run_host
from scenarios.loop_config import loop_config, loop_manifest

from mcp_e2e_harness import description_delivery as dd
from mcp_e2e_harness.drivers.claude_code import ClaudeCodeDriver
from mcp_e2e_harness.drivers.codex import CodexDriver
from mcp_e2e_harness.mcp_client import StdioMCPClient
from mcp_e2e_harness.reporting import rebuild
from mcp_e2e_harness.runner import run

INSTRUCTIONS, TOOLS = surface("long")
LONG = TOOLS[0]["description"]


def utf16_cut(text: str, units: int) -> str:
    return text.encode("utf-16-le")[:units * 2].decode("utf-16-le", "surrogatepass")


# ------------------------------------------------------------ strings and comparison

def test_method_hash_is_pinned():
    assert dd.METHOD_HASH == "c3ff52b4015472c2d6e191d7d046ff062f1719976b0e9ec6661772c03177151d"


def test_string_round_trips_exactly_with_three_lengths():
    text = "e\u0301 \u00e9\u00a0\r\n \U0001F4D0 "
    record = json.loads(json.dumps(dd.describe(text)))
    assert record["text"] == text
    assert record["length"] == {"code_points": 10, "utf16_units": 11, "utf8_bytes": 16}
    assert record["sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert "lone_surrogate" not in record


def test_cut_through_a_surrogate_pair_is_still_a_cut():
    text = "ab\U0001F4D0cd"
    cut = utf16_cut(text, 3)
    record = json.loads(json.dumps(dd.describe(cut)))
    assert record["lone_surrogate"] is True and record["text"] == cut
    assert record["sha256"] == hashlib.sha256(cut.encode("utf-8", "surrogatepass")).hexdigest()
    assert dd.compare(text, cut) == {"result": "cut", "cut_position": {
        "code_points": 3, "utf16_units": 3, "utf8_bytes": 5}}


@pytest.mark.parametrize("earlier,later,result", [
    ("abc", "abc", "identical"), ("abc", "ab", "cut"), ("abc", "ab…", "differs"), ("abc", "abcd", "differs"),
    ("abc", None, "absent"), (None, "abc", "added"), ("é", "e\u0301", "differs"), ("abc", "", "cut")])
def test_comparison_vocabulary(earlier, later, result):
    assert dd.compare(earlier, later)["result"] == result


def test_marker_after_a_cut_shows_as_differs_at_the_limit():
    got = dd.compare(LONG, utf16_cut(LONG, 4096) + "… [truncated]")
    assert got == {"result": "differs", "common_prefix": {
        "code_points": 4086, "utf16_units": 4096, "utf8_bytes": 4116}}


def test_schema_descriptions_reach_any_depth_and_skip_properties_named_description():
    schema = {"description": "top", "properties": {
        "description": {"type": "string", "description": "inner"},
        "a/b~c": {"anyOf": [{"description": "branch"}]}}}
    assert dd.schema_descriptions(schema) == {
        "/description": "top", "/properties/description/description": "inner",
        "/properties/a~1b~0c/anyOf/0/description": "branch"}


def test_fixture_strings_have_one_possible_prefix_position():
    for text in (INSTRUCTIONS, *(t["description"] for t in TOOLS)):
        runs = [text[i:i + 64] for i in range(len(text) - 63)]
        assert len(runs) == len(set(runs))
        assert sum(ord(ch) > 0xFFFF for ch in text[:200]) >= 8


# --------------------------------------------------------------------- location

def test_locate_whole_cut_short_and_absent():
    def texts(*values):
        return [({"in": "messages", "index": i, "role": "user"}, v) for i, v in enumerate(values)]

    match, where = dd.locate(INSTRUCTIONS, texts("none", f"x{INSTRUCTIONS}", f"{INSTRUCTIONS}y{INSTRUCTIONS}"))
    assert match == INSTRUCTIONS
    assert [(w["index"], w["offset"], w["boundary"]) for w in where] == [
        (1, 1, "end_of_value"), (2, 0, "mid_value"), (2, len(INSTRUCTIONS) + 1, "end_of_value")]
    match, where = dd.locate(INSTRUCTIONS, texts(INSTRUCTIONS[:70] + "!", INSTRUCTIONS[:900] + "..."))
    assert match == INSTRUCTIONS[:900] and [w["index"] for w in where] == [1]
    assert dd.locate(INSTRUCTIONS, texts(INSTRUCTIONS[:63])) == (None, [])
    assert dd.locate("short one", texts("a short one.")) [0] == "short one"
    assert dd.locate("short one", texts("a short on")) == (None, [])


def test_locate_keeps_the_half_of_a_split_surrogate_pair():
    text = "x" * 80 + "\U0001F4D0" + "tail"
    cut = utf16_cut(text, 81)
    match, _ = dd.locate(text, [({}, f"before {cut}… after")])
    assert match == cut and dd.compare(text, match)["cut_position"]["utf16_units"] == 81


# ---------------------------------------------------------------------- the wire

def built(*payloads, driver=None, surface_list="full", relayed=None, served=None, paths=None):
    driver = driver or ClaudeCodeDriver()
    served = served or dd.surface_strings(INSTRUCTIONS, TOOLS)
    relayed = served if relayed is None else relayed
    return dd.build_record(dd.RowInputs(
        server="desc", driver=driver.id, surface=surface_list, served=served, received=served, relayed=relayed,
        bodies=[(i, (paths or {}).get(i, "/v1/messages"), p) for i, p in enumerate(payloads, 1)], unreadable=0,
        wire_name=lambda t: driver.wire_tool_name("desc", t), namespace=driver.wire_namespace("desc"),
        skip_path=lambda p: p.endswith("count_tokens"), naming_rule="rule"))


def by_id(record):
    return {s["id"]: s for s in record["strings"]}


def entries(**extra):
    return [{"name": f"mcp__desc__{t['name']}", "description": t["description"],
             "input_schema": t["inputSchema"], **extra} for t in TOOLS]


def test_anthropic_and_chat_shapes_read_identical():
    chat = [{"type": "function", "function": {"name": e["name"], "description": e["description"],
                                              "parameters": e["input_schema"]}} for e in entries()]
    for payload in ({"tools": entries(), "system": INSTRUCTIONS, "messages": []},
                    {"tools": chat, "messages": [{"role": "system", "content": INSTRUCTIONS}]}):
        record = built(payload)
        assert {s["relayed_vs_wire"]["result"] for s in record["strings"]} == {"identical"}
        assert len(record["strings"]) == 6
        assert {t["delivery"] for t in record["tools"].values()} == {"upfront"}


def test_altered_parameter_and_added_parameter_description():
    tools = json.loads(json.dumps(entries()))
    properties = tools[1]["input_schema"]["properties"]
    del properties["note"]["description"]
    properties["extra"] = {"description": "the host's own"}
    strings = by_id(built({"tools": tools, "messages": []}))
    assert strings["tool:t_short#/properties/note/description"]["relayed_vs_wire"]["result"] == "absent"
    added = strings["tool:t_short#/properties/extra/description"]
    assert added["relayed_vs_wire"]["result"] == "added" and added["served"] is None


def test_surface_restriction_reads_not_exposed():
    strings = by_id(built({"tools": entries()[:1], "messages": []}, surface_list=["t_long"]))
    hidden = strings["tool:t_huge"]
    assert hidden["served"]["length"]["code_points"] == 17000
    assert hidden["relayed"] is hidden["wire"] is None
    assert {hidden[hop]["result"] for hop in dd.HOPS} == {"not_exposed"}


def test_side_requests_are_not_dropped_text():
    record = built({"messages": [{"role": "user", "content": "title?"}]},
                   {"tools": entries(), "system": INSTRUCTIONS, "messages": []},
                   {"tools": entries()[:1], "messages": []}, paths={3: "/v1/messages/count_tokens"})
    assert record["requests"] == {"compared_seq": [2], "without_tools_seq": [1], "count_tokens_seq": [3],
                                  "unreadable": 0}
    assert {s["relayed_vs_wire"]["result"] for s in record["strings"]} == {"identical"}


def test_deferred_tool_loaded_later_as_a_definition():
    first = {"tools": [{"name": "ToolSearch", "input_schema": {}}],
             "messages": [{"role": "user", "content": "deferred: mcp__desc__t_huge"}]}
    cut = [dict(e, description=e["description"][:16384]) for e in entries() if e["name"].endswith("t_huge")]
    record = built(first, {**first, "tools": first["tools"] + cut})
    assert record["tools"]["t_huge"]["delivery"] == "deferred"
    assert record["tools"]["t_huge"]["loaded"] == {"via": "definition", "seq": 2}
    huge = by_id(record)["tool:t_huge"]
    assert huge["relayed_vs_wire"]["result"] == "cut"
    assert huge["relayed_vs_wire"]["cut_position"]["code_points"] == 16384
    assert huge["wire"]["not_loaded_seq"] == [1]


def test_deferred_tool_loaded_by_reference():
    call = {"role": "user", "content": [{"type": "tool_result", "content": [
        {"type": "tool_reference", "tool_name": "mcp__desc__t_huge"}]}]}
    named = {"tools": [{"name": "ToolSearch", "input_schema": {}}],
             "messages": [{"role": "user", "content": "mcp__desc__t_huge"}]}
    unseen = by_id(built(named, {**named, "messages": [*named["messages"], call]}))["tool:t_huge"]
    assert unseen["relayed_vs_wire"]["result"] == "not_observed"
    assert unseen["relayed_vs_wire"]["text_observable"] is False
    assert (unseen["relayed_vs_wire"]["reference"], unseen["relayed_vs_wire"]["seq"]) == ("mcp__desc__t_huge", 2)
    # An entry that carries the mark and the definition has the text on the wire already.
    marked = built({"tools": entries(defer_loading=True), "messages": [call]})
    assert marked["tools"]["t_huge"]["delivery"] == "deferred"
    assert marked["tools"]["t_huge"]["loaded"]["via"] == "reference"
    assert by_id(marked)["tool:t_huge"]["relayed_vs_wire"]["result"] == "identical"


def test_codex_shape_namespace_named_and_instructions_cut():
    payload = {"input": [
        {"type": "additional_tools", "role": "developer", "tools": [
            {"type": "namespace", "name": "functions", "tools": [{"type": "custom", "name": "exec"}]}]},
        {"type": "message", "role": "developer", "content": [
            {"type": "input_text", "text": f"- mcp__desc: {INSTRUCTIONS[:250]}..."}]}]}
    record = built(payload, driver=CodexDriver())
    strings = by_id(record)
    assert strings["instructions"]["relayed_vs_wire"]["cut_position"]["code_points"] == 250
    assert strings["instructions"]["wire"]["versions"][0]["locations"] == [
        {"in": "messages", "index": 1, "block": 0, "role": "developer", "offset": 13, "boundary": "mid_value"}]
    assert record["tools"]["t_long"]["observations"][0]["basis"] == "namespace_named_without_definitions"
    assert strings["tool:t_long"]["relayed_vs_wire"]["result"] == "absent"
    rows = {"r": {"cell": "c", "description_delivery": dd.summarize_row(record)}}
    lines = dd.finding_lines(dd.summarize_run(rows, ["c"]))
    assert any("t_long: absent (deferred by the host" in line for line in lines)
    namespaced = built({"input": [{"type": "additional_tools", "tools": [
        {"type": "namespace", "name": "mcp__desc", "tools": [
            {"type": "function", "name": t["name"], "description": t["description"],
             "parameters": t["inputSchema"]} for t in TOOLS]}]}]}, driver=CodexDriver())
    assert by_id(namespaced)["tool:t_huge"]["relayed_vs_wire"]["result"] == "identical"


def test_server_that_varies_between_processes_is_not_blamed_on_the_harness():
    served = dd.surface_strings("one", [])
    other = dd.surface_strings("two", [])
    inputs = dict(server="desc", driver="x", surface="full", served=served, bodies=[], unreadable=0,
                  wire_name=str, namespace=None, skip_path=lambda p: False, naming_rule="r")
    varied = dd.build_record(dd.RowInputs(**inputs, received=other, relayed=other))
    assert varied["strings"][0]["served_vs_relayed"]["altered_by"] == "server"
    altered = dd.build_record(dd.RowInputs(**inputs, received=served, relayed=other))
    assert altered["strings"][0]["served_vs_relayed"]["altered_by"] == "harness"


def test_claude_code_wire_names_are_normalized():
    assert ClaudeCodeDriver().wire_tool_name("desc.sut", "t_long") == "mcp__desc_sut__t_long"


# ------------------------------------------------------------------- whole rows

def row(run_dir):
    path = run_dir / "basic/A/A1"
    return json.loads((path / dd.FILE_NAME).read_text()), json.loads((path / "meta.json").read_text())


def test_cut_row_is_recorded_reported_and_rebuilt(tmp_path, fake_api_upstream, monkeypatch):
    monkeypatch.setenv("FAKE_HOST_MODE", "cut")
    run_dir, result, logs = run_host(tmp_path, fake_api_upstream)
    assert not result.failures and {c["outcome"] for c in result.checks_report} == {"pass"}
    record, meta = row(run_dir)
    strings = by_id(record)
    assert {s["served_vs_relayed"]["result"] for s in strings.values()} == {"identical"}
    assert strings["tool:t_long"]["served"]["text"] == LONG
    assert strings["tool:t_long"]["wire"]["versions"][0]["text"] == utf16_cut(LONG, 4096)
    summary = meta["description_delivery"]
    assert summary["relayed_vs_wire"] == {"compared": 6, "results": {"cut": 3, "identical": 3}}
    assert LONG[:60] not in json.dumps(meta)
    manifest = json.loads((run_dir / "run-manifest.json").read_text())["description_delivery"]
    assert {f["string"] for f in manifest["finding"]["host"]} == {"tool:t_long", "tool:t_huge", "instructions"}
    assert set(manifest["finding"]) == {"note", "host"}
    assert manifest["cells"]["basic"]["strings"]["tool:t_long"]["relayed_vs_wire"][0]["rows"] == 1
    block = [line for line in logs if "4096 UTF-16 units" in line]
    assert len(block) == 3
    relogged = []
    again = rebuild(run_dir, overwrite=True, log=relogged.append)
    assert again["description_delivery"] == manifest and again["failures"] == 0
    assert [line for line in relogged if "4096 UTF-16 units" in line] == block


def test_whole_row_has_no_finding(tmp_path, fake_api_upstream):
    run_dir, _, logs = run_host(tmp_path, fake_api_upstream, "short")
    record, _ = row(run_dir)
    assert {s[hop]["result"] for s in record["strings"] for hop in dd.HOPS} == {"identical"}
    assert json.loads((run_dir / "run-manifest.json").read_text())["description_delivery"]["finding"] is None
    assert not any("DESCRIPTION DELIVERY" in line for line in logs)


def test_versions_carry_their_requests(tmp_path, fake_api_upstream, monkeypatch):
    monkeypatch.setenv("FAKE_HOST_MODE", "versions")
    run_dir, _, _ = run_host(tmp_path, fake_api_upstream)
    record, meta = row(run_dir)
    for name in ("tool:t_long", "instructions"):
        string = by_id(record)[name]
        assert [(v["seq"], v["result"]) for v in string["wire"]["versions"]] == [([1, 3], "identical"), ([2], "cut")]
        assert string["relayed_vs_wire"]["result"] == "cut"
        assert len(meta["description_delivery"]["strings"][name]["wire"]) == 2


def test_nothing_around_the_strings_reaches_an_artifact(tmp_path, fake_api_upstream, monkeypatch):
    monkeypatch.setenv("FAKE_HOST_MODE", "cut")
    run_dir, _, logs = run_host(tmp_path, fake_api_upstream)
    record, _ = row(run_dir)
    assert by_id(record)["instructions"]["relayed_vs_wire"]["result"] == "cut"  # the text was read
    held = "\n".join(logs).encode() + b"".join(p.read_bytes() for p in run_dir.rglob("*") if p.is_file())
    for canary in CANARIES.values():
        assert canary.encode() not in held


def test_unreadable_row_reads_not_observed(tmp_path, fake_api_upstream, monkeypatch):
    monkeypatch.setenv("FAKE_HOST_MODE", "unreadable")
    run_dir, result, logs = run_host(tmp_path, fake_api_upstream)
    record, meta = row(run_dir)
    # The one failure is the existing S7 rule for an unread surface, not this recording.
    assert result.failures == 1 and "zero readable model requests" in meta["harness_failure"]
    assert {s["relayed_vs_wire"]["result"] for s in record["strings"]} == {"not_observed"}
    assert meta["description_delivery"]["relayed_vs_wire"]["compared"] == 0
    assert not any("DESCRIPTION DELIVERY" in line for line in logs)


@pytest.mark.parametrize("broken", ["compare", "read_request", "build_record", "summarize_run"])
def test_a_raising_recorder_reads_error_and_changes_no_outcome(tmp_path, fake_api_upstream, monkeypatch, broken):
    def boom(*args, **kwargs):
        raise ZeroDivisionError("quotes the body: " + CANARIES["conversation"])

    monkeypatch.setattr(dd, broken, boom)
    run_dir, result, logs = run_host(tmp_path, fake_api_upstream)
    assert not result.failures and {c["outcome"] for c in result.checks_report} == {"pass"}
    assert any("ZeroDivisionError" in line for line in logs)
    summary = json.loads((run_dir / "run-manifest.json").read_text())["description_delivery"]
    if broken == "summarize_run":
        assert summary["error"]["exception"] == "ZeroDivisionError"
        return
    record, meta = row(run_dir)
    assert {s["relayed_vs_wire"]["result"] for s in record["strings"]} == {"error"}
    assert {s["relayed_vs_wire"]["error"]["exception"] for s in record["strings"]} == {"ZeroDivisionError"}
    assert meta["description_delivery"]["relayed_vs_wire"] == {"compared": 0, "results": {"error": 6}}
    assert set(summary["finding"]) == {"note", "recording_error"}
    assert CANARIES["conversation"] not in json.dumps([record, meta, summary])


def test_secret_in_a_description_is_an_error_without_the_text(tmp_path, fake_api_upstream, monkeypatch):
    monkeypatch.setattr("mcp_e2e_harness.runner.collect_scan_set", lambda data: [LONG[2000:2020]])
    run_dir, result, _ = run_host(tmp_path, fake_api_upstream)
    assert not result.failures
    record, _ = row(run_dir)
    assert record["error"]["exception"] == "SecretLeakError"
    assert LONG[2000:2020] not in json.dumps(record)


def test_row_from_an_older_harness_reads_not_recorded(tmp_path, fake_api_upstream):
    run_dir, _, _ = run_host(tmp_path, fake_api_upstream)
    path = run_dir / "basic/A/A1/meta.json"
    meta = json.loads(path.read_text())
    del meta["description_delivery"]
    path.write_text(json.dumps(meta))
    logs = []
    summary = rebuild(run_dir, overwrite=True, log=logs.append)["description_delivery"]
    assert summary["finding"] is None
    cell = summary["cells"]["basic"]
    assert (cell["rows_read"], cell["rows_not_recorded"], cell["strings"]) == (0, 1, None)
    assert "not recorded" in cell["note"] and any("not recorded" in line for line in logs)


def test_list_surface_row(tmp_path, fake_api_upstream):
    run_dir, _, _ = run_host(tmp_path, fake_api_upstream, tool_surface=["t_short"])
    strings = by_id(row(run_dir)[0])
    assert strings["tool:t_long"]["relayed_vs_wire"]["result"] == "not_exposed"
    assert strings["tool:t_short"]["relayed_vs_wire"]["result"] == "identical"


def test_loop_row_stops_instructions_at_the_harness(tmp_path, fake_openrouter):
    data = loop_manifest()
    data["server"] = description_server("long")
    logs = []
    config = loop_config(tmp_path, data, log=logs.append)
    assert not run(config).failures
    record = json.loads((config.run_dir / "loop-cell/A/A1" / dd.FILE_NAME).read_text())
    strings = by_id(record)
    instructions = strings.pop("instructions")
    assert {s[hop]["result"] for s in strings.values() for hop in dd.HOPS} == {"identical"}
    assert instructions["served_vs_relayed"] == {"result": "absent", "altered_by": "harness"}
    assert instructions["relayed_vs_wire"] == {"result": "absent", "lost_before_this_hop": True}
    finding = json.loads((config.run_dir / "run-manifest.json").read_text())["description_delivery"]["finding"]
    assert set(finding) == {"note", "harness"}
    assert any("THIS HARNESS" in line for line in logs)
    assert INSTRUCTIONS[:64] not in json.dumps(fake_openrouter.requests)


def test_crowded_row_counts_preturn_requests_and_only_the_server_under_test(tmp_path):
    config, _ = experiment(tmp_path, failures=(), repeats=None)
    path = config.run_dir / "loop-cell/A/A1"
    record = json.loads((path / dd.FILE_NAME).read_text())
    wire = [json.loads(line)["seq"] for line in (path / "api-surface.jsonl").read_text().splitlines()]
    assert len(wire) > 2 and record["requests"]["compared_seq"] == sorted(wire)
    assert {t["wire_name"].split("__")[1] for t in record["tools"].values()} == {"notes_sut"}
    assert "shared_notes" not in json.dumps(record)
    assert {s["relayed_vs_wire"]["result"] for s in record["strings"]} == {"identical"}


def test_recording_reads_every_page_of_tools(tmp_path):
    script = tmp_path / "paged.py"
    script.write_text('''
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m: continue
    page = (m.get("params") or {}).get("cursor")
    r = {"tools": [{"name": "b" if page else "a"}], **({} if page else {"nextCursor": "2"})}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {} if m["method"] == "initialize" else r}), flush=True)
''')
    with StdioMCPClient(sys.executable, [str(script)]) as client:
        assert [t["name"] for t in client.list_tools()] == ["a"]
        assert [t["name"] for t in client.list_all_tools()] == ["a", "b"]
