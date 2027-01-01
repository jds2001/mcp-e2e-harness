#!/usr/bin/env python3
"""A scripted host: puts a server's descriptions on the model wire the way a mode says.

argv[1] is the harness-written MCP config. Each mode is one behavior a real host could
have; the system text and the conversation always carry canaries that no artifact may
hold, and so does a request header.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mcp_e2e_harness.mcp_client import StdioMCPClient

CANARIES = {"before": "CANARY-BEFORE-7f3a", "after": "CANARY-AFTER-91bc",
            "conversation": "CANARY-TALK-55de", "header": "CANARY-HEADER-08aa"}


def cut16(text: str, units: int) -> str:
    return text.encode("utf-16-le")[:units * 2].decode("utf-16-le", "surrogatepass")


def main() -> int:
    mode = os.environ.get("FAKE_HOST_MODE", "whole")
    name, entry = next(iter(json.loads(Path(sys.argv[1]).read_text())["mcpServers"].items()))
    sys.stdin.read()
    with StdioMCPClient(entry["command"], entry["args"], env=dict(os.environ)) as client:
        served = client.list_tools()
        instructions = client.instructions or ""
        client.call_tool(served[0]["name"], {})

    def tools(limit: int | None) -> list[dict]:
        return [{"name": f"mcp__{name}__{t['name']}", "description": cut16(t["description"], limit or 10**6),
                 "input_schema": t["inputSchema"]} for t in served]

    def send(body: dict | bytes) -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        request = urllib.request.Request(os.environ["FAKE_API_BASE"] + "/v1/messages", data=data, headers={
            "Content-Type": "application/json", "X-Canary": CANARIES["header"]})
        urllib.request.urlopen(request, timeout=30).read()

    def body(limit: int | None) -> dict:
        return {"model": "fake", "tools": tools(limit),
                "system": [{"type": "text", "text": f"{CANARIES['before']}{cut16(instructions, limit or 10**6)}"
                                                    f"{CANARIES['after']}"}],
                "messages": [{"role": "user", "content": CANARIES["conversation"]}]}

    if mode == "unreadable":
        send(b"not json " + CANARIES["conversation"].encode())
    elif mode == "versions":
        for limit in (None, 4096, None):
            send(body(limit))
    else:
        send(body(4096 if mode == "cut" else None))
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
