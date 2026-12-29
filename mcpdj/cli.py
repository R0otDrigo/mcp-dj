"""Command line: mcp-dj serve | web | analyze | doctor | install-mapping | config"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path

from .app import App, Config, data_dir

BRIDGE_DIR = Path(__file__).resolve().parent / "mixxx_bridge"


def mixxx_controllers_dir() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Mixxx" / "controllers"
    if sys.platform == "darwin":
        return Path.home() / "Library/Containers/org.mixxx.mixxx/Data/Library/Application Support/Mixxx/controllers"
    return Path.home() / ".mixxx" / "controllers"


def cmd_install_mapping(args) -> int:
    dest = Path(args.dest) if args.dest else mixxx_controllers_dir()
    dest.mkdir(parents=True, exist_ok=True)
    for f in ("MCP_Bridge.midi.xml", "MCP_Bridge.js"):
        shutil.copy2(BRIDGE_DIR / f, dest / f)
    print(f"copied MCP Bridge mapping to {dest}")
    print("In Mixxx: Preferences > Controllers > 'MCP Bridge' > Load mapping 'MCP Bridge' > Enabled")
    return 0


def cmd_doctor(args) -> int:
    cfg = Config.load(args.config)
    print(f"config: {cfg.path}")
    print(f"program: {cfg.get('program')}")
    try:
        app = App(cfg)
    except Exception as e:  # noqa: BLE001
        print(f"FAIL creating backend: {e}")
        return 1
    print(f"library: {app.library.stats()}")
    ok = False
    for _ in range(int(args.wait * 4)):
        if app.backend.connected():
            ok = True
            break
        time.sleep(0.25)
    print(f"program connection: {'OK' if ok else 'NOT CONNECTED'}")
    if ok:
        print(app.backend.status().text())
    from . import analysis
    print(f"analysis (librosa): {'available' if analysis.available() else 'not installed'}")
    return 0 if ok else 2


def cmd_analyze(args) -> int:
    from . import analysis

    app = App(Config.load(args.config), connect=False)
    paths = [t.path for t in app.library.tracks]
    if args.limit:
        paths = paths[: args.limit]

    def prog(done, total, el):
        print(f"\r{done}/{total} ({el:.0f}s)", end="", flush=True)

    n, errs = analysis.analyze_many(paths, app.cache, workers=args.workers, skip_done=not args.force, progress=prog)
    print(f"\nanalyzed {n}, errors {len(errs)}")
    for e in errs[:20]:
        print("  " + e)
    return 0


def cmd_serve(args) -> int:
    from .server import serve, serve_attached

    if args.attach:
        serve_attached(args.attach)
        return 0

    app = App(Config.load(args.config))
    serve(app, web_port=args.web)
    return 0


def cmd_web(args) -> int:
    from .tools import DJTools
    from .web import start_web

    app = App(Config.load(args.config))
    port = args.port or int(app.config.get("web.port", 8765))
    print(f"mcp-dj chat: http://127.0.0.1:{port}")
    start_web(app, DJTools(app), port)
    return 0


def cmd_setup(args) -> int:
    from .setup_wizard import main as wizard
    return wizard(yes=args.yes, config=args.config)


def cmd_config(args) -> int:
    cfg = Config.load(args.config)
    print(cfg.path)
    print(f"data folder: {data_dir()}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mcp-dj", description="MCP server and AI chat for DJ software")
    ap.add_argument("--config", help="path to config.toml (default: in the data folder)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the MCP server on stdio (for any MCP app: Claude, Cursor, VS Code, Gemini CLI, ...)")
    s.add_argument("--web", type=int, nargs="?", const=8765, help="also open the chat panel on this port")
    s.add_argument("--attach", metavar="URL", nargs="?", const="http://127.0.0.1:8765",
                   help="use an mcp-dj that is already running with `mcp-dj web`, so the music survives closing the AI app")
    s.set_defaults(fn=cmd_serve)
    w = sub.add_parser("web", help="run the chat panel alone")
    w.add_argument("--port", type=int)
    w.set_defaults(fn=cmd_web)
    a = sub.add_parser("analyze", help="analyze the library with librosa")
    a.add_argument("--limit", type=int)
    a.add_argument("--workers", type=int)
    a.add_argument("--force", action="store_true")
    a.set_defaults(fn=cmd_analyze)
    d = sub.add_parser("doctor", help="check the connection to the DJ program")
    d.add_argument("--wait", type=float, default=5)
    d.set_defaults(fn=cmd_doctor)
    i = sub.add_parser("install-mapping", help="copy the MCP Bridge mapping into Mixxx's controllers folder")
    i.add_argument("--dest")
    i.set_defaults(fn=cmd_install_mapping)
    st = sub.add_parser("setup", help="guided setup: program, Mixxx mapping / VirtualDJ plugin, AI apps")
    st.add_argument("--yes", "-y", action="store_true", help="accept every step")
    st.set_defaults(fn=cmd_setup)
    c = sub.add_parser("config", help="show where the config file is")
    c.set_defaults(fn=cmd_config)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
