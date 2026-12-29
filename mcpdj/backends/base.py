"""Common interface every DJ program backend implements (Mixxx, VirtualDJ, simulator)."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from .. import keys
from ..library import Library, Track, fmt_time

# Normalized deck parameters. Value ranges:
#   volume, gain(0..1 knob, 0.5 = unity in VDJ / 1.0 in Mixxx is handled per backend)
#   eq_low/eq_mid/eq_high, filter: 0..1 knob position, 0.5 = neutral
#   filter < 0.5 low-pass, > 0.5 high-pass
DECK_PARAMS = (
    "volume", "gain", "eq_low", "eq_mid", "eq_high", "filter", "bpm", "pitch", "rate",
)
DECK_ACTIONS = (
    "play", "pause", "toggle", "stop", "cue", "sync", "unsync", "sync_once", "leader",
    "keylock", "quantize", "seek", "seek_pct", "seek_beats", "loop", "loop_off", "loop_double", "loop_halve",
    "loop_roll", "hotcue", "hotcue_set", "brake", "spinback", "softstart", "eject", "pfl",
    "kill_low", "kill_mid", "kill_high", "nudge", "intro", "reset",
)


@dataclass
class DeckState:
    deck: int
    loaded: bool = False
    playing: bool = False
    pos: float = 0.0           # seconds
    duration: float = 0.0
    bpm: float = 0.0           # current (after tempo change)
    file_bpm: float = 0.0
    key: str | None = None     # current key, Camelot
    sync: bool = False
    leader: bool = False
    volume: float = 1.0
    gain: float = 0.5
    eq: tuple[float, float, float] = (0.5, 0.5, 0.5)
    filter: float = 0.5
    loop: bool = False
    loop_size: float = 4.0
    beat_phase: float = 0.0    # 0..1 position inside the current beat
    vu: float = 0.0
    intro: tuple[float, float] | None = None
    outro: tuple[float, float] | None = None
    end_of_track: bool = False
    track: Track | None = None
    stems: dict[str, float] = field(default_factory=dict)

    @property
    def remaining(self) -> float:
        return max(0.0, self.duration - self.pos)

    @property
    def spb(self) -> float:
        return 60.0 / self.bpm if self.bpm > 0 else 0.5

    def line(self) -> str:
        n = "ABCD"[self.deck - 1] if self.deck <= 4 else str(self.deck)
        if not self.loaded:
            return f"{n}: empty"
        st = "PLAY" if self.playing else "stop"
        name = self.track.label if self.track else "?"
        extra = []
        if self.sync:
            extra.append("sync" + ("*" if self.leader else ""))
        if self.loop:
            extra.append(f"loop{self.loop_size:g}")
        if any(abs(e - 0.5) > 0.02 for e in self.eq):
            extra.append("eq" + "/".join(f"{e:.2f}" for e in self.eq))
        if abs(self.filter - 0.5) > 0.02:
            extra.append(f"flt{self.filter:.2f}")
        if self.volume < 0.99:
            extra.append(f"vol{self.volume:.2f}")
        k = self.key or "?"
        return (f"{n}: {st} {name} | {self.bpm:.1f}bpm {k} | {fmt_time(self.pos)}/{fmt_time(self.duration)}"
                f" (-{fmt_time(self.remaining)})" + (" | " + " ".join(extra) if extra else ""))


@dataclass
class MixState:
    decks: list[DeckState]
    crossfader: float = 0.0    # -1 (left) .. 1 (right)
    master: float = 0.5
    program: str = ""
    connected: bool = True

    def text(self) -> str:
        head = f"{self.program} xf{self.crossfader:+.2f}" + ("" if self.connected else " DISCONNECTED")
        return "\n".join([head] + [d.line() for d in self.decks])


class Backend:
    """Base class. Subclasses implement the _primitives; helpers are shared."""

    name = "base"
    features: set[str] = set()     # e.g. {"stems", "fx_by_name", "native_ramp"}
    time_scale = 1.0               # >1 when a simulator runs faster than real time
    mixing = False                 # True while a transition plan runs

    def __init__(self, library: Library, num_decks: int = 2):
        self.library = library
        self.num_decks = num_decks
        self.loaded: dict[int, Track] = {}
        self._ramp_threads: dict[str, threading.Event] = {}

    # ---- required primitives
    def status(self) -> MixState:
        raise NotImplementedError

    def set_param(self, deck: int, param: str, value: float) -> None:
        raise NotImplementedError

    def action(self, deck: int, action: str, value: float | None = None) -> str:
        raise NotImplementedError

    def set_crossfader(self, value: float) -> None:
        raise NotImplementedError

    def set_master(self, value: float) -> None:
        raise NotImplementedError

    def load(self, deck: int, track: Track, play: bool = False) -> str:
        raise NotImplementedError

    def fx(self, unit: int, deck: int | None = None, on: bool | None = None,
           mix: float | None = None, meta: float | None = None, effect: str | None = None) -> str:
        raise NotImplementedError

    def raw(self, command: str) -> str:
        raise NotImplementedError

    def connected(self) -> bool:
        return True

    def prepare_style(self, style: str) -> None:
        """Called well before a transition, for anything slow the style needs (e.g. loading an effect)."""

    # ---- optional, default python-side implementations
    def get_param(self, deck: int, param: str) -> float:
        d = self.status().decks[deck - 1]
        return {
            "volume": d.volume, "gain": d.gain, "eq_low": d.eq[0], "eq_mid": d.eq[1],
            "eq_high": d.eq[2], "filter": d.filter, "bpm": d.bpm,
        }.get(param, 0.0)

    def ramp(self, deck: int, param: str, target: float, seconds: float) -> None:
        """Smoothly move a parameter. deck=0 means the crossfader."""
        key = f"{deck}:{param}"
        old = self._ramp_threads.pop(key, None)
        if old:
            old.set()
        stop = threading.Event()
        self._ramp_threads[key] = stop
        start = self.status().crossfader if deck == 0 else self.get_param(deck, param)

        def run():
            steps = max(1, int(seconds / 0.03))
            for i in range(1, steps + 1):
                if stop.is_set():
                    return
                t = i / steps
                s = t * t * (3 - 2 * t)
                v = start + (target - start) * s
                if deck == 0:
                    self.set_crossfader(v)
                else:
                    self.set_param(deck, param, v)
                time.sleep(seconds / steps)
            self._ramp_threads.pop(key, None)

        threading.Thread(target=run, daemon=True).start()

    def identify(self, d: DeckState) -> Track | None:
        """Best guess of which library track a deck holds."""
        t = self.loaded.get(d.deck)
        if t and (not d.duration or not t.duration or abs(t.duration - d.duration) < 1.0):
            return t
        if not d.loaded or not d.duration:
            return None
        cands = [x for x in self.library.tracks if x.duration and abs(x.duration - d.duration) < 0.06]
        if d.file_bpm and len(cands) > 1:
            cands = [x for x in cands if not x.bpm or abs(x.bpm - d.file_bpm) < 0.6] or cands
        if len(cands) == 1:
            self.loaded[d.deck] = cands[0]
            return cands[0]
        return None


def camelot_from_any(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return keys.from_mixxx_id(v)
    return keys.parse(str(v))
