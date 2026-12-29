"""Mixxx backend: talks to mixxx_bridge/MCP_Bridge.js through a virtual MIDI port.

Mixxx has no API to load a file by path from a controller script, so loading
uses Mixxx's own search box (Ctrl+F, `location:"file name"`) and then the
[ChannelN],LoadSelectedTrack control. The keystrokes go to the Mixxx window
only for a moment.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .. import keys
from ..library import Library, Track
from ..transport import BridgeClient, Transport
from .base import Backend, DeckState, MixState

MIXER = "[Master]"
# "Mixxx" when idle, but "Artist - Title | Mixxx" while a song plays
TITLE = r"^Mixxx|\| Mixxx$"


def ch(deck: int) -> str:
    return f"[Channel{deck}]"


def eq_group(deck: int) -> str:
    return f"[EqualizerRack1_[Channel{deck}]_Effect1]"


def qfx_group(deck: int) -> str:
    return f"[QuickEffectRack1_[Channel{deck}]]"


def fx_unit(unit: int) -> str:
    return f"[EffectRack1_EffectUnit{unit}]"


LOOP_SIZES = [0.03125, 0.0625, 0.125, 0.25, 0.5, 1, 2, 4, 8, 16, 32, 64, 128, 256, 512]


def loop_size(beats: float) -> str:
    b = min(LOOP_SIZES, key=lambda x: abs(x - beats))
    return f"{b:g}"


# ------------------------------------------------------------------ search-box loaders

class SearchLoader:
    """Types a search into Mixxx's library search box."""

    # Set by the backend: puts the cursor in the search box and raises if it can't. Typing anywhere
    # else would press Mixxx's keyboard shortcuts and move faders in the middle of a party.
    focus_box = None

    def type_search(self, text: str) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def clear_search(self) -> None:
        pass


class XdotoolLoader(SearchLoader):
    """Linux/X11 (verified with Mixxx 2.4 under Xvfb)."""

    def __init__(self, display: str | None = None):
        if not shutil.which("xdotool"):
            raise RuntimeError("xdotool not installed")
        self.env = {**os.environ}
        if display:
            self.env["DISPLAY"] = display

    def _x(self, *args: str) -> str:
        try:
            return subprocess.run(["xdotool", *args], env=self.env, capture_output=True, text=True, timeout=3).stdout
        except subprocess.TimeoutExpired:
            return ""

    def _focus(self) -> None:
        # Mixxx also has hidden helper windows with the same name: waiting for one of those blocks ~15 s
        wins = self._x("search", "--onlyvisible", "--name", TITLE).split()
        if not wins:
            raise RuntimeError("Mixxx window not found")
        if self._x("getactivewindow").strip() not in wins:
            self._x("windowactivate", "--sync", wins[-1])

    def type_search(self, text: str) -> None:
        self._focus()
        self._box()
        self._x("key", "--clearmodifiers", "ctrl+a")
        self._x("type", "--delay", "4", text)
        time.sleep(0.6)  # Mixxx filters after a short debounce
        self._x("key", "Return")
        time.sleep(0.3)

    def _box(self) -> None:
        if self.focus_box:
            self.focus_box()
        else:
            self._x("key", "--clearmodifiers", "ctrl+f")
            time.sleep(0.15)

    def clear_search(self) -> None:
        self._box()
        self._x("key", "--clearmodifiers", "ctrl+a")
        self._x("key", "BackSpace")
        self._x("key", "Escape")


class WindowsLoader(SearchLoader):
    """Windows: SendInput with Unicode key events (written for Windows, not run in CI)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.ct = ctypes
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.wt = wintypes

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        self.KEYBDINPUT, self.INPUT = KEYBDINPUT, INPUT

    def _send(self, vk: int = 0, scan: int = 0, flags: int = 0) -> None:
        inp = self.INPUT(type=1)
        inp.u.ki = self.KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
        self.user32.SendInput(1, self.ct.byref(inp), self.ct.sizeof(self.INPUT))

    def _key(self, vk: int) -> None:
        self._send(vk=vk)
        self._send(vk=vk, flags=2)

    def _combo(self, mod: int, vk: int) -> None:
        self._send(vk=mod)
        self._key(vk)
        self._send(vk=mod, flags=2)

    def _focus(self) -> None:
        found = []
        EnumWindowsProc = self.ct.WINFUNCTYPE(self.ct.c_bool, self.wt.HWND, self.wt.LPARAM)

        def cb(hwnd, _):
            n = self.user32.GetWindowTextLengthW(hwnd)
            if n and self.user32.IsWindowVisible(hwnd):
                buf = self.ct.create_unicode_buffer(n + 1)
                self.user32.GetWindowTextW(hwnd, buf, n + 1)
                if re.search(TITLE, buf.value):
                    found.append(hwnd)
            return True

        self.user32.EnumWindows(EnumWindowsProc(cb), 0)
        if not found:
            raise RuntimeError("Mixxx window not found")
        hwnd = found[0]
        # Alt tap lets SetForegroundWindow succeed from a background process
        self._send(vk=0x12)
        self._send(vk=0x12, flags=2)
        self.user32.ShowWindow(hwnd, 9)
        self.user32.SetForegroundWindow(hwnd)
        time.sleep(0.15)

    def type_search(self, text: str) -> None:
        VK_CONTROL, VK_RETURN = 0x11, 0x0D
        self._focus()
        self._box()
        self._combo(VK_CONTROL, ord("A"))
        for chx in text:
            self._send(scan=ord(chx), flags=4)          # KEYEVENTF_UNICODE
            self._send(scan=ord(chx), flags=4 | 2)
        time.sleep(0.6)
        self._key(VK_RETURN)
        time.sleep(0.3)

    def _box(self) -> None:
        if self.focus_box:
            self.focus_box()
        else:
            self._combo(0x11, ord("F"))
            time.sleep(0.15)

    def clear_search(self) -> None:
        self._box()
        self._combo(0x11, ord("A"))
        self._key(0x08)
        self._key(0x1B)


def default_loader(display: str | None = None) -> SearchLoader | None:
    try:
        if sys.platform == "win32":
            return WindowsLoader()
        if shutil.which("xdotool"):
            return XdotoolLoader(display)
    except Exception:  # noqa: BLE001
        return None
    return None


# ------------------------------------------------------------------ backend

class MixxxBackend(Backend):
    name = "mixxx"
    features = {"native_ramp", "brake", "spinback", "loop_roll", "quick_filter"}

    def __init__(self, library: Library, transport: Transport, num_decks: int = 2,
                 loader: SearchLoader | None = None, fx_echo_unit: int = 1):
        super().__init__(library, num_decks)
        self.client = BridgeClient(transport)
        self.loader = loader
        self.fx_echo_unit = fx_echo_unit
        if loader is not None:
            loader.focus_box = self.focus_search_box
        self._last_status: MixState | None = None

    # ---- low level
    def call(self, *args) -> str:
        return self.client.call(*args)

    def get(self, group: str, key: str) -> float:
        return float(self.call("g", group, key))

    def setv(self, group: str, key: str, value: float) -> None:
        self.call("s", group, key, _num(value))

    def setp(self, group: str, key: str, value: float) -> None:
        self.call("p", group, key, _num(value))

    def press(self, group: str, key: str) -> None:
        self.call("s", group, key, 1, group, key, 0)

    def connected(self) -> bool:
        try:
            self.call("ping")
            return True
        except Exception:  # noqa: BLE001
            return False

    # ---- state
    def status(self) -> MixState:
        try:
            raw = json.loads(self.call("st", self.num_decks))
        except (TimeoutError, ConnectionError) as e:
            ms = MixState(decks=[DeckState(deck=i + 1) for i in range(self.num_decks)],
                          program="Mixxx", connected=False)
            ms.program = f"Mixxx ({e})"
            return ms
        decks = []
        for r in raw["decks"]:
            d = DeckState(deck=r["d"], loaded=bool(r.get("ld")))
            if d.loaded:
                d.playing = bool(r["pl"])
                d.duration = float(r["dur"])
                d.pos = float(r["pos"]) * d.duration
                d.bpm = float(r["bpm"])
                d.file_bpm = float(r["fbpm"])
                d.key = keys.from_mixxx_id(r.get("key"))
                d.sync = bool(r["sync"])
                d.leader = bool(r.get("lead"))
                d.volume = float(r["vol"])
                d.gain = float(r["gain"])
                d.eq = tuple(r["eq"])  # type: ignore[assignment]
                d.filter = float(r["flt"])
                d.loop = bool(r["loop"])
                d.loop_size = float(r["lsz"])
                d.beat_phase = float(r["bd"])
                d.vu = float(r["vu"])
                i0, i1 = r["intro"]
                o0, o1 = r["outro"]
                d.intro = (max(0, i0), i1) if i0 >= 0 or i1 >= 0 else None
                d.outro = (o0, o1 if o1 >= 0 else d.duration) if o0 >= 0 else None
                d.end_of_track = bool(r["eot"])
                d.track = self.identify(d)
            else:
                self.loaded.pop(d.deck, None)
            decks.append(d)
        ms = MixState(decks=decks, crossfader=float(raw["xf"]), master=float(raw["mg"]), program="Mixxx")
        self._last_status = ms
        return ms

    # ---- params
    def set_param(self, deck: int, param: str, value: float) -> None:
        g = ch(deck)
        if param == "volume":
            self.setp(g, "volume", value)
        elif param == "gain":
            self.setp(g, "pregain", value)
        elif param in ("eq_low", "eq_mid", "eq_high"):
            idx = {"eq_low": 1, "eq_mid": 2, "eq_high": 3}[param]
            self.setp(eq_group(deck), f"parameter{idx}", value)
        elif param == "filter":
            self.setp(qfx_group(deck), "super1", value)
        elif param == "bpm":
            self.setv(g, "bpm", value)
        elif param == "pitch":
            self.setv(g, "pitch", value)          # semitones
        elif param == "rate":
            self.setv(g, "rate", value)           # -1..1 of the rate range
        else:
            raise ValueError(f"unknown param {param}")

    def ramp(self, deck: int, param: str, target: float, seconds: float) -> None:
        ms = max(20, int(seconds * 1000))
        if deck == 0:
            self.call("r", MIXER, "crossfader", _num(target), ms, 0)
            return
        group, key, use_param = {
            "volume": (ch(deck), "volume", 1),
            "gain": (ch(deck), "pregain", 1),
            "eq_low": (eq_group(deck), "parameter1", 1),
            "eq_mid": (eq_group(deck), "parameter2", 1),
            "eq_high": (eq_group(deck), "parameter3", 1),
            "filter": (qfx_group(deck), "super1", 1),
            "bpm": (ch(deck), "bpm", 0),
            "pitch": (ch(deck), "pitch", 0),
        }[param]
        self.call("r", group, key, _num(target), ms, use_param)

    def set_crossfader(self, value: float) -> None:
        self.setv(MIXER, "crossfader", max(-1.0, min(1.0, value)))

    def set_master(self, value: float) -> None:
        self.setp(MIXER, "gain", value)

    # ---- actions
    def action(self, deck: int, action: str, value: float | None = None) -> str:
        g = ch(deck)
        a = action
        if a == "play":
            self.setv(g, "play", 1)
        elif a in ("pause", "stop"):
            self.setv(g, "play", 0)
            if a == "stop":
                self.setv(g, "playposition", 0)
        elif a == "toggle":
            self.call("t", g, "play")
        elif a == "cue":
            self.press(g, "cue_gotoandstop")
        elif a == "sync":
            self.setv(g, "sync_enabled", 1)
        elif a == "unsync":
            self.setv(g, "sync_enabled", 0)
        elif a == "sync_once":
            self.press(g, "beatsync")
        elif a == "leader":
            self.setv(g, "sync_leader", 1)
        elif a == "keylock":
            self.setv(g, "keylock", 1 if value is None else value)
        elif a == "quantize":
            self.setv(g, "quantize", 1 if value is None else value)
        elif a == "seek":          # seconds
            dur = self.get(g, "duration") or 1
            self.setv(g, "playposition", max(0.0, float(value or 0)) / dur)
        elif a == "seek_pct":      # 0..1
            self.setv(g, "playposition", float(value or 0))
        elif a == "seek_beats":
            self.setv(g, "beatjump", float(value or 0))
        elif a == "loop":
            self.press(g, f"beatloop_{loop_size(value or 4)}_activate")
        elif a == "loop_roll":
            # roll: hold until loop_off/next call
            self.setv(g, f"beatlooproll_{loop_size(value or 1)}_activate", 1)
        elif a == "loop_off":
            for s in ("0.0625", "0.125", "0.25", "0.5", "1", "2"):
                self.call("s", g, f"beatlooproll_{s}_activate", 0)
            if self.get(g, "loop_enabled"):
                self.press(g, "reloop_toggle")
        elif a == "loop_double":
            self.press(g, "loop_double")
        elif a == "loop_halve":
            self.press(g, "loop_halve")
        elif a == "hotcue":
            n = int(value or 1)
            self.press(g, f"hotcue_{n}_activate")
        elif a == "hotcue_set":
            self.press(g, f"hotcue_{int(value or 1)}_set")
        elif a == "intro":
            self.press(g, "intro_start_activate")
        elif a == "brake":
            self.call("brake", deck, 1, _num(value or 1.0))
        elif a == "spinback":
            self.call("spin", deck, 1)
        elif a == "softstart":
            self.call("soft", deck, 1)
        elif a == "eject":
            self.press(g, "eject")
            self.loaded.pop(deck, None)
        elif a == "pfl":
            self.setv(g, "pfl", 1 if value is None else value)
        elif a in ("kill_low", "kill_mid", "kill_high"):
            idx = {"kill_low": 1, "kill_mid": 2, "kill_high": 3}[a]
            self.setv(eq_group(deck), f"button_parameter{idx}", 1 if value is None else value)
        elif a == "nudge":
            key = "rate_temp_up" if (value or 1) > 0 else "rate_temp_down"
            self.setv(g, key, 1)
            self.call("seq", 150, "s", g, key, 0)  # release inside Mixxx
        elif a == "reset":
            self.call("p", eq_group(deck), "parameter1", 0.5, eq_group(deck), "parameter2", 0.5,
                      eq_group(deck), "parameter3", 0.5, qfx_group(deck), "super1", 0.5, g, "volume", 1)
            self.call("s", g, "rate", 0, g, "pitch", 0, eq_group(deck), "button_parameter1", 0,
                      eq_group(deck), "button_parameter2", 0, eq_group(deck), "button_parameter3", 0)
        else:
            raise ValueError(f"unknown action {a}")
        return "ok"

    # ---- loading
    def focus_search_box(self) -> None:
        for _ in range(20):
            self.setv("[Library]", "focused_widget", 1)
            # twice in a row: while Mixxx is still drawing its window the focus comes and goes
            seen = []
            for _ in range(2):
                time.sleep(0.08)
                seen.append(self.get("[Library]", "focused_widget"))
            if seen == [1, 1]:
                return
            time.sleep(0.1)
        raise RuntimeError("Mixxx's search box did not take the keyboard (is a dialog open, or another window in front?)")

    @staticmethod
    def search_text(track: Track) -> str:
        """Mixxx search for one file. Uses only the longest plain-ASCII piece of the file name,
        because typing accents through the keyboard is unreliable on some systems."""
        name = Path(track.path).name
        pieces = [p.strip() for p in re.split(r'[^\x20-\x7e]|"', name) if p.strip()]
        piece = max(pieces, key=len) if pieces else name
        return f'location:"{piece}"'

    def _matches(self, deck: int, track: Track) -> bool | None:
        """True/False when the deck clearly does/doesn't hold `track`, None while unknown."""
        g = ch(deck)
        vals = self.call("g", g, "duration", g, "file_bpm", g, "file_key").split(",")
        dur, fbpm, fkey = float(vals[0]), float(vals[1]), float(vals[2])
        if dur <= 0:
            return None
        if track.duration and abs(dur - track.duration) > 1.0:
            return False
        if track.bpm and fbpm > 0 and abs(fbpm - track.bpm) / track.bpm > 0.03 \
                and abs(fbpm * 2 - track.bpm) / track.bpm > 0.03 and abs(fbpm / 2 - track.bpm) / track.bpm > 0.03:
            return False
        k = keys.from_mixxx_id(fkey) if fkey else None
        if track.key and k and track.analyzed.startswith("mixxx") and k != track.key:
            return False
        if fbpm <= 0 and track.bpm:
            return None  # Mixxx still analyzing
        return True

    def load(self, deck: int, track: Track, play: bool = False) -> str:
        if self.loader is None:
            raise RuntimeError("no way to drive Mixxx's search box on this system; load the track by hand")
        g = ch(deck)
        if self.get(g, "play"):
            raise RuntimeError(f"deck {deck} is playing; Mixxx won't replace a playing track. Pause it or use the other deck")
        if self.get(g, "track_loaded"):
            self.press(g, "eject")  # so we can see the new track arrive
            for _ in range(20):
                time.sleep(0.05)
                if not self.get(g, "track_loaded"):
                    break
        # start clean: Mixxx keeps sync/tempo of the previous track on the deck
        self.call("s", g, "sync_enabled", 0, g, "rate", 0)
        def ask() -> None:
            self.loader.type_search(self.search_text(track))
            self.press(g, "LoadSelectedTrackAndPlay" if play else "LoadSelectedTrack")

        ask()
        again = time.time() + 2.5      # nothing arrived by then: the search missed, ask once more
        verdict = None
        t0 = time.time()
        while time.time() - t0 < 6:
            time.sleep(0.15)
            try:
                if not self.get(g, "track_loaded"):
                    if again and time.time() > again:
                        again = 0
                        ask()
                    continue
                verdict = self._matches(deck, track)
            except Exception:  # noqa: BLE001
                continue
            if verdict is not None:
                break
        try:
            self.loader.clear_search()
        except Exception:  # noqa: BLE001
            pass
        if verdict is False:
            self.loaded.pop(deck, None)
            raise RuntimeError(f"Mixxx loaded a different track than {track.label} (search matched another file)")
        if not self.get(g, "track_loaded"):
            raise RuntimeError(f"Mixxx did not load {track.label}")
        self.loaded[deck] = track
        if verdict is None:
            return f"loaded {track.label} on deck {deck} (not confirmed yet)"
        return f"loaded {track.label} on deck {deck}"

    # ---- effects
    def prepare_style(self, style: str) -> None:
        if style == "echo_out":
            self.ensure_echo()

    def ensure_echo(self) -> bool:
        """Mixxx starts with empty effect units, and then echo_out has no echo at all. If the unit is
        empty, load Echo in it. Scripts can't read effect names, but Echo is the only built-in effect
        with 4 knobs, 2 switches, a half-beat delay and feedback. What the user loaded is left alone."""
        unit = self.fx_echo_unit
        slot = f"[EffectRack1_EffectUnit{unit}_Effect1]"
        if self.get(slot, "loaded_effect"):
            if self.call("g", slot, "num_parameters", slot, "num_button_parameters") == "4,2":
                self._open_echo(slot)
            return True
        # a unit is routed to a deck by default: turn that off or the echo would always sound
        self.call("s", fx_unit(unit), "group_[Channel1]_enable", 0, fx_unit(unit), "group_[Channel2]_enable", 0)
        for i in range(1, int(self.get("[Master]", "num_effectsavailable")) + 1):
            self.setv(slot, "loaded_effect", i)
            time.sleep(0.05)
            vals = self.call("g", slot, "num_parameters", slot, "num_button_parameters",
                             slot, "parameter1", slot, "parameter2").split(",")
            knobs, switches, delay, feedback = (float(v) for v in vals)
            if (knobs, switches, delay) == (4, 2, 0.5) and 0.5 < feedback < 0.9:
                self._open_echo(slot)
                return True
        self.setv(slot, "loaded_effect", 0)
        return False

    def _open_echo(self, slot: str) -> None:
        """Echo loads with its send knob closed (silent), and in dry/wet mode it would also turn the song down."""
        u = fx_unit(self.fx_echo_unit)
        self.call("s", slot, "enabled", 1, slot, "parameter4", 1, u, "enabled", 1, u, "mix_mode", 1)

    def fx(self, unit: int, deck: int | None = None, on: bool | None = None,
           mix: float | None = None, meta: float | None = None, effect: str | None = None) -> str:
        u = fx_unit(unit)
        if effect:
            # Mixxx chain presets are picked by index; step through them
            step = 1 if effect in ("next", "+") else -1 if effect in ("prev", "-") else None
            if step is None:
                raise ValueError("Mixxx effect choice: use effect='next' or 'prev' (or set it in Mixxx)")
            self.setv(u, "chain_preset_selector", step)
        if deck is not None:
            self.setv(u, f"group_[Channel{deck}]_enable", 1 if on is None or on else 0)
        if on is not None and deck is None:
            self.setv(u, "enabled", 1 if on else 0)
        if mix is not None:
            self.setp(u, "mix", mix)
        if meta is not None:
            self.setp(u, "super1", meta)
        vals = self.call("g", u, "enabled", u, "mix", u, "super1", u, "loaded_chain_preset",
                         u, "group_[Channel1]_enable", u, "group_[Channel2]_enable")
        e, m, s, p, d1, d2 = (float(x) for x in vals.split(","))
        preset = f" preset#{int(p)}" if p >= 0 else ""
        return f"fx{unit}: on={int(e)} mix={m:.2f} meta={s:.2f}{preset} decks A={int(d1)} B={int(d2)}"

    def raw(self, command: str) -> str:
        """'get [Channel1] bpm' | 'set [Channel1] rate 0.1' | 'param [Master] crossfader 0.5'."""
        parts = command.split()
        if len(parts) < 3:
            raise ValueError("usage: get|set|param <group> <key> [value]")
        op, group, key = parts[0].lower(), parts[1], parts[2]
        if op == "get":
            return self.call("g", group, key)
        if op == "set":
            return self.call("s", group, key, parts[3])
        if op == "param":
            return self.call("p", group, key, parts[3])
        raise ValueError("op must be get, set or param")


def _num(v: float) -> str:
    return f"{float(v):.8g}"
