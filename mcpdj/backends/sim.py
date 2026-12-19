"""Simulated DJ program: lets you try the MCP, the automix and the chat with no DJ software.

Decks advance in real time (or faster with `speed`), tempo/sync/EQ/filter/loops are
modelled roughly. No audio is produced.
"""
from __future__ import annotations

import threading
import time

from ..library import Library, Track
from .base import Backend, DeckState, MixState


class SimBackend(Backend):
    name = "sim"
    features = {"brake", "spinback", "loop_roll", "quick_filter", "stems"}

    def __init__(self, library: Library, num_decks: int = 2, speed: float = 1.0):
        super().__init__(library, num_decks)
        self.speed = speed
        self.decks = [DeckState(deck=i + 1) for i in range(num_decks)]
        self.xf = 0.0
        self.master = 0.5
        self.log: list[str] = []
        self.fx_state = {u: {"on": False, "mix": 0.5, "meta": 0.5, "decks": set(), "effect": "echo"}
                         for u in (1, 2, 3, 4)}
        self._lock = threading.RLock()
        self._t = time.monotonic()
        self._loop_start: dict[int, float] = {}
        self._brake_until: dict[int, float] = {}

    @property
    def time_scale(self) -> float:  # type: ignore[override]
        return self.speed

    def _advance(self) -> None:
        now = time.monotonic()
        dt = (now - self._t) * self.speed
        self._t = now
        for d in self.decks:
            if not (d.loaded and d.playing):
                continue
            ratio = d.bpm / d.file_bpm if d.file_bpm else 1.0
            if d.deck in self._brake_until:
                if now >= self._brake_until[d.deck]:
                    d.playing = False
                    self._brake_until.pop(d.deck)
                    continue
            d.pos += dt * ratio
            if d.loop:
                start = self._loop_start.get(d.deck, d.pos)
                length = d.loop_size * 60.0 / (d.file_bpm or 120)
                if d.pos > start + length:
                    d.pos = start + (d.pos - start) % length
            beats = (d.pos - ((d.track.first_beat or 0) if d.track else 0)) * (d.file_bpm or 120) / 60.0
            d.beat_phase = beats % 1.0
            if d.pos >= d.duration:
                d.pos = d.duration
                d.playing = False
                d.end_of_track = True
            d.end_of_track = d.end_of_track or d.remaining < 30

        leader = next((d for d in self.decks if d.sync and d.leader), None) or \
            next((d for d in self.decks if d.sync and d.playing), None)
        if leader:
            for d in self.decks:
                if d is not leader and d.sync and d.loaded:
                    d.bpm = leader.bpm

    def _note(self, msg: str) -> None:
        self.log.append(f"{time.monotonic():.2f} {msg}")
        del self.log[:-500]

    def status(self) -> MixState:
        with self._lock:
            self._advance()
            import copy
            return MixState(decks=[copy.copy(d) for d in self.decks], crossfader=self.xf,
                            master=self.master, program="Simulator")

    def set_param(self, deck: int, param: str, value: float) -> None:
        with self._lock:
            self._advance()
            d = self.decks[deck - 1]
            if param == "volume":
                d.volume = max(0.0, min(1.0, value))
            elif param == "gain":
                d.gain = value
            elif param in ("eq_low", "eq_mid", "eq_high"):
                i = {"eq_low": 0, "eq_mid": 1, "eq_high": 2}[param]
                eq = list(d.eq)
                eq[i] = max(0.0, min(1.0, value))
                d.eq = tuple(eq)  # type: ignore[assignment]
            elif param == "filter":
                d.filter = max(0.0, min(1.0, value))
            elif param == "bpm":
                d.bpm = value
            elif param == "rate":
                d.bpm = d.file_bpm * (1 + 0.08 * value)
            elif param == "pitch":
                pass
            else:
                raise ValueError(param)
            self._note(f"set {deck} {param} {value:.3f}")

    def get_param(self, deck: int, param: str) -> float:
        with self._lock:
            return super().get_param(deck, param)

    def set_crossfader(self, value: float) -> None:
        with self._lock:
            self.xf = max(-1.0, min(1.0, value))

    def set_master(self, value: float) -> None:
        self.master = value

    def action(self, deck: int, action: str, value: float | None = None) -> str:
        with self._lock:
            self._advance()
            d = self.decks[deck - 1]
            a = action
            if a == "play":
                d.playing = d.loaded
            elif a in ("pause", "stop"):
                d.playing = False
                if a == "stop":
                    d.pos = 0
            elif a == "toggle":
                d.playing = not d.playing and d.loaded
            elif a == "cue":
                d.playing = False
                d.pos = (d.track.first_beat or 0) if d.track else 0
            elif a == "sync":
                d.sync = True
                other = next((x for x in self.decks if x is not d and x.playing and x.loaded), None)
                if other:
                    d.bpm = other.bpm
                    d.beat_phase = other.beat_phase
            elif a == "unsync":
                d.sync = False
            elif a == "sync_once":
                other = next((x for x in self.decks if x is not d and x.playing), None)
                if other:
                    d.bpm = other.bpm
            elif a == "leader":
                for x in self.decks:
                    x.leader = x is d
                d.sync = True
            elif a == "seek":
                d.pos = max(0.0, min(d.duration, float(value or 0)))
            elif a == "seek_pct":
                d.pos = float(value or 0) * d.duration
            elif a == "seek_beats":
                d.pos = max(0.0, d.pos + float(value or 0) * 60.0 / (d.file_bpm or 120))
            elif a in ("loop", "loop_roll"):
                d.loop = True
                d.loop_size = float(value or 4)
                self._loop_start[deck] = d.pos
            elif a == "loop_off":
                d.loop = False
            elif a == "loop_double":
                d.loop_size *= 2
            elif a == "loop_halve":
                d.loop_size /= 2
            elif a == "hotcue":
                n = int(value or 1)
                if d.track and len(d.track.cues) >= n:
                    d.pos = d.track.cues[n - 1][1]
            elif a == "intro":
                d.pos = d.intro[0] if d.intro else 0
            elif a in ("brake", "spinback"):
                self._brake_until[deck] = time.monotonic() + (1.5 if a == "brake" else 0.8) / self.speed
            elif a == "eject":
                self.decks[deck - 1] = DeckState(deck=deck)
                self.loaded.pop(deck, None)
            elif a in ("keylock", "quantize", "pfl", "kill_low", "kill_mid", "kill_high",
                       "nudge", "softstart", "hotcue_set"):
                pass
            elif a == "reset":
                d.eq, d.filter, d.volume = (0.5, 0.5, 0.5), 0.5, 1.0
                d.bpm = d.file_bpm
            else:
                raise ValueError(f"unknown action {a}")
            self._note(f"{a} {deck} {value}")
            return "ok"

    def load(self, deck: int, track: Track, play: bool = False) -> str:
        with self._lock:
            self._advance()
            d = DeckState(deck=deck, loaded=True, duration=track.duration or 180.0,
                          bpm=track.bpm or 120.0, file_bpm=track.bpm or 120.0, key=track.key,
                          intro=track.intro or ((track.first_beat or 0.0), 16 * 60 / (track.bpm or 120)),
                          outro=track.outro or (max(0.0, (track.duration or 180) - 32 * 60 / (track.bpm or 120)),
                                                track.duration or 180),
                          track=track, playing=play)
            d.pos = track.first_beat or 0.0
            self.decks[deck - 1] = d
            self.loaded[deck] = track
            self._note(f"load {deck} {track.label}")
            return f"loaded {track.label} on deck {deck}"

    def fx(self, unit: int, deck: int | None = None, on: bool | None = None,
           mix: float | None = None, meta: float | None = None, effect: str | None = None) -> str:
        with self._lock:
            f = self.fx_state[unit]
            if effect:
                f["effect"] = effect
            if deck is not None:
                (f["decks"].add if on is None or on else f["decks"].discard)(deck)
                if on:
                    f["on"] = True
            elif on is not None:
                f["on"] = on
            if mix is not None:
                f["mix"] = mix
            if meta is not None:
                f["meta"] = meta
            self._note(f"fx{unit} {f}")
            decks = ",".join(str(x) for x in sorted(f["decks"])) or "-"
            return f"fx{unit}: {f['effect']} on={int(f['on'])} mix={f['mix']:.2f} meta={f['meta']:.2f} decks={decks}"

    def stem(self, deck: int, stem: str, level: float) -> str:
        with self._lock:
            self.decks[deck - 1].stems[stem] = level
            self._note(f"stem {deck} {stem} {level}")
            return "ok"

    def raw(self, command: str) -> str:
        self._note(f"raw {command}")
        return "sim: raw commands are ignored"
