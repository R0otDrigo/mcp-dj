"""MCP server (stdio). Works with the official `mcp` Python SDK 1.x (FastMCP) and 2.x (MCPServer)."""
from __future__ import annotations

import json
import threading
import urllib.request

from .tools import SPECS, DJTools

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server  # type: ignore[no-redef]

INSTRUCTIONS = """You control a DJ program (Mixxx, VirtualDJ or a simulator).
Start with dj_status. Find music with dj_library / dj_suggest, load with dj_load,
mix with dj_transition, or let dj_autopilot run the whole set.
Answers are short on purpose; ask dj_track for details of one song.
Knobs are 0..1 with 0.5 neutral. Decks: 1=A (left), 2=B (right)."""

_DESC = {s["name"]: s["description"] for s in SPECS}


def build_server(tools: DJTools):
    mcp = _Server("mcp-dj", instructions=INSTRUCTIONS)

    def tool(fn):
        kw = {"description": _DESC[fn.__name__]}
        try:
            return mcp.tool(structured_output=False, **kw)(fn)
        except TypeError:  # very old SDKs
            return mcp.tool(**kw)(fn)

    @tool
    def dj_status() -> str:
        return tools.call("dj_status")

    @tool
    def dj_deck(deck: int, do: str, value: float | None = None, seconds: float | None = None) -> str:
        return tools.call("dj_deck", {"deck": deck, "do": do, "value": value, "seconds": seconds})

    @tool
    def dj_mixer(crossfader: float | None = None, master: float | None = None, seconds: float | None = None) -> str:
        return tools.call("dj_mixer", {"crossfader": crossfader, "master": master, "seconds": seconds})

    @tool
    def dj_fx(unit: int, deck: int | None = None, on: bool | None = None, mix: float | None = None,
              meta: float | None = None, effect: str | None = None) -> str:
        return tools.call("dj_fx", {"unit": unit, "deck": deck, "on": on, "mix": mix, "meta": meta, "effect": effect})

    @tool
    def dj_library(query: str = "", limit: int = 10, sort: str = "", stats: bool = False) -> str:
        return tools.call("dj_library", {"query": query, "limit": limit, "sort": sort, "stats": stats})

    @tool
    def dj_track(ref: str) -> str:
        return tools.call("dj_track", {"ref": ref})

    @tool
    def dj_load(deck: int, ref: str, play: bool = False) -> str:
        return tools.call("dj_load", {"deck": deck, "ref": ref, "play": play})

    @tool
    def dj_suggest(n: int = 5, flow: str | None = None, genre: str | None = None, after: str | None = None) -> str:
        return tools.call("dj_suggest", {"n": n, "flow": flow, "genre": genre, "after": after})

    @tool
    def dj_transition(style: str = "auto", bars: int | None = None, from_deck: int | None = None,
                      to_deck: int | None = None) -> str:
        return tools.call("dj_transition", {"style": style, "bars": bars, "from_deck": from_deck, "to_deck": to_deck})

    @tool
    def dj_autopilot(action: str, ref: str | None = None, flow: str | None = None, genres: str | None = None,
                     styles: str | None = None, bars: int | None = None, max_play: float | None = None,
                     style: str | None = None, moment: str | None = None) -> str:
        return tools.call("dj_autopilot", {"action": action, "ref": ref, "flow": flow, "genres": genres,
                                           "styles": styles, "bars": bars, "max_play": max_play, "style": style,
                                           "moment": moment})

    @tool
    def dj_vote(rate: str, ref: str | None = None) -> str:
        return tools.call("dj_vote", {"rate": rate, "ref": ref})

    @tool
    def dj_analyze(scope: str = "missing", limit: int | None = None) -> str:
        return tools.call("dj_analyze", {"scope": scope, "limit": limit})

    @tool
    def dj_raw(command: str) -> str:
        return tools.call("dj_raw", {"command": command})

    return mcp


class RemoteTools:
    """Forwards every tool to an mcp-dj that is already running (`mcp-dj web`). The music and the
    autopilot live there, so closing the AI app never stops the party."""

    def __init__(self, url: str):
        self.url = url.rstrip("/") + "/api/tool"

    def call(self, name: str, args: dict | None = None) -> str:
        req = urllib.request.Request(self.url, json.dumps({"name": name, "args": args or {}}).encode(),
                                     {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)["result"]
        except (OSError, ValueError, KeyError) as e:
            return f"error: mcp-dj is not answering at {self.url} ({e}). Is `mcp-dj web` running?"


def serve_attached(url: str) -> None:
    build_server(RemoteTools(url)).run("stdio")


def serve(app, web_port: int | None = None) -> None:
    tools = DJTools(app)
    if web_port:
        from .web import start_web
        threading.Thread(target=start_web, args=(app, tools, web_port), daemon=True).start()
    build_server(tools).run("stdio")
