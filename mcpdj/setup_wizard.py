"""`mcp-dj setup`: checks and configures everything, asking before each change on your PC.

    mcp-dj setup            interactive
    mcp-dj setup --yes      accept every step (for scripts)
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .app import DEFAULT_CONFIG, Config, data_dir

PKG = Path(__file__).resolve().parent
OK, WARN, BAD = "[ok]", "[!!]", "[xx]"


class Wizard:
    def __init__(self, yes: bool = False, config: str | None = None):
        self.yes = yes
        self.config_path = Path(config) if config else Path(os.environ.get("MCPDJ_CONFIG", data_dir() / "config.toml"))
        self.notes: list[str] = []

    # ---------------------------------------------------------- helpers
    def ask(self, question: str, default: bool = True) -> bool:
        if self.yes:
            print(f"{question} -> {'si' if default else 'no'}")
            return default
        hint = "[S/n]" if default else "[s/N]"
        try:
            ans = input(f"{question} {hint} ").strip().lower()
        except EOFError:
            return default
        if not ans:
            return default
        return ans in ("s", "si", "sí", "y", "yes")

    def choose(self, question: str, options: list[str], default: int = 0) -> int:
        if self.yes:
            return default
        print(question)
        for i, o in enumerate(options, 1):
            print(f"  {i}) {o}")
        try:
            ans = input(f"Elige 1-{len(options)} [{default + 1}]: ").strip()
        except EOFError:
            return default
        return int(ans) - 1 if ans.isdigit() and 1 <= int(ans) <= len(options) else default

    def say(self, mark: str, text: str) -> None:
        print(f"{mark} {text}")

    # ---------------------------------------------------------- config file
    def load_raw(self) -> str:
        if self.config_path.exists():
            return self.config_path.read_text(encoding="utf-8")
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        return DEFAULT_CONFIG

    def set_value(self, text: str, section: str | None, key: str, value: str) -> str:
        """Replace `key = ...` inside [section] (or the top level) in the TOML text."""
        lines = text.splitlines()
        cur = None
        for i, line in enumerate(lines):
            s = line.strip()
            if s.startswith("[") and s.endswith("]"):
                cur = s[1:-1]
                continue
            if cur == section and s.split("=")[0].strip() == key:
                comment = ""
                if "#" in line:
                    comment = "   " + line[line.index("#"):]
                lines[i] = f"{key} = {value}{comment}"
                return "\n".join(lines) + "\n"
        # not found: add it
        if section is None:
            return f"{key} = {value}\n" + text
        if f"[{section}]" not in text:
            return text.rstrip() + f"\n\n[{section}]\n{key} = {value}\n"
        out = []
        added = False
        for line in lines:
            out.append(line)
            if line.strip() == f"[{section}]" and not added:
                out.append(f"{key} = {value}")
                added = True
        return "\n".join(out) + "\n"

    # ---------------------------------------------------------- steps
    def check_python(self) -> None:
        v = sys.version_info
        self.say(OK if v >= (3, 11) else BAD, f"Python {v.major}.{v.minor}.{v.micro}")

    def check_midi(self, port: str = "MCP Bridge") -> bool:
        try:
            import mido
            names = mido.get_input_names()
        except Exception as e:  # noqa: BLE001
            self.say(WARN, f"No pude leer los puertos MIDI ({e}). En Windows hace falta python-rtmidi.")
            return False
        if any(port.lower() in n.lower() for n in names):
            self.say(OK, f"Puerto MIDI '{port}' encontrado")
            return True
        self.say(WARN, f"No veo el puerto MIDI '{port}'. Abre loopMIDI y crea un puerto con ese nombre.")
        if os.name == "nt" and self.ask("¿Abro la página de descarga de loopMIDI?", True):
            os.startfile("https://www.tobias-erichsen.de/software/loopmidi.html")  # type: ignore[attr-defined]
        self.notes.append(f"Crea el puerto '{port}' en loopMIDI y vuelve a ejecutar: mcp-dj doctor")
        return False

    @staticmethod
    def mixxx_dir() -> Path | None:
        if os.name == "nt":
            p = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Mixxx"
        elif sys.platform == "darwin":
            p = Path.home() / "Library/Containers/org.mixxx.mixxx/Data/Library/Application Support/Mixxx"
        else:
            p = Path.home() / ".mixxx"
        return p if p.exists() else None

    def setup_mixxx(self) -> bool:
        d = self.mixxx_dir()
        if not d:
            self.say(WARN, "No encontré la carpeta de Mixxx. Instálalo (https://mixxx.org/download/) y ábrelo una vez.")
            return False
        self.say(OK, f"Mixxx: {d}")
        dest = d / "controllers"
        if self.ask(f"¿Copio el mapeo 'MCP Bridge' a {dest}?", True):
            dest.mkdir(parents=True, exist_ok=True)
            for f in ("MCP_Bridge.midi.xml", "MCP_Bridge.js"):
                shutil.copy2(PKG / "mixxx_bridge" / f, dest / f)
            self.say(OK, "Mapeo copiado")
            self.notes.append("En Mixxx: Preferencias > Controladores > MCP Bridge > mapeo 'MCP Bridge' > Habilitado")
        self.check_midi()
        return True

    @staticmethod
    def vdj_dirs() -> list[Path]:
        cands = [Path.home() / "Documents" / "VirtualDJ", Path.home() / "OneDrive" / "Documents" / "VirtualDJ"]
        if os.name == "nt":
            cands.append(Path(os.environ.get("LOCALAPPDATA", Path.home())) / "VirtualDJ")
        return [c for c in cands if c.exists()]

    def setup_virtualdj(self, text: str) -> str:
        dirs = self.vdj_dirs()
        if not dirs:
            self.say(WARN, "No encontré la carpeta de VirtualDJ (Documentos\\VirtualDJ). Ábrelo una vez y repite.")
            return text
        token = secrets.token_urlsafe(12)
        port = 8090
        dll = PKG / "vdj_plugin_bin" / "MCPBridgeVDJ.dll"
        for d in dirs:
            dest = d / "Plugins64" / "SoundEffect"
            if not self.ask(f"¿Instalo el plugin gratuito 'MCP Bridge' en {dest}?", True):
                continue
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dll, dest / "MCPBridgeVDJ.dll")
            (dest / "mcp_bridge_vdj.ini").write_text(f"port={port}\ntoken={token}\n", encoding="utf-8")
            self.say(OK, f"Plugin copiado a {dest}")
        text = self.set_value(text, "virtualdj", "url", f'"http://127.0.0.1:{port}"')
        text = self.set_value(text, "virtualdj", "token", f'"{token}"')
        self.notes.append("En VirtualDJ: en el panel Master, elige 'MCP Bridge' como efecto master y actívalo "
                          "(sin licencia Pro). Con licencia Pro también sirve el plugin 'Network Control' en el puerto 8090.")
        return text

    @staticmethod
    def server_command() -> list[str]:
        exe = shutil.which("mcp-dj")
        if exe:
            return [exe, "serve", "--web"]
        return [sys.executable, "-m", "mcpdj", "serve", "--web"]

    @staticmethod
    def json_clients() -> list[tuple[str, Path]]:
        """MCP apps that keep their servers in a JSON file with an "mcpServers" object."""
        home = Path.home()
        if os.name == "nt":
            claude = Path(os.environ.get("APPDATA", home)) / "Claude" / "claude_desktop_config.json"
        elif sys.platform == "darwin":
            claude = home / "Library/Application Support/Claude/claude_desktop_config.json"
        else:
            claude = home / ".config/Claude/claude_desktop_config.json"
        return [
            ("Claude Desktop", claude),
            ("Cursor", home / ".cursor" / "mcp.json"),
            ("Windsurf", home / ".codeium" / "windsurf" / "mcp_config.json"),
            ("Gemini CLI", home / ".gemini" / "settings.json"),
            ("LM Studio", home / ".lmstudio" / "mcp.json"),
        ]

    def setup_json_clients(self) -> None:
        for name, cfg in self.json_clients():
            self.add_to_json_client(name, cfg, quiet=name != "Claude Desktop")

    def setup_claude_desktop(self) -> None:
        name, cfg = self.json_clients()[0]
        self.add_to_json_client(name, cfg)

    def add_to_json_client(self, name: str, cfg: Path, quiet: bool = False) -> None:
        if not cfg.parent.exists():
            if not quiet:
                self.say(WARN, f"{name} no está instalado (o no se abrió nunca); lo salto.")
            return
        if not self.ask(f"¿Agrego mcp-dj a {name} ({cfg})?", True):
            return
        data = {}
        if cfg.exists():
            try:
                data = json.loads(cfg.read_text(encoding="utf-8") or "{}")
            except json.JSONDecodeError:
                self.say(BAD, "Ese archivo no es JSON válido; no lo toco.")
                return
            shutil.copy2(cfg, cfg.with_suffix(f".backup-{int(time.time())}.json"))
        cmd = self.server_command()
        data.setdefault("mcpServers", {})["mcp-dj"] = {"command": cmd[0], "args": cmd[1:]}
        cfg.write_text(json.dumps(data, indent=2), encoding="utf-8")
        self.say(OK, f"Listo. Reinicia {name} para ver las herramientas dj_*.")

    def setup_claude_code(self) -> None:
        self.setup_cli_client("Claude Code", ["claude", "mcp", "add", "mcp-dj", "--"], always_note=True)

    def setup_cli_clients(self) -> None:
        self.setup_claude_code()
        self.setup_cli_client("Codex CLI", ["codex", "mcp", "add", "mcp-dj", "--"])

    def setup_cli_client(self, name: str, prefix: list[str], always_note: bool = False) -> None:
        line = prefix + self.server_command()
        if shutil.which(prefix[0]) and self.ask(f"¿Agrego mcp-dj a {name}?", True):
            r = subprocess.run(line, capture_output=True, text=True)
            self.say(OK if r.returncode == 0 else WARN, (r.stdout or r.stderr).strip() or "hecho")
        elif always_note:
            self.notes.append(f"Para {name}: " + " ".join(f'"{c}"' if " " in c else c for c in line))

    # ---------------------------------------------------------- run
    def run(self) -> int:
        print("== mcp-dj setup ==")
        self.check_python()
        text = self.load_raw()
        progs = ["Mixxx (gratis)", "VirtualDJ", "Simulador (sin programa, para probar)"]
        pick = self.choose("¿Con qué programa vas a mezclar?", progs, 0)
        program = ["mixxx", "virtualdj", "sim"][pick]
        text = self.set_value(text, None, "program", f'"{program}"')
        if program == "mixxx":
            self.setup_mixxx()
        elif program == "virtualdj":
            text = self.setup_virtualdj(text)
        else:
            music = Path.home() / "Music"
            if music.exists():
                text = self.set_value(text, "library", "folders", json.dumps([str(music)]))
        self.config_path.write_text(text, encoding="utf-8")
        self.say(OK, f"Configuración guardada en {self.config_path}")
        self.setup_json_clients()
        self.setup_cli_clients()
        cmd = self.server_command()
        self.notes.append("Para otra app con MCP (VS Code, Zed, Continue, ...): agrega un servidor stdio con el "
                          "comando " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
        try:
            from . import analysis
            self.say(OK if analysis.available() else WARN,
                     "Análisis con librosa " + ("disponible" if analysis.available() else 'no instalado (pip install "mcp-dj[analysis]")'))
        except Exception:  # noqa: BLE001
            pass
        print("\nPendiente:" if self.notes else "\nTodo listo.")
        for n in self.notes:
            print(" - " + n)
        print("\nPrueba la conexión con:  mcp-dj doctor     ·  Panel con chat:  mcp-dj web")
        return 0


def main(yes: bool = False, config: str | None = None) -> int:
    return Wizard(yes=yes, config=config).run()


def check_config(path: str) -> bool:  # used by tests
    try:
        Config.load(path)
        return True
    except Exception:  # noqa: BLE001
        return False
