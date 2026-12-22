"""VirtualDJ backend over HTTP + VDJScript.

Two plugins speak this protocol:
  * our free "MCP Bridge" plugin (vdj_plugin/, installed by `mcp-dj setup`), loaded as a
    master sound effect; no license needed for the plugin itself
  * VirtualDJ's official "Network Control" plugin (VirtualDJ 2023+, needs a Pro license)
Both expose:
    GET/POST http://127.0.0.1:<port>/execute?script=<VDJScript>   -> "true"/"false"
    GET/POST http://127.0.0.1:<port>/query?script=<VDJScript>     -> value as text
with an optional password sent as "Authorization: Bearer <token>".

Everything else is plain VDJScript, so VirtualDJ's own features (real-time stems,
its effects by name, its sampler) are available through dj_raw too.
"""
from __future__ import annotations

import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .. import keys
from ..library import Library, Track
from .base import Backend, DeckState, MixState

TRUE = {"on", "true", "yes", "1"}


def _pct(v: float) -> str:
    return f"{max(0.0, min(1.0, float(v))) * 100:.1f}%"


class VirtualDJBackend(Backend):
    name = "virtualdj"
    features = {"stems", "fx_by_name", "loop_roll", "spinback", "brake"}

    def __init__(self, library: Library, url: str = "http://127.0.0.1:8090", token: str | None = None,
                 num_decks: int = 2, timeout: float = 2.0):
        super().__init__(library, num_decks)
        self.url = url.rstrip("/")
        self.token = token or ""
        self.timeout = timeout
        self._cache: tuple[float, MixState] | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------ http
    def _req(self, endpoint: str, script: str) -> str:
        data = urllib.parse.urlencode({"script": script}).encode()
        req = urllib.request.Request(f"{self.url}/{endpoint}", data=data, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.read().decode("utf-8", "replace").strip()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise PermissionError("VirtualDJ refused the password (token) of the Network Control plugin") from e
            raise

    def execute(self, script: str) -> bool:
        self._cache = None
        return self._req("execute", script).lower() in TRUE

    def query(self, script: str) -> str:
        return self._req("query", script)

    def qf(self, script: str, default: float = 0.0) -> float:
        v = self.query(script).strip().rstrip("%")
        try:
            return float(v)
        except ValueError:
            return 1.0 if v.lower() in TRUE else default

    def qb(self, script: str) -> bool:
        return self.query(script).strip().lower() in TRUE

    def connected(self) -> bool:
        try:
            self.query("get_clock")
            return True
        except Exception:  # noqa: BLE001
            return False

    # ------------------------------------------------ state
    @staticmethod
    def _unit(v: float) -> float:
        """Slider values come back as 0..1 (or 0..100 on some verbs)."""
        return v / 100.0 if v > 1.0 else v

    def _deck(self, n: int) -> DeckState:
        q = lambda s: f"deck {n} {s}"  # noqa: E731
        d = DeckState(deck=n)
        path = self.query(q("get_loaded_song 'filepath'"))
        if not path:
            self.loaded.pop(n, None)
            return d
        d.loaded = True
        d.duration = self.qf(q("get_songlength"))
        d.pos = self.qf(q("get_position")) * d.duration
        d.playing = self.qb(q("play"))
        d.bpm = self.qf(q("get_bpm"))
        d.file_bpm = self.qf(q("get_bpm absolute")) or d.bpm
        d.key = keys.parse(self.query(q("get_key")))
        d.sync = self.qb(q("is_sync"))
        d.volume = self._unit(self.qf(q("level"), 1.0))
        d.eq = (self._unit(self.qf(q("eq_low"), 0.5)), self._unit(self.qf(q("eq_mid"), 0.5)),
                self._unit(self.qf(q("eq_high"), 0.5)))
        d.filter = self._unit(self.qf(q("filter"), 0.5))
        d.loop = self.qb(q("loop"))
        d.loop_size = self.qf(q("get_loop"), 4) or 4
        bp = self.qf(q("get_beatpos"))
        d.beat_phase = bp - int(bp) if bp >= 0 else (bp % 1)
        t = self.loaded.get(n)
        if not t or t.path != path:
            t = self.library.by_path(path)
            if t is None:
                t = Track(id="?", path=path, artist=self.query(q("get_loaded_song 'artist'")),
                          title=self.query(q("get_loaded_song 'title'")), bpm=d.file_bpm,
                          key=d.key, duration=d.duration, source="virtualdj")
            self.loaded[n] = t
        d.track = t
        d.intro = t.intro
        d.outro = t.outro
        d.end_of_track = d.remaining < 20
        return d

    def status(self) -> MixState:
        with self._lock:
            if self._cache and time.monotonic() - self._cache[0] < 0.15:
                return self._cache[1]
            try:
                decks = [self._deck(i + 1) for i in range(self.num_decks)]
                xf = self._unit(self.qf("crossfader", 0.5)) * 2 - 1
                master = self._unit(self.qf("master_volume", 1.0))
                ms = MixState(decks=decks, crossfader=xf, master=master, program="VirtualDJ")
            except (urllib.error.URLError, OSError, PermissionError) as e:
                return MixState(decks=[DeckState(deck=i + 1) for i in range(self.num_decks)],
                                program=f"VirtualDJ ({e})", connected=False)
            self._cache = (time.monotonic(), ms)
            return ms

    # ------------------------------------------------ params & actions
    def set_param(self, deck: int, param: str, value: float) -> None:
        d = f"deck {deck}"
        if param == "volume":
            self.execute(f"{d} level {_pct(value)}")
        elif param == "gain":
            self.execute(f"{d} gain {_pct(value)}")
        elif param in ("eq_low", "eq_mid", "eq_high"):
            self.execute(f"{d} {param} {_pct(value)}")
        elif param == "filter":
            self.execute(f"{d} filter {_pct(value)}")
        elif param == "bpm":
            self.execute(f"{d} pitch {float(value):.2f}bpm")
        elif param == "pitch":
            self.execute(f"{d} key {int(round(value)):+d}")
        elif param == "rate":
            self.execute(f"{d} pitch {100 + 8 * float(value):.2f}%")
        else:
            raise ValueError(f"unknown param {param}")

    def get_param(self, deck: int, param: str) -> float:
        d = f"deck {deck}"
        verb = {"volume": "level", "gain": "gain", "eq_low": "eq_low", "eq_mid": "eq_mid",
                "eq_high": "eq_high", "filter": "filter"}.get(param)
        if verb:
            return self._unit(self.qf(f"{d} {verb}", 0.5))
        if param == "bpm":
            return self.qf(f"{d} get_bpm")
        return 0.0

    def set_crossfader(self, value: float) -> None:
        self.execute(f"crossfader {_pct((float(value) + 1) / 2)}")

    def set_master(self, value: float) -> None:
        self.execute(f"master_volume {_pct(value)}")

    def stem(self, deck: int, stem: str, level: float) -> str:
        """stem: vocal | instru | bass | kick | hihat | melody | rhythm. level 0..1."""
        self.execute(f"deck {deck} stem '{stem}' {_pct(level)}")
        return "ok"

    def action(self, deck: int, action: str, value: float | None = None) -> str:
        d = f"deck {deck}"
        a = action
        simple = {
            "play": "play", "pause": "pause", "toggle": "play_pause", "cue": "stop",
            "sync": "sync", "sync_once": "sync", "leader": "sync", "loop_off": "loop_exit",
            "loop_double": "loop 200%", "loop_halve": "loop 50%", "eject": "unload",
            "intro": "goto_start", "softstart": "play", "unsync": "pitch_reset",
        }
        if a in simple:
            self.execute(f"{d} {simple[a]}")
            if a == "eject":
                self.loaded.pop(deck, None)
        elif a == "stop":
            self.execute(f"{d} pause & {d} goto_start")
        elif a == "keylock":
            self.execute(f"{d} key_lock {'on' if value is None or value else 'off'}")
        elif a == "quantize":
            self.execute(f"{d} quantize_setting {'on' if value is None or value else 'off'}")
        elif a == "seek":
            dur = self.qf(f"{d} get_songlength") or 1
            self.execute(f"{d} goto {100 * float(value or 0) / dur:.4f}%")
        elif a == "seek_pct":
            self.execute(f"{d} goto {100 * float(value or 0):.4f}%")
        elif a == "seek_beats":
            self.execute(f"{d} goto {float(value or 0):+g}")
        elif a == "loop":
            self.execute(f"{d} loop {float(value or 4):g}")
        elif a == "loop_roll":
            self.execute(f"{d} loop_roll {float(value or 1):g}")
        elif a in ("hotcue", "hotcue_set"):
            self.execute(f"{d} hot_cue {int(value or 1)}")
        elif a == "spinback":
            self.execute(f"{d} backspin 4bt")
        elif a == "brake":
            # turntable brake: slow the pitch down quickly, then pause and restore
            def run():
                for p in (85, 70, 55, 40, 28, 18, 10):
                    self.execute(f"{d} pitch {p}%")
                    time.sleep(0.12 * float(value or 1.0))
                self.execute(f"{d} pause & {d} pitch_reset")
            threading.Thread(target=run, daemon=True).start()
        elif a == "pfl":
            self.execute(f"{d} pfl {'on' if value is None or value else 'off'}")
        elif a in ("kill_low", "kill_mid", "kill_high"):
            band = {"kill_low": "eq_low", "kill_mid": "eq_mid", "kill_high": "eq_high"}[a]
            self.execute(f"{d} {band} {'0%' if value is None or value else '50%'}")
        elif a == "nudge":
            self.execute(f"{d} pitch_bend {'+' if (value or 1) > 0 else '-'}3%")
        elif a == "reset":
            self.execute(f"{d} eq_low 50% & {d} eq_mid 50% & {d} eq_high 50% & {d} filter 50% & "
                         f"{d} level 100% & {d} pitch_reset & {d} key 0")
        else:
            raise ValueError(f"unknown action {a}")
        return "ok"

    def load(self, deck: int, track: Track, play: bool = False) -> str:
        d = f"deck {deck}"
        if self.qb(f"{d} play"):
            raise RuntimeError(f"deck {deck} is playing; pause it or use the other deck")
        path = track.path.replace('"', "")
        self.execute(f'{d} load "{path}"')
        for _ in range(40):
            time.sleep(0.1)
            got = self.query(f"{d} get_loaded_song 'filepath'")
            if got and got.lower().replace("\\", "/") == path.lower().replace("\\", "/"):
                break
        else:
            raise RuntimeError(f"VirtualDJ did not load {track.label}")
        self.loaded[deck] = track
        if play:
            self.execute(f"{d} play")
        return f"loaded {track.label} on deck {deck}"

    def fx(self, unit: int, deck: int | None = None, on: bool | None = None,
           mix: float | None = None, meta: float | None = None, effect: str | None = None) -> str:
        d = f"deck {deck} " if deck else ""
        if effect:
            eff = effect.replace('"', "")
            sel = "+1" if eff in ("next", "+") else "-1" if eff in ("prev", "-") else f'"{eff}"'
            self.execute(f"{d}effect_select {unit} {sel}")
        if on is not None:
            self.execute(f"{d}effect_active {unit} {'on' if on else 'off'}")
        if meta is not None:
            self.execute(f"{d}effect_slider {unit} 1 {_pct(meta)}")
        if mix is not None:
            self.execute(f"{d}effect_slider {unit} 2 {_pct(mix)}")
        name = self.query(f"{d}get_effect_name {unit}") or "?"
        active = self.qb(f"{d}effect_active {unit}")
        return f"fx{unit}{' deck ' + str(deck) if deck else ''}: {name} on={int(active)}"

    def raw(self, command: str) -> str:
        """VDJScript. Prefix with '?' to query, e.g. '? deck 1 get_bpm'."""
        c = command.strip()
        if c.startswith("?"):
            return self.query(c[1:].strip())
        return "true" if self.execute(c) else "false"
