"""Transition styles. Each style is a list of steps placed on the beat grid of the
outgoing deck, so changes land on beats/bars instead of at random moments.

A plan is executed by `run_plan`, which converts beats to seconds with the current
BPM and sleeps between steps (interruptible).
"""
from __future__ import annotations

import math
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from ..backends.base import Backend, DeckState
from ..library import fold

Step = tuple[float, str, Callable[[], object]]   # (beat offset, label, action)


@dataclass
class Plan:
    style: str
    beats: float                    # total length in beats
    steps: list[Step] = field(default_factory=list)
    sync: bool = True               # incoming deck syncs to outgoing
    description: str = ""
    started: bool = False
    abort: Callable[[], object] | None = None   # leaves the incoming deck clean if interrupted

    def at(self, beat: float, label: str, fn: Callable[[], object]) -> None:
        self.steps.append((beat, label, fn))


STYLES = {
    "blend": "long EQ blend with bass swap in the middle (classic, smooth)",
    "bass_swap": "short blend, basses swapped on a bar",
    "filter": "outgoing sweeps to high-pass while incoming opens from low-pass",
    "echo_out": "outgoing ends in an echo tail, incoming drops on the bar",
    "loop_roll": "outgoing rolls 1 -> 1/2 -> 1/4 -> 1/8 beat loops, cut to incoming",
    "brake": "outgoing stops like a turntable brake, incoming starts on the next beat",
    "spinback": "outgoing spins back, incoming drops",
    "cut": "hard cut on the phrase: outgoing out, incoming in on the same downbeat",
    "drop_swap": "incoming starts under the outgoing break with low cut, swap at the drop",
    "fade": "plain crossfade with no beat matching (dinner music, waltz, ballads, live recordings)",
    "stem_swap": "vocals of outgoing over the instrumental of incoming (needs stems)",
}
NEEDS_SYNC = {"blend", "bass_swap", "filter", "drop_swap", "stem_swap"}
JUMP_STYLES = ["echo_out", "brake", "cut", "spinback", "loop_roll"]


def default_bars(style: str) -> int:
    return {"blend": 16, "bass_swap": 8, "filter": 8, "echo_out": 2, "loop_roll": 2,
            "brake": 1, "spinback": 1, "cut": 1, "fade": 4, "drop_swap": 8, "stem_swap": 16}.get(style, 8)


def build(style: str, be: Backend, out: int, inc: int, bars: int | None = None,
          fx_unit: int = 1, spb: float = 0.6) -> Plan:
    """Build the step list for `style`, mixing from deck `out` to deck `inc`."""
    bars = bars or default_bars(style)
    spb = spb / getattr(be, "time_scale", 1.0)  # simulator can run faster than real time
    B = bars * 4.0
    p = Plan(style=style, beats=B, sync=style in NEEDS_SYNC, description=STYLES.get(style, ""))

    def sp(d, k, v):
        return lambda: be.set_param(d, k, v)

    def rp(d, k, v, beats):
        return lambda: be.ramp(d, k, v, beats * spb)

    def act(d, a, v=None):
        return lambda: be.action(d, a, v)

    def end_out():
        be.action(out, "pause")
        be.action(out, "loop_off")
        be.action(out, "unsync")
        be.action(out, "reset")
        if "fx" not in p.style:
            try:
                be.fx(fx_unit, deck=out, on=False)
            except Exception:  # noqa: BLE001
                pass

    def abort():
        """Stopped half way: finish on the incoming deck instead of leaving it muffled."""
        for k, v in (("volume", 1.0), ("eq_low", 0.5), ("filter", 0.5)):
            be.ramp(inc, k, v, 0.4)      # a new ramp replaces the running one
        for k, v in (("volume", 0.0), ("eq_low", 0.5), ("eq_high", 0.5), ("filter", 0.5)):
            be.ramp(out, k, v, 0.4)
        if stem := getattr(be, "stem", None):
            for d in (out, inc):
                stem(d, "vocal", 1.0)
                stem(d, "instru", 1.0)
        be.action(inc, "play")
        time.sleep(0.5)
        end_out()

    p.abort = abort

    if style == "blend":
        p.at(0, "incoming in, bass cut", lambda: (be.set_param(inc, "eq_low", 0.0), be.set_param(inc, "volume", 0.0),
                                                  be.action(inc, "play")))
        p.at(0, "fade incoming up", rp(inc, "volume", 1.0, B * 0.3))
        p.at(B * 0.25, "soften outgoing highs", rp(out, "eq_high", 0.35, B * 0.25))
        p.at(B * 0.5, "bass swap", lambda: (be.ramp(out, "eq_low", 0.0, spb), be.ramp(inc, "eq_low", 0.5, spb)))
        p.at(B * 0.7, "fade outgoing", rp(out, "volume", 0.0, B * 0.3))
        p.at(B, "done", end_out)
    elif style == "bass_swap":
        p.at(0, "incoming in, bass cut", lambda: (be.set_param(inc, "eq_low", 0.0), be.set_param(inc, "volume", 0.0),
                                                  be.action(inc, "play")))
        p.at(0, "fade incoming up", rp(inc, "volume", 1.0, B * 0.25))
        p.at(B * 0.5, "bass swap", lambda: (be.set_param(out, "eq_low", 0.0), be.set_param(inc, "eq_low", 0.5)))
        p.at(B * 0.6, "fade outgoing", rp(out, "volume", 0.0, B * 0.4))
        p.at(B, "done", end_out)
    elif style == "filter":
        p.at(0, "incoming low-passed", lambda: (be.set_param(inc, "filter", 0.12), be.set_param(inc, "volume", 1.0),
                                                be.action(inc, "play")))
        p.at(0, "sweep outgoing high-pass", rp(out, "filter", 0.88, B * 0.9))
        p.at(0, "open incoming", rp(inc, "filter", 0.5, B * 0.9))
        p.at(B * 0.75, "fade outgoing", rp(out, "volume", 0.0, B * 0.25))
        p.at(B, "done", end_out)
    elif style == "echo_out":
        p.sync = False
        echo = "echo" if "fx_by_name" in be.features else None
        p.at(0, "echo on outgoing", lambda: be.fx(fx_unit, deck=out, on=True, mix=0.6, meta=0.6, effect=echo))
        p.at(B - 1, "cut outgoing into the echo", lambda: be.set_param(out, "volume", 0.0))
        p.at(B, "incoming drops", lambda: (be.set_param(inc, "volume", 1.0), be.action(inc, "play")))
        p.at(B + 8, "echo off", lambda: be.fx(fx_unit, deck=out, on=False))
        p.at(B + 8, "done", end_out)
        p.beats = B + 8
    elif style == "loop_roll":
        p.sync = False
        q = B / 4
        p.at(0, "loop 1", act(out, "loop", 1))
        p.at(q * 2, "loop 1/2", act(out, "loop", 0.5))
        p.at(q * 3, "loop 1/4 + high-pass", lambda: (be.action(out, "loop", 0.25), be.ramp(out, "filter", 0.8, q * spb)))
        p.at(q * 3.5, "loop 1/8", act(out, "loop", 0.125))
        p.at(B, "cut to incoming", lambda: (be.set_param(out, "volume", 0.0), be.set_param(inc, "volume", 1.0),
                                             be.action(inc, "play")))
        p.at(B + 0.5, "done", end_out)
        p.beats = B + 0.5
    elif style in ("brake", "spinback"):
        p.sync = False
        p.at(0, style, act(out, style))
        p.at(2 if style == "brake" else 1.5, "incoming drops",
             lambda: (be.set_param(inc, "volume", 1.0), be.action(inc, "play")))
        p.at(4, "done", lambda: (be.set_param(out, "volume", 0.0), end_out()))
        p.beats = 4
    elif style == "cut":
        p.sync = False
        p.at(0, "swap", lambda: (be.set_param(out, "volume", 0.0), be.set_param(inc, "volume", 1.0),
                                 be.action(inc, "play")))
        p.at(0.5, "done", end_out)
        p.beats = 0.5
    elif style == "fade":
        p.sync = False
        p.at(0, "incoming fades in", lambda: (be.set_param(inc, "volume", 0.0), be.action(inc, "play"),
                                              be.ramp(inc, "volume", 1.0, B * 0.6 * spb)))
        p.at(B * 0.3, "outgoing fades out", rp(out, "volume", 0.0, B * 0.7))
        p.at(B, "done", end_out)
    elif style == "drop_swap":
        p.at(0, "incoming under, low cut, quiet", lambda: (be.set_param(inc, "eq_low", 0.0), be.set_param(inc, "volume", 0.55),
                                                           be.action(inc, "play")))
        p.at(0, "outgoing loses its bass", rp(out, "eq_low", 0.15, B * 0.8))
        p.at(B - 1, "outgoing high-pass build", rp(out, "filter", 0.85, 1))
        p.at(B, "drop: swap", lambda: (be.set_param(out, "volume", 0.0), be.set_param(inc, "eq_low", 0.5),
                                       be.set_param(inc, "volume", 1.0)))
        p.at(B + 0.5, "done", end_out)
        p.beats = B + 0.5
    elif style == "stem_swap":
        stem = getattr(be, "stem", None)
        if stem is None:
            raise ValueError("stem_swap needs a program with stems (VirtualDJ)")
        p.at(0, "incoming instrumental", lambda: (stem(inc, "vocal", 0.0), be.set_param(inc, "volume", 1.0),
                                                  be.action(inc, "play")))
        p.at(0, "outgoing vocals only", lambda: (stem(out, "instru", 0.0)))
        p.at(B * 0.75, "bring incoming vocals", lambda: (stem(inc, "vocal", 1.0)))
        p.at(B * 0.75, "fade outgoing", rp(out, "volume", 0.0, B * 0.25))
        p.at(B, "restore stems", lambda: (stem(out, "instru", 1.0), stem(out, "vocal", 1.0)))
        p.at(B, "done", end_out)
    else:
        raise ValueError(f"unknown style {style}; styles: {', '.join(STYLES)}")
    p.steps.sort(key=lambda s: s[0])
    return p


def choose_style(history: list[str], tempo_jump: bool, genre_from: str = "", genre_to: str = "",
                 features: set[str] | None = None, rng: random.Random | None = None, taste=None) -> str:
    """Pick a style that fits the situation and isn't the same as the last two."""
    rng = rng or random.Random()
    features = features or set()
    g = fold(f"{genre_from} {genre_to}")
    if tempo_jump:
        weights = {"echo_out": 5, "loop_roll": 2, "cut": 1, "brake": 1, "spinback": 0.5}
    elif any(x in g for x in ("reggaeton", "dembow", "perreo", "cumbia", "salsa", "merengue", "bachata")):
        weights = {"bass_swap": 3, "echo_out": 2.5, "blend": 2.5, "filter": 2, "drop_swap": 2,
                   "loop_roll": 1.5, "cut": 0.8, "brake": 0.4, "spinback": 0.3}
    else:
        weights = {"blend": 4, "bass_swap": 3, "filter": 2.5, "drop_swap": 2, "echo_out": 1.5,
                   "loop_roll": 1, "cut": 0.8}
    if "stems" in features and not tempo_jump:
        weights["stem_swap"] = 2.5
    if "brake" not in features:
        weights.pop("brake", None)
        weights.pop("spinback", None)
    if taste:
        weights = {k: w * taste.style_factor(k) for k, w in weights.items()}
    for h in history[-2:]:
        weights.pop(h, None)
    if not weights:
        weights = {"cut": 1}
    styles, w = zip(*weights.items())
    return rng.choices(styles, weights=w, k=1)[0]


def wait_for_bar(d: DeckState, scale: float = 1.0, not_before: float | None = None) -> float:
    """Real seconds until the outgoing deck reaches the start of a bar (at or after `not_before`,
    in track seconds). The beat comes from the program's grid, the count from the first beat."""
    if not d.bpm:
        return 0.0
    spb_file = 60.0 / (d.file_bpm or d.bpm)
    real = spb_file * (d.file_bpm or d.bpm) / d.bpm / scale     # real seconds per beat
    fb = d.track.first_beat if d.track else None
    if fb is None:
        return (1 - d.beat_phase) * real if d.beat_phase > 0.02 else 0.0
    beat = round((d.pos - fb) / spb_file - d.beat_phase) + d.beat_phase   # beats since the first one
    want = beat - 0.05
    if not_before is not None:
        want = max(want, (not_before - fb) / spb_file - 0.5)
    return max(0.0, (4 * math.ceil(want / 4) - beat) * real)


def run_plan(plan: Plan, be: Backend, out: int, start_at: float, stop: threading.Event,
             on_step: Callable[[str], None] | None = None) -> bool:
    """Execute a plan. `start_at` is a time.monotonic() timestamp for beat 0.
    Beat length is re-read from the outgoing deck so tempo changes are followed."""
    spb = be.status().decks[out - 1].spb / getattr(be, "time_scale", 1.0)
    be.mixing = True
    try:
        if _run(plan, be, start_at, stop, on_step, spb):
            return True
        if plan.started and plan.abort:
            plan.abort()
        return False
    finally:
        be.mixing = False


def _run(plan, be, start_at, stop, on_step, spb) -> bool:
    for beat, label, fn in plan.steps:
        target = start_at + beat * spb
        while True:
            now = time.monotonic()
            if stop.is_set():
                return False
            if now >= target:
                break
            time.sleep(min(0.02, target - now))
        plan.started = True
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            if on_step:
                on_step(f"step '{label}' failed: {e}")
            continue
        if on_step:
            on_step(label)
    return True
