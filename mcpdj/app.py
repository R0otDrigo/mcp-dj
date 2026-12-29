"""Builds the library, the program backend and the autopilot from a config file."""
from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .automix.engine import Autopilot, Settings
from .taste import Taste
from .library import (AnalysisCache, Library, default_mixxx_db, default_vdj_db, merged_loader,
                      read_folder, read_mixxx, read_virtualdj)


def data_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home()))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    d = base / "mcp-dj"
    d.mkdir(parents=True, exist_ok=True)
    return d


DEFAULT_CONFIG = """# mcp-dj configuration
program = "mixxx"          # mixxx | virtualdj | sim

[mixxx]
midi_port = "MCP Bridge"   # name of the loopMIDI port
decks = 2
db = ""                    # empty = find mixxxdb.sqlite automatically
fx_echo_unit = 1           # effect unit that has Echo loaded (used by the echo_out transition)
transport = "midi"         # midi | shim (shim is only for tests)
shim_port = 7777

[virtualdj]
url = "http://127.0.0.1:8090"  # free MCP Bridge plugin (or Network Control on the same port)
token = ""                     # password from mcp_bridge_vdj.ini / the plugin settings
db = ""                       # empty = Documents/VirtualDJ/database.xml
decks = 2

[library]
folders = []               # extra music folders to read (besides the program's database)

[chat]
# anthropic | openai | gemini | openrouter | groq | deepseek | mistral | xai | ollama | lmstudio | custom | none
provider = "none"
model = ""                 # the provider's model name; it must support tool calling
base_url = ""              # empty = the provider's own URL; set it for "custom" or your own server
api_key_env = ""           # empty = the provider's usual variable (OPENAI_API_KEY, GEMINI_API_KEY, ...)

[web]
port = 8765

[djauto]
folder = ""                # folder of the dj-auto program: reuses its votes and its beat analysis (read only)
data = ""                  # empty = the same folder; set it if dj-auto runs with DJ_AUTO_DATOS
"""


@dataclass
class Config:
    raw: dict = field(default_factory=dict)
    path: Path | None = None

    def get(self, dotted: str, default=None):
        cur = self.raw
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur if cur != "" else default

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        p = Path(path) if path else Path(os.environ.get("MCPDJ_CONFIG", data_dir() / "config.toml"))
        if not p.exists():
            if path:
                raise FileNotFoundError(p)
            p.write_text(DEFAULT_CONFIG, encoding="utf-8")
        raw = tomllib.loads(p.read_text(encoding="utf-8"))
        # environment overrides: MCPDJ_PROGRAM=sim, MCPDJ_MIXXX__DB=...
        for k, v in os.environ.items():
            if k == "MCPDJ_PROGRAM":
                raw["program"] = v
            elif k.startswith("MCPDJ_") and "__" in k:
                sec, key = k[6:].lower().split("__", 1)
                raw.setdefault(sec, {})[key] = v
        return cls(raw, p)


class App:
    def __init__(self, config: Config, connect: bool = True):
        self.config = config
        self.program = config.get("program", "mixxx")
        self.cache = AnalysisCache(data_dir() / "analysis.sqlite")
        self.taste = Taste(data_dir() / "votes.jsonl", config.get("djauto.folder"), config.get("djauto.data"),
                           teach=bool(config.get("djauto.teach", False)))
        self.library = Library(self._loader(), self.cache, taste=self.taste)
        # reading or analyzing the library must not fight the running program for its port
        self.backend = self._backend() if connect else None
        self.autopilot = Autopilot(self.backend, self.library, Settings(
            fx_unit=int(config.get("mixxx.fx_echo_unit", 1))), taste=self.taste)

    def _loader(self):
        loaders = []
        prog = self.program
        if prog == "mixxx" or (prog == "sim" and self.config.get("mixxx.db")):
            db = self.config.get("mixxx.db") or default_mixxx_db()
            if db:
                loaders.append(lambda db=db: read_mixxx(db))
        if prog == "virtualdj":
            db = self.config.get("virtualdj.db") or default_vdj_db()
            if db:
                loaders.append(lambda db=db: read_virtualdj(db))
        for folder in self.config.get("library.folders", []) or []:
            loaders.append(lambda f=folder: read_folder(f))
        if not loaders:
            print("mcp-dj: no library found (set [mixxx] db or [library] folders)", file=sys.stderr)
            return lambda: []
        return merged_loader(*loaders)

    def _backend(self):
        prog = self.program
        if prog == "sim":
            from .backends.sim import SimBackend
            return SimBackend(self.library, speed=float(self.config.get("sim.speed", 1.0)))
        if prog == "mixxx":
            from .backends.mixxx import MixxxBackend, default_loader
            from .transport import MidoTransport, TcpShimTransport
            if self.config.get("mixxx.transport", "midi") == "shim":
                tr = TcpShimTransport(int(self.config.get("mixxx.shim_port", 7777)))
            else:
                tr = MidoTransport(self.config.get("mixxx.midi_port", "MCP Bridge"))
            return MixxxBackend(self.library, tr, num_decks=int(self.config.get("mixxx.decks", 2)),
                                loader=default_loader(self.config.get("mixxx.display")),
                                fx_echo_unit=int(self.config.get("mixxx.fx_echo_unit", 1)))
        if prog == "virtualdj":
            from .backends.virtualdj import VirtualDJBackend
            return VirtualDJBackend(self.library, self.config.get("virtualdj.url", "http://127.0.0.1:8090"),
                                    token=self.config.get("virtualdj.token"),
                                    num_decks=int(self.config.get("virtualdj.decks", 2)))
        raise ValueError(f"unknown program {prog!r} (mixxx, virtualdj or sim)")
