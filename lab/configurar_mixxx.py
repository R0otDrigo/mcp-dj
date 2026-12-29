"""Deja mixxx.cfg y soundconfig.xml listos sin tocar nada a mano (solo dentro del laboratorio)."""
import sys
from pathlib import Path

base = Path(sys.argv[1])
cfg = base / "mixxx.cfg"
want = {
    "[Library]": {"RescanOnStartup": "1"},
    "[Controller]": {"MCP_Bridge": "1"},
    "[ControllerPreset]": {"MCP_Bridge": str(base / "controllers/MCP_Bridge.midi.xml")},
    "[Config]": {"hide_menubar": "0", "show_menubar_hint": "0"},
    "[ReplayGain]": {"ReplayGainEnabled": "1", "ReplayGainAnalyzerEnabled": "1"},
}
sections: dict[str, dict[str, str]] = {}
cur = None
for line in cfg.read_text("utf-8").splitlines() if cfg.exists() else []:
    if line.startswith("["):
        cur = sections.setdefault(line.strip(), {})
    elif line.strip() and cur is not None:
        k, _, v = line.partition(" ")
        cur[k] = v
for sec, vals in want.items():
    sections.setdefault(sec, {}).update(vals)
cfg.write_text("\n".join(f"{s}\n" + "".join(f"{k} {v}\n" for k, v in kv.items()) for s, kv in sections.items()), "utf-8")
