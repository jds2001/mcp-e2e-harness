"""Description delivery: what text the model was given about the server (ruling S22).

documentation/10-harness.md, "Description delivery". For every string the server under
test publishes about itself -- each tool description, each ``description`` inside an
``inputSchema``, the ``instructions`` -- this records the text at three points and
compares neighbours:

* **served**: the server's answers to the harness's own ``initialize``/``tools/list``
  (the per-cell spawn check);
* **relayed**: what the harness handed the consumer (the trace proxy's answers; for the
  loop, the definitions and system prompt the scaffold built its requests from);
* **wire**: the model requests the recorder saw.

It is a measurement and never gates. Two rules shape the code: a failure here is an
``error`` result, never an exception that reaches the run, and nothing read from a
request body leaves this module except a matched server string -- which is why error
records name the exception and its line but not its message, which could quote the body.

Strings are compared in UTF-16 code units, because a host that counts in them can cut
through a surrogate pair; that cut is still a prefix, and code points would miss it.
"""
from __future__ import annotations

import hashlib
import json
import re
import traceback
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

METHOD_NAME = "description-delivery@1"

# The normative method, verbatim from documentation/10-harness.md. Edit nothing here: a
# content change is a new method version, never an in-place edit.
METHOD_TEXT = "\n".join((
    "**Comparison, method `description-delivery@1`.** Computed for served against relayed and for "
    "relayed against wire, per string, with exactly these results: `identical`; `cut` — the later "
    "string is a proper prefix of the earlier, with the cut position in all three units; `differs` — "
    "anything else, with the length of the common prefix and, for a tool or parameter description, the "
    "later string recorded whole, so that a marker appended after a cut (an ellipsis, a suffix) is "
    "visible as a `differs` whose common prefix sits at the limit; `absent` — the earlier point had "
    "the string and the later has none; `added` — the later point has a string the earlier did not; "
    "`not_exposed` — the tool is outside the cell's surface, so no comparison is owed; `not_observed` "
    "— no readable model request was captured; `error` — the recording or comparison raised, with the "
    "exception named. The last two are never folded into `identical` or `absent`: a scan that errors "
    "must not look like one that found nothing. A served-against-relayed result other than `identical` "
    "is the harness altering the text — an instrument finding about this harness, reported apart from "
    "host findings and never attributed to the driver.",
    "**Locating a string that has no field of its own.** A tool description in a request's tool array "
    "is read from its field. Server instructions have no field on the wire: a driver places them "
    "inside larger text. They are located by searching the text values of the request's system content "
    "and of its messages for the relayed instructions string — whole first (`identical`), else the "
    "longest prefix of it that occurs, with a floor of 64 characters or the whole string if shorter "
    "(`cut`, position recorded), else `absent`, which is the explicit \"not found on the wire\". Each "
    "location is recorded as where it was (system or message index and role, and the offset), and "
    "whether the match ran to the end of its containing string value (`boundary`: `end_of_value` or "
    "`mid_value`). **Nothing outside the matched span is written to any artifact** — the surrounding "
    "text is the rest of the system prompt. The cost is stated: a marker appended after cut "
    "instructions cannot be recorded and shows only as `boundary: mid_value`; the same search is the "
    "fallback for a tool description that appears in no tool array (a driver that sends no such array, "
    "or a definition that arrives later as text).",
))

METHOD_HASH = hashlib.sha256(METHOD_TEXT.encode("utf-8")).hexdigest()

SEARCH_FLOOR = 64
INSTRUCTIONS = "instructions"
HOPS = ("served_vs_relayed", "relayed_vs_wire")
COMPARED = ("identical", "cut", "differs", "absent", "added")
# Most serious first: what a string reads as when its wire versions disagree.
SEVERITY = ("error", "absent", "differs", "cut", "added", "not_observed", "identical", "not_exposed")
FINDINGS = ("error", "absent", "differs", "cut", "added")
FILE_NAME = "description-delivery.json"


# ------------------------------------------------------------------ strings

def _utf16(text: str) -> bytes:
    return text.encode("utf-16-le", "surrogatepass")


def lengths(text: str) -> dict:
    return {"code_points": len(text), "utf16_units": len(_utf16(text)) // 2,
            "utf8_bytes": len(text.encode("utf-8", "surrogatepass"))}


def describe(text: str | None) -> dict | None:
    """A string as recorded: text, three lengths, sha256. ``json.dumps`` escapes every
    non-ASCII character, so the text (a lone surrogate included) round-trips exactly."""
    if text is None:
        return None
    record = {"text": text, "length": lengths(text),
              "sha256": hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()}
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
        record["lone_surrogate"] = True
    return record


def comparison(result: str, **fields) -> dict:
    return {"result": result, **fields}


def compare(earlier: str | None, later: str | None) -> dict:
    if later is None:
        return comparison("absent")
    if earlier is None:
        return comparison("added")
    if earlier == later:
        return comparison("identical")
    a, b = _utf16(earlier), _utf16(later)
    if len(b) < len(a) and a.startswith(b):
        return comparison("cut", cut_position=lengths(later))
    units = next((i for i in range(0, min(len(a), len(b)), 2) if a[i:i + 2] != b[i:i + 2]),
                 min(len(a), len(b)))
    return comparison("differs", common_prefix=lengths(a[:units].decode("utf-16-le", "surrogatepass")))


# ----------------------------------------------------------------- surfaces

def schema_descriptions(schema: object, pointer: str = "") -> dict[str, str]:
    """Every string ``description`` at any depth, by JSON pointer. A *property* named
    ``description`` is a schema, not a string, and is walked like any other."""
    found: dict[str, str] = {}
    items: Iterator = iter(())
    if isinstance(schema, dict):
        items = iter(schema.items())
    elif isinstance(schema, list):
        items = ((str(i), value) for i, value in enumerate(schema))
    for key, value in items:
        here = f"{pointer}/{str(key).replace('~', '~0').replace('/', '~1')}"
        if key == "description" and isinstance(value, str):
            found[here] = value
        else:
            found.update(schema_descriptions(value, here))
    return found


def tool_strings(description: object, schema: object) -> dict:
    return {"description": description if isinstance(description, str) else None,
            "params": schema_descriptions(schema)}


def surface_strings(instructions: object, tools: list) -> dict:
    """The recorded strings of one ``initialize`` + ``tools/list`` exchange."""
    return {"instructions": instructions if isinstance(instructions, str) else None,
            "tools": {t["name"]: tool_strings(t.get("description"), t.get("inputSchema"))
                      for t in tools if isinstance(t, dict) and isinstance(t.get("name"), str)}}


def _lookup(surface: dict | None, tool: str | None, pointer: str | None) -> str | None:
    if surface is None:
        return None
    if tool is None:
        return surface.get("instructions")
    entry = (surface.get("tools") or {}).get(tool)
    if entry is None:
        return None
    return entry["description"] if pointer is None else entry["params"].get(pointer)


# --------------------------------------------------------------------- wire

@dataclass
class WireRequest:
    """One model request, reduced to where the server's strings could be."""
    seq: int
    entries: dict[str, dict] = field(default_factory=dict)    # wire tool name -> its entry
    texts: list[tuple[dict, str]] = field(default_factory=list)  # (location, text value)
    declared: set[str] = field(default_factory=set)           # names declared without a definition
    references: set[str] = field(default_factory=set)         # tool_reference blocks
    has_tools: bool = False


def _texts(node: object) -> Iterator[str]:
    """Text values of a content node, across the Messages, chat and Responses shapes."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, list):
        for item in node:
            yield from _texts(item)
    elif isinstance(node, dict):
        for key in ("text", "content", "output"):
            if key in node:
                yield from _texts(node[key])


def _references(node: object) -> Iterator[str]:
    if isinstance(node, list):
        for item in node:
            yield from _references(item)
    elif isinstance(node, dict):
        if node.get("type") == "tool_reference" and isinstance(node.get("tool_name"), str):
            yield node["tool_name"]
        yield from _references(node.get("content"))


def _add_entries(request: WireRequest, tools: object, source: str, namespace: str = "") -> None:
    for tool in tools if isinstance(tools, list) else []:
        if not isinstance(tool, dict):
            continue
        request.has_tools = True
        body = tool["function"] if isinstance(tool.get("function"), dict) else tool
        name = body.get("name")
        if tool.get("type") == "namespace":
            _add_entries(request, tool.get("tools"), source, f"{name}__")
        elif isinstance(name, str):
            schema = next((body[k] for k in ("input_schema", "parameters", "inputSchema") if k in body), None)
            request.entries.setdefault(namespace + name, {
                "strings": tool_strings(body.get("description"), schema),
                "defined": isinstance(body.get("description"), str) or schema is not None,
                "deferred": tool.get("defer_loading") is True or body.get("defer_loading") is True,
                "source": source})


def read_request(seq: int, payload: dict) -> WireRequest:
    request = WireRequest(seq)
    _add_entries(request, payload.get("tools"), "tools")
    for key in ("system", "instructions"):
        for block, text in enumerate(_texts(payload.get(key))):
            request.texts.append(({"in": "system", "index": block, "role": "system"}, text))
    messages = payload.get("messages") if isinstance(payload.get("messages"), list) else payload.get("input")
    if isinstance(messages, str):
        messages = [{"role": "user", "content": messages}]
    for index, message in enumerate(messages if isinstance(messages, list) else []):
        if not isinstance(message, dict):
            continue
        role = message.get("role") or message.get("type")
        for block, text in enumerate(_texts(message)):
            request.texts.append(({"in": "messages", "index": index, "block": block, "role": role}, text))
        request.references.update(_references(message.get("content")))
        # Responses-shape drivers carry definitions inside input items.
        _add_entries(request, message.get("tools"), f"input:{message.get('type')}")
    metadata = payload.get("client_metadata")
    turn = metadata.get("x-codex-turn-metadata") if isinstance(metadata, dict) else None
    if isinstance(turn, str):
        try:
            turn = json.loads(turn)
        except ValueError:
            turn = None
    if isinstance(turn, dict) and isinstance(turn.get("code_mode_tool_names"), dict):
        request.declared.update(turn["code_mode_tool_names"])
        request.has_tools = True
    return request


def _longest_prefix(needle: str, text: str) -> str:
    """The longest prefix of ``needle`` occurring in ``text``; "" below the floor."""
    low = SEARCH_FLOOR
    if len(needle) <= low or needle[:low] not in text:
        return ""
    high = len(needle)
    while low < high:  # every prefix of an occurring prefix occurs
        middle = (low + high + 1) // 2
        if needle[:middle] in text:
            low = middle
        else:
            high = middle - 1
    if low < len(needle) and ord(needle[low]) > 0xFFFF:
        half = needle[:low] + _utf16(needle[low])[:2].decode("utf-16-le", "surrogatepass")
        if half in text:  # the cut fell inside a surrogate pair
            return half
    return needle[:low]


def locate(needle: str, texts: list[tuple[dict, str]]) -> tuple[str | None, list[dict]]:
    """(matched text, its locations): whole if it occurs anywhere, else the longest prefix."""
    if not needle:
        return None, []
    match = needle
    if not any(needle in text for _, text in texts):
        match = max((_longest_prefix(needle, text) for _, text in texts),
                    key=lambda found: len(_utf16(found)), default="")
    if not match:
        return None, []
    locations = []
    for where, text in texts:
        at = text.find(match)
        while at != -1:
            locations.append({**where, "offset": at, "boundary": (
                "end_of_value" if at + len(match) == len(text) else "mid_value")})
            at = text.find(match, at + len(match))
    return match, locations


def _named(name: str, request: WireRequest) -> bool:
    pattern = re.compile(rf"(?<![A-Za-z0-9_-]){re.escape(name)}(?![A-Za-z0-9_-])")
    return name in request.declared or any(name in text and pattern.search(text) for _, text in request.texts)


_PENDING = object()  # deferred and not loaded yet: the model has no text to compare


class WireView:
    """The row's comparable model requests and what each shows for a string."""

    def __init__(self, bodies: list[tuple[int, str, dict]], skip: Callable[[str], bool]):
        self.skipped = [seq for seq, path, _ in bodies if skip(path)]
        requests = [read_request(seq, payload) for seq, path, payload in bodies if not skip(path)]
        with_tools = [r for r in requests if r.has_tools]
        # A side request that declares no tools at all (a title, a summary) is not a
        # request that dropped the server's text.
        self.requests = with_tools or requests
        self.without_tools = [r.seq for r in requests if with_tools and not r.has_tools]

    def delivery(self, wire_name: str, namespace: str | None) -> dict:
        by_state: dict[tuple, list[int]] = {}
        loaded = None
        for request in self.requests:
            entry = request.entries.get(wire_name)
            if entry is not None:
                state = ("deferred" if entry["deferred"] or not entry["defined"] else "upfront",
                         "defer_loading" if entry["deferred"] else entry["source"])
            elif _named(wire_name, request):
                state = ("deferred", "named_without_definition")
            elif namespace and _named(namespace, request):
                state = ("deferred", "namespace_named_without_definitions")
            else:
                state = (None, "not_on_wire")
            by_state.setdefault(state, []).append(request.seq)
            was_deferred = any(key[0] == "deferred" for key in by_state)
            if loaded is None and was_deferred:
                if wire_name in request.references:
                    loaded = {"via": "reference", "seq": request.seq, "reference": wire_name}
                elif state[0] == "upfront":
                    loaded = {"via": "definition", "seq": request.seq}
        states = [{"delivery": key[0], "basis": key[1], "seq": seqs} for key, seqs in by_state.items()]
        top = next((s["delivery"] for s in states if s["delivery"]), None)
        return {"delivery": top, "observations": states, "loaded": loaded}

    def _tool_value(self, request: WireRequest, needle: str | None, wire_name: str,
                    pointer: str | None, deferred: bool):
        entry = request.entries.get(wire_name)
        if entry is not None and entry["defined"]:
            strings = entry["strings"]
            return (strings["description"] if pointer is None else strings["params"].get(pointer)), None
        text, locations = locate(needle, request.texts) if needle else (None, [])
        if text is None and deferred:
            return _PENDING, None
        return text, locations or None

    def versions(self, needle: str | None, wire_name: str | None, pointer: str | None,
                 deferred: bool) -> tuple[list[dict], list[int]]:
        """(distinct wire values with their seq lists, seqs where the tool was still deferred)"""
        grouped: dict[str | None, dict] = {}
        pending = []
        for request in self.requests:
            if wire_name is None:
                text, locations = locate(needle, request.texts) if needle else (None, [])
            else:
                text, locations = self._tool_value(request, needle, wire_name, pointer, deferred)
            if text is _PENDING:
                pending.append(request.seq)
                continue
            version = grouped.setdefault(text, {"seq": [], "text": text})
            version["seq"].append(request.seq)
            if locations and "locations" not in version:
                version.update(locations=locations, occurrences=len(locations), locations_at_seq=request.seq)
        return list(grouped.values()), pending

    def params_on_wire(self, wire_name: str) -> set[str]:
        return {p for r in self.requests if wire_name in r.entries
                for p in r.entries[wire_name]["strings"]["params"]}


# ------------------------------------------------------------------- record

def error_record(exc: BaseException) -> dict:
    """The exception named and placed, without its message (see the module docstring)."""
    frames = traceback.extract_tb(exc.__traceback__)
    where = f"{Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else None
    return {"exception": type(exc).__name__, "at": where}


@dataclass
class RowInputs:
    """Everything one row's recording is computed from."""
    server: str
    driver: str
    surface: object                          # "full" or the cell's tool list
    served: dict | None
    received: dict | None                    # what this row's server process sent the proxy
    relayed: dict | None
    bodies: list[tuple[int, str, dict]]      # (seq, path, parsed body), in memory only
    unreadable: int
    wire_name: Callable[[str], str]
    namespace: str | None
    skip_path: Callable[[str], bool]
    naming_rule: str
    notes: list[str] = field(default_factory=list)


def _string_ids(inputs: RowInputs, wire: WireView | None) -> list[tuple[str | None, str | None]]:
    ids: dict[tuple[str | None, str | None], None] = {}
    surfaces = [s for s in (inputs.served, inputs.relayed) if s is not None]
    for surface in surfaces:
        for tool, strings in surface["tools"].items():
            on_wire = []
            if wire is not None:
                name = inputs.wire_name(tool)
                on_wire = [r.entries[name]["strings"]["description"] for r in wire.requests if name in r.entries]
            if strings["description"] is not None or any(text is not None for text in on_wire):
                ids.setdefault((tool, None))
            for pointer in strings["params"]:
                ids.setdefault((tool, pointer))
            if wire is not None:
                for pointer in sorted(wire.params_on_wire(inputs.wire_name(tool))):
                    ids.setdefault((tool, pointer))
    if any(s["instructions"] is not None for s in surfaces):
        ids.setdefault((None, None))
    return list(ids)


def _string_record(inputs: RowInputs, wire: WireView | None, wire_error: dict | None,
                   deliveries: dict, tool: str | None, pointer: str | None) -> dict:
    record = {"id": string_id(tool, pointer), "tool": tool, "pointer": pointer,
              "served": describe(_lookup(inputs.served, tool, pointer)), "relayed": None, "wire": None}
    if tool is not None and inputs.surface != "full" and tool not in inputs.surface:
        return {**record, **{hop: comparison("not_exposed") for hop in HOPS}}
    served, relayed = (_lookup(s, tool, pointer) for s in (inputs.served, inputs.relayed))
    record["relayed"] = describe(relayed)
    if inputs.relayed is None:
        record[HOPS[0]] = comparison("not_observed", note="the consumer never received the server's surface")
    else:
        record[HOPS[0]] = compare(served, relayed)
        if record[HOPS[0]]["result"] != "identical" and inputs.received is not None:
            # A server whose text varies between processes is not the harness altering it.
            received = _lookup(inputs.received, tool, pointer)
            record[HOPS[0]]["altered_by"] = "server" if received == relayed else "harness"
    if wire_error is not None:
        record[HOPS[1]] = comparison("error", error=wire_error)
        return record
    if wire is None or not wire.requests:
        record[HOPS[1]] = comparison("not_observed", note="no readable model request")
        return record
    if inputs.relayed is None:
        record[HOPS[1]] = comparison("not_observed", note="no relayed string to compare with")
        return record
    delivery = deliveries.get(tool) or {}
    versions, pending = wire.versions(relayed if relayed is not None else served,
                                      inputs.wire_name(tool) if tool is not None else None,
                                      pointer, delivery.get("delivery") == "deferred")
    loaded = delivery.get("loaded") or {}
    if not versions and loaded.get("via") == "reference":
        record[HOPS[1]] = comparison("not_observed", text_observable=False,
                                     reference=loaded["reference"], seq=loaded["seq"],
                                     note="loaded by a reference the endpoint expands on its own side")
        return record
    if not versions:
        versions, pending = [{"seq": pending, "text": None}], []
    wire_record = []
    for version in versions:
        text = version.pop("text")
        outcome = compare(relayed, text)
        if text is None and relayed is None:
            outcome["lost_before_this_hop"] = True
        wire_record.append({**version, **(describe(text) or {"text": None}), **outcome})
    record["wire"] = {"versions": wire_record, **({"not_loaded_seq": pending} if pending else {})}
    worst = min(wire_record, key=lambda v: ("lost_before_this_hop" in v, SEVERITY.index(v["result"])))
    record[HOPS[1]] = {k: worst[k] for k in ("result", "cut_position", "common_prefix", "lost_before_this_hop")
                       if k in worst}
    return record


def string_id(tool: str | None, pointer: str | None) -> str:
    if tool is None:
        return INSTRUCTIONS
    return f"tool:{tool}" if pointer is None else f"tool:{tool}#{pointer}"


def build_record(inputs: RowInputs) -> dict:
    """The row's ``description-delivery.json``."""
    if inputs.served is None:
        raise LookupError("no served strings were captured")
    wire, wire_error, deliveries = None, None, {}
    tools = list(dict.fromkeys([*inputs.served["tools"], *(inputs.relayed or {}).get("tools", {})]))
    exposed = [t for t in tools if inputs.surface == "full" or t in inputs.surface]
    try:
        wire = WireView(inputs.bodies, inputs.skip_path)
        if wire.requests:
            deliveries = {t: wire.delivery(inputs.wire_name(t), inputs.namespace) for t in exposed}
    except Exception as exc:
        wire, wire_error = None, error_record(exc)
    strings = []
    for tool, pointer in _string_ids(inputs, wire):
        try:
            strings.append(_string_record(inputs, wire, wire_error, deliveries, tool, pointer))
        except Exception as exc:
            failed = comparison("error", error=error_record(exc))
            strings.append({"id": string_id(tool, pointer), "tool": tool, "pointer": pointer,
                            "served": None, "relayed": None, "wire": None, **dict.fromkeys(HOPS, failed)})
    return {
        "method": METHOD_NAME, "method_hash": METHOD_HASH,
        "server": inputs.server, "driver": inputs.driver, "wire_naming_rule": inputs.naming_rule,
        "requests": {"compared_seq": [r.seq for r in wire.requests] if wire else [],
                     "without_tools_seq": wire.without_tools if wire else [],
                     "count_tokens_seq": wire.skipped if wire else [],
                     "unreadable": inputs.unreadable},
        "tools": {t: {"exposed": t in exposed, "wire_name": inputs.wire_name(t) if t in exposed else None,
                      **deliveries.get(t, {"delivery": None})} for t in tools},
        "strings": strings,
        **({"notes": inputs.notes} if inputs.notes else {}),
    }


def failed_record(served: dict | None, exc: BaseException) -> dict:
    """The file for a recording that raised: every known string reads ``error``. The
    strings themselves are left out -- they may be why it raised (a secret in one)."""
    failed = comparison("error", error=error_record(exc))
    ids = [(None, None)] if (served or {}).get("instructions") is not None else []
    for tool, strings in ((served or {}).get("tools") or {}).items():
        ids += [(tool, None)] if strings["description"] is not None else []
        ids += [(tool, pointer) for pointer in strings["params"]]
    return {"method": METHOD_NAME, "method_hash": METHOD_HASH, "error": error_record(exc), "tools": {},
            "strings": [{"id": string_id(*key), "tool": key[0], "pointer": key[1], "served": None,
                         "relayed": None, "wire": None, **dict.fromkeys(HOPS, failed)} for key in ids]}


# ---------------------------------------------------------------- summaries

def _count(values) -> dict:
    counts: dict = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts


def summarize_row(record: dict) -> dict:
    """``meta.json`` -> ``description_delivery``: lengths and results, no text."""
    strings = {}
    for item in record["strings"]:
        versions = (item["wire"] or {}).get("versions") or []
        strings[item["id"]] = {
            "served": (item["served"] or {}).get("length"),
            "relayed": (item["relayed"] or {}).get("length"),
            "wire": [{"length": v.get("length"),
                      **{k: v[k] for k in ("result", "cut_position", "common_prefix", "lost_before_this_hop")
                         if k in v}} for v in versions],
            "delivery": (record["tools"].get(item["tool"]) or {}).get("delivery"),
            **{hop: item[hop] for hop in HOPS}}
    return {"method": record["method"], "method_hash": record["method_hash"], "path": FILE_NAME,
            **({"error": record["error"]} if "error" in record else {}),
            "strings_recorded": len(strings),
            **{hop: {"compared": sum(s[hop]["result"] in COMPARED for s in strings.values()),
                     "results": _count(s[hop]["result"] for s in strings.values())} for hop in HOPS},
            "strings": strings}


def _tally(rows: list[dict]) -> list[dict]:
    """Distinct dicts with the number of rows showing each."""
    seen: dict[str, dict] = {}
    for row in rows:
        seen.setdefault(json.dumps(row, sort_keys=True), {**row, "rows": 0})["rows"] += 1
    return list(seen.values())


def _hop_outcomes(entry: dict, hop: str) -> list[dict]:
    """The distinct outcomes one row shows for a string at one hop."""
    if hop == HOPS[1] and entry["wire"]:
        found = [{"wire_length": v["length"], **{k: x for k, x in v.items() if k != "length"}} for v in entry["wire"]]
    else:
        side = {"relayed_length": entry["relayed"]} if hop == HOPS[0] else {"wire_length": None}
        found = [{"result": entry[hop]["result"], **side,
                  **{k: entry[hop][k] for k in ("cut_position", "common_prefix", "altered_by", "error")
                     if k in entry[hop]}}]
    if hop == HOPS[1]:
        found = [{**item, "delivery": entry["delivery"]} for item in found]
    return [{k: v for k, v in item.items() if k != "rows"} for item in _tally(found)]


def summarize_run(rows: dict[str, dict], cells: list[str]) -> dict:
    """``run-manifest.json`` -> ``description_delivery``, from row metas alone (DR-4)."""
    out: dict = {"method": METHOD_NAME, "method_hash": METHOD_HASH, "cells": {}, "finding": None}
    groups: dict[str, list[dict]] = {"host": [], "harness": [], "server": [], "recording_error": []}
    for cell in cells:
        mine = {label: meta for label, meta in rows.items() if meta["cell"] == cell}
        read = {label: meta["description_delivery"] for label, meta in mine.items()
                if (meta.get("description_delivery") or {}).get("strings") is not None}
        entry = out["cells"][cell] = {"rows": len(mine), "rows_read": len(read),
                                      "rows_not_recorded": len(mine) - len(read), "strings": None}
        if len(read) < len(mine):
            entry["note"] = "not recorded: row(s) without description-delivery.json; nothing is claimed of them"
        if not read:
            continue
        entry["method_hashes"] = sorted({record["method_hash"] for record in read.values()})
        entry["strings"] = {}
        for name in dict.fromkeys(name for record in read.values() for name in record["strings"]):
            shown = [record["strings"][name] for record in read.values() if name in record["strings"]]
            summary = entry["strings"][name] = {
                "rows": len(shown), "served": _tally([{"length": s["served"]} for s in shown]),
                "relayed": _tally([{"length": s["relayed"]} for s in shown]),
                "delivery": _tally([{"delivery": s["delivery"]} for s in shown]),
                **{hop: _tally([o for s in shown for o in _hop_outcomes(s, hop)]) for hop in HOPS}}
            for hop in HOPS:
                for outcome in summary[hop]:
                    if outcome["result"] not in FINDINGS or outcome.get("lost_before_this_hop"):
                        continue
                    group = ("recording_error" if outcome["result"] == "error" else "host" if hop == HOPS[1]
                             else outcome.get("altered_by", "harness"))
                    groups[group].append({"cell": cell, "string": name, "hop": hop, **outcome,
                                          "rows_read": len(read)})
        # A recording that failed before any string was known still has to be seen.
        for failed in _tally([{"error": r["error"]} for r in read.values() if r.get("error") and not r["strings"]]):
            groups["recording_error"].append({"cell": cell, "string": None, "hop": None, "result": "error",
                                              **failed, "rows_read": len(read)})
    if any(groups.values()):
        out["finding"] = {"note": "a measurement; exit status, checks, slots and scoring are unchanged by it",
                          **{name: items for name, items in groups.items() if items}}
    return out


_GROUP_TITLES = {
    "host": "by the host (relayed -> wire)",
    "harness": "by THIS HARNESS (served -> relayed) -- an instrument finding, not the driver's",
    "server": "by the server itself (its text differed between two of its own processes)",
    "recording_error": "recording errors (nothing is claimed of these strings)",
}


def _units(length: dict) -> str:
    return (f"{length['utf16_units']} UTF-16 units / {length['code_points']} code points / "
            f"{length['utf8_bytes']} UTF-8 bytes")


def finding_lines(summary: dict | None) -> list[str]:
    """The terminal block; empty when there is nothing to say."""
    if not summary:
        return []
    if "error" in summary:
        return [f"description delivery: summary not computed ({summary['error']['exception']}); not an outcome"]
    lines = []
    unread = {c: e["rows_not_recorded"] for c, e in summary["cells"].items() if e["rows_not_recorded"]}
    if unread:
        lines.append("description delivery: not recorded for "
                     + ", ".join(f"{n} row(s) of {c}" for c, n in unread.items()))
    if not summary["finding"]:
        return lines
    lines.append(f"DESCRIPTION DELIVERY ({summary['method']}): text about the server did not arrive unchanged "
                 "-- a measurement, no outcome depends on it")
    for group, title in _GROUP_TITLES.items():
        items = summary["finding"].get(group)
        if not items:
            continue
        lines.append(f"  {title}:")
        for item in items:
            detail = ""
            if "cut_position" in item:
                detail = f" at {_units(item['cut_position'])}"
            elif "common_prefix" in item:
                detail = f" after a common prefix of {_units(item['common_prefix'])}"
            elif "error" in item:
                detail = f" {item['error']['exception']} at {item['error']['at']}"
            elif item["result"] == "absent" and item.get("delivery") == "deferred":
                detail = " (deferred by the host; no definition ever crossed the wire)"
            lines.append(f"    {item['cell']}  {item['string'] or '(all strings)'}: {item['result']}{detail}"
                         f"  [{item['rows']} of {item['rows_read']} row(s)]")
    return lines
