"""A tiny fake of VirtualDJ's Network Control plugin, for tests (understands the verbs mcp-dj sends)."""
import re
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeVDJ:
    def __init__(self, songs: dict[str, dict], token: str = "", speed: float = 1.0):
        self.songs = songs            # path -> {"bpm":..,"len":..,"key":..,"artist":..,"title":..}
        self.token = token
        self.speed = speed
        self.decks = {n: self._empty() for n in (1, 2)}
        self.xf = 0.5
        self.master = 1.0
        self.log: list[str] = []
        self.lock = threading.Lock()
        self.t = time.monotonic()

    @staticmethod
    def _empty():
        return {"path": "", "playing": False, "pos": 0.0, "len": 0.0, "bpm": 0.0, "fbpm": 0.0, "key": "",
                "level": 1.0, "gain": 0.5, "eq_low": 0.5, "eq_mid": 0.5, "eq_high": 0.5, "filter": 0.5,
                "loop": False, "loop_size": 4.0, "sync": False, "stems": {}, "fx": {}}

    def _tick(self):
        now = time.monotonic()
        dt = (now - self.t) * self.speed
        self.t = now
        for d in self.decks.values():
            if d["playing"] and d["len"]:
                d["pos"] = min(d["len"], d["pos"] + dt * (d["bpm"] / d["fbpm"] if d["fbpm"] else 1))
                if d["pos"] >= d["len"]:
                    d["playing"] = False

    def run(self, script: str, query: bool) -> str:
        with self.lock:
            self._tick()
            out = "true"
            for part in [p.strip() for p in script.split(" & ")]:
                self.log.append(("Q " if query else "X ") + part)
                out = self._one(part, query)
            return out

    def _one(self, s: str, query: bool) -> str:
        m = re.match(r"deck (\d) (.*)", s)
        n, cmd = (int(m.group(1)), m.group(2)) if m else (1, s)
        d = self.decks[n]
        pct = lambda x: float(x.rstrip("%")) / 100.0  # noqa: E731
        if cmd == "get_clock":
            return "12:00"
        if cmd == "crossfader":
            return f"{self.xf}"
        if cmd.startswith("crossfader "):
            self.xf = pct(cmd.split()[1]); return "true"
        if cmd == "master_volume":
            return f"{self.master}"
        if cmd.startswith("master_volume "):
            self.master = pct(cmd.split()[1]); return "true"
        if cmd.startswith("get_loaded_song"):
            prop = cmd.split("'")[1]
            if not d["path"]:
                return ""
            song = self.songs[d["path"]]
            return {"filepath": d["path"], "artist": song.get("artist", ""), "title": song.get("title", "")}.get(prop, "")
        if cmd == "get_songlength":
            return f"{d['len']}"
        if cmd == "get_position":
            return f"{d['pos'] / d['len'] if d['len'] else 0}"
        if cmd == "play" and query:
            return "on" if d["playing"] else "off"
        if cmd == "get_bpm":
            return f"{d['bpm']}"
        if cmd == "get_bpm absolute":
            return f"{d['fbpm']}"
        if cmd == "get_key":
            return d["key"]
        if cmd == "is_sync":
            return "on" if d["sync"] else "off"
        if cmd in ("level", "gain", "eq_low", "eq_mid", "eq_high", "filter") and query:
            return f"{d[cmd]}"
        if cmd == "loop" and query:
            return "on" if d["loop"] else "off"
        if cmd == "get_loop":
            return f"{d['loop_size']}"
        if cmd == "get_beatpos":
            return f"{d['pos'] * d['fbpm'] / 60 if d['fbpm'] else 0}"
        m = re.match(r'load "(.+)"', cmd)
        if m:
            path = m.group(1)
            song = self.songs.get(path)
            if not song or d["playing"]:
                return "false"
            self.decks[n] = {**self._empty(), "path": path, "len": song["len"], "bpm": song["bpm"],
                             "fbpm": song["bpm"], "key": song["key"]}
            return "true"
        if cmd == "play":
            d["playing"] = bool(d["path"]); return "true"
        if cmd == "pause":
            d["playing"] = False; return "true"
        if cmd == "play_pause":
            d["playing"] = not d["playing"]; return "true"
        if cmd in ("stop", "goto_start"):
            d["pos"] = 0.0; return "true"
        m = re.match(r"goto ([\d.]+)%", cmd)
        if m:
            d["pos"] = float(m.group(1)) / 100 * d["len"]; return "true"
        m = re.match(r"goto ([+-][\d.]+)$", cmd)
        if m:
            d["pos"] = max(0.0, d["pos"] + float(m.group(1)) * 60 / (d["fbpm"] or 120)); return "true"
        m = re.match(r"(level|gain|eq_low|eq_mid|eq_high|filter) ([\d.]+%)", cmd)
        if m:
            d[m.group(1)] = pct(m.group(2)); return "true"
        m = re.match(r"pitch ([\d.]+)bpm", cmd)
        if m:
            d["bpm"] = float(m.group(1)); return "true"
        m = re.match(r"pitch ([\d.]+)%", cmd)
        if m:
            d["bpm"] = d["fbpm"] * float(m.group(1)) / 100; return "true"
        if cmd == "pitch_reset":
            d["bpm"] = d["fbpm"]; d["sync"] = False; return "true"
        if cmd == "sync":
            other = self.decks[2 if n == 1 else 1]
            if other["path"]:
                d["bpm"] = other["bpm"]; d["sync"] = True
            return "true"
        m = re.match(r"loop ([\d.]+)$", cmd)
        if m:
            d["loop"] = True; d["loop_size"] = float(m.group(1)); return "true"
        if cmd == "loop_exit":
            d["loop"] = False; return "true"
        m = re.match(r"stem '(\w+)' ([\d.]+%)", cmd)
        if m:
            d["stems"][m.group(1)] = pct(m.group(2)); return "true"
        m = re.match(r"effect_select (\d) \"?([\w+-]+)\"?", cmd)
        if m:
            d["fx"].setdefault(m.group(1), {})["name"] = m.group(2); return "true"
        m = re.match(r"effect_active (\d)( on| off)?$", cmd)
        if m:
            f = d["fx"].setdefault(m.group(1), {})
            if m.group(2):
                f["on"] = m.group(2).strip() == "on"; return "true"
            return "on" if f.get("on") else "off"
        m = re.match(r"get_effect_name (\d)", cmd)
        if m:
            return d["fx"].get(m.group(1), {}).get("name", "")
        if cmd == "unload":
            self.decks[n] = self._empty(); return "true"
        if re.match(r"(loop_roll|hot_cue|backspin|key|key_lock|quantize_setting|pfl|pitch_bend|effect_slider)\b", cmd) \
                or cmd in ("loop 200%", "loop 50%"):
            return "true"
        return "false"

    def serve(self, port: int = 0):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                form = urllib.parse.parse_qs(self.rfile.read(n).decode())
                if fake.token and self.headers.get("Authorization") != f"Bearer {fake.token}":
                    self.send_response(401); self.end_headers(); return
                script = form.get("script", [""])[0]
                res = fake.run(script, query=self.path.startswith("/query")).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(res))); self.end_headers()
                self.wfile.write(res)

        srv = ThreadingHTTPServer(("127.0.0.1", port), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv
