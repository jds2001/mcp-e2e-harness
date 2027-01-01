#!/usr/bin/env python3
"""A server whose own descriptions are the thing under test (description delivery).

``long``: every string class has a member past the limits Claude Code documents (4,096
characters up front, 16,384 through tool search). ``short``: everything is under 1,000.

Long strings are position-stamped, so no run of 64 characters repeats and a prefix has
exactly one possible position, and they carry ten characters outside the Basic
Multilingual Plane in their first 200, so code points, UTF-16 units and UTF-8 bytes
disagree at any limit. Lengths are in code points.
"""
from __future__ import annotations

import json
import sys

ASTRAL = "\U0001F4D0"


def stamped(label: str, length: int) -> str:
    """``length`` code points of ``label`` and running offsets; ten astral characters early."""
    text = f"{label} " + "".join(f"{i}{ASTRAL} " for i in range(10))
    while len(text) < length:
        text += f"{label}@{len(text):05d} "
    return text[:length - 1] + "."


def surface(kind: str) -> tuple[str, list[dict]]:
    """(instructions, tools) for the ``long`` or ``short`` server."""
    if kind == "long":
        sizes = {"t_long": 5000, "t_short": 150, "t_huge": 17000, "param": 5000, "instructions": 5000}
    elif kind == "short":
        sizes = {"t_long": 900, "t_short": 150, "t_huge": 950, "param": 900, "instructions": 900}
    else:
        raise ValueError(f"unknown surface {kind!r}")
    tools = []
    for name in ("t_long", "t_short", "t_huge"):
        schema = {"type": "object", "properties": {}}
        if name == "t_short":
            schema["properties"] = {
                "note": {"type": "string", "description": stamped("param", sizes["param"])},
                "options": {"type": "object", "properties": {
                    "a/b": {"type": "string", "description": "A nested parameter with a slash in its name."}}},
            }
        tools.append({"name": name, "description": stamped(name, sizes[name]), "inputSchema": schema})
    return stamped("instructions", sizes["instructions"]), tools


def main() -> int:
    instructions, tools = surface(sys.argv[1] if len(sys.argv) > 1 else "short")
    for raw in sys.stdin.buffer:
        if not raw.strip():
            continue
        msg = json.loads(raw)
        if msg.get("id") is None:
            continue
        method = msg.get("method")
        if method == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "descriptions", "version": "1"}, "instructions": instructions}
        elif method == "tools/list":
            result = {"tools": tools}
        elif method == "tools/call":
            result = {"content": [{"type": "text", "text": "ok"}]}
        else:
            result = {}
        sys.stdout.buffer.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}).encode() + b"\n")
        sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
