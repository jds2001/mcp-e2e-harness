"""The description fixture server behind a scripted host, run through the whole runner."""
from __future__ import annotations

import sys
from pathlib import Path

from conftest import FakeDriver, manifest_data, write_manifest

from mcp_e2e_harness.drivers.base import TurnContext, TurnSpec
from mcp_e2e_harness.manifest import load_manifest
from mcp_e2e_harness.runner import RunConfig, run

TESTS = Path(__file__).resolve().parents[1]
SERVER = TESTS / "fake_description_server.py"


class HostDriver(FakeDriver):
    def __init__(self, upstream: str):
        self.api_default_upstream = upstream

    def build_turn(self, ctx: TurnContext) -> TurnSpec:
        return TurnSpec(argv=[sys.executable, str(TESTS / "fake_host.py"), str(ctx.mcp_config_path)],
                        stdin_text=ctx.prompt, env_overrides={"FAKE_API_BASE": ctx.api_base_url or ""})


def description_server(kind: str) -> dict:
    return {"name": "desc", "transport": {"type": "stdio", "command": sys.executable, "args": [str(SERVER), kind]}}


def host_config(root: Path, upstream: str, kind: str = "long", **cell) -> tuple[RunConfig, list[str]]:
    data = manifest_data(
        server=description_server(kind),
        checks=[{"id": "typed", "applies_to": {"tool": "*"}, "assert": {"present": ["/response/content/0/type"]}}],
        measurements=[{"name": "coverage", "measure": "answer-coverage@1", "applies_to": {"tool": "*"},
                       "reference": "/response/content/0/text"}])
    data["cells"]["basic"].update(cell)
    logs: list[str] = []
    return RunConfig(load_manifest(write_manifest(root, data)), root / "run", ["basic"],
                     drivers={"fake": HostDriver(upstream)}, log=logs.append), logs


def run_host(root: Path, upstream: str, kind: str = "long", **cell):
    config, logs = host_config(root, upstream, kind, **cell)
    return config.run_dir, run(config), logs
