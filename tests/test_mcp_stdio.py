"""End-to-end: start `python -m mcpdj serve` (simulator) and talk MCP over stdio."""
import asyncio
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_mcp_stdio_roundtrip(tmp_path):
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    music = tmp_path / "music"
    music.mkdir()
    for n in ("Demo - Uno.mp3", "Demo - Dos.mp3"):
        (music / n).write_bytes(b"")
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'program = "sim"\n[library]\nfolders = ["{music.as_posix()}"]\n', encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(ROOT), "XDG_DATA_HOME": str(tmp_path / "data"), "APPDATA": str(tmp_path / "data")}
    params = StdioServerParameters(command=sys.executable, args=["-m", "mcpdj", "--config", str(cfg), "serve"], env=env)

    async def run():
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = await s.list_tools()
                names = {t.name for t in tools.tools}
                assert {"dj_status", "dj_deck", "dj_load", "dj_autopilot", "dj_transition"} <= names
                res = await s.call_tool("dj_library", {"query": "demo"})
                text = res.content[0].text
                assert "Demo - Dos" in text and "Demo - Uno" in text
                res = await s.call_tool("dj_load", {"deck": 1, "ref": "Uno", "play": True})
                assert "loaded" in res.content[0].text
                res = await s.call_tool("dj_status", {})
                assert "A: PLAY Demo - Uno" in res.content[0].text
                return len(names)

    n = asyncio.run(asyncio.wait_for(run(), 60))
    assert n == 12
