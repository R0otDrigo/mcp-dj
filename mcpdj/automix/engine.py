"""Autopilot: watches the decks, picks the next track, prepares it and mixes on time."""
from __future__ import annotations

import random
import threading
import time
from collections import deque
from dataclasses import dataclass, field

from ..backends.base import Backend, DeckState
from ..library import Library, Track
from . import selector, transitions


# Moments of a wedding or event. Genres are left to whoever runs the night.
QUICK = ["bass_swap", "echo_out", "loop_roll", "drop_swap", "filter"]
MOMENTS: dict[str, dict] = {
    "recepcion": {"flow": "steady", "energy": (2, 5), "styles": ["fade", "blend"], "max_play": None},
    "cena": {"flow": "steady", "energy": (1, 5), "styles": ["fade"], "max_play": None},
    "vals": {"flow": "steady", "energy": None, "styles": ["fade"], "max_play": None},
    "fiesta": {"flow": "peak", "energy": (6, 10), "styles": [], "max_play": 170},
    "hora_loca": {"flow": "peak", "energy": (7, 10), "styles": QUICK, "max_play": 80},
    "cierre": {"flow": "cooldown", "energy": (3, 7), "styles": ["blend", "fade", "echo_out"], "max_play": None},
}
SETTLE_BEATS = 32      # after a mix the new song goes back to its own tempo over these beats


def settle_tempo(be: Backend, deck: int) -> float:
    """Let the deck that stays go back to its own tempo, little by little. Returns the seconds it takes.
    Without this every song of the night keeps the tempo of the first one."""
    d = be.status().decks[deck - 1]
    if d.sync:
        be.action(deck, "unsync")
    if not d.file_bpm or not d.bpm or abs(d.bpm / d.file_bpm - 1) < 0.001:
        return 0.0
    secs = SETTLE_BEATS * d.spb / be.time_scale
    be.ramp(deck, "bpm", d.file_bpm, secs)
    return secs


@dataclass
class Settings:
    flow: str = "steady"
    genres: list[str] = field(default_factory=list)
    styles: list[str] = field(default_factory=list)   # allowed styles (empty = automatic variety)
    bars: int | None = None                           # transition length override
    fx_unit: int = 1
    min_play: float = 45.0         # seconds a track plays at least before mixing out
    max_play: float | None = None  # cut tracks short (e.g. 90 s for quick "TikTok" style sets)
    seed: int | None = None
    energy: tuple[float, float] | None = None
    moment: str = ""


@dataclass
class Event:
    at: float
    text: str


class Autopilot:
    def __init__(self, backend: Backend, library: Library, settings: Settings | None = None, taste=None):
        self.taste = taste
        self.last_mix: tuple[Track, Track, str] | None = None
        self._asked_style: str | None = None   # what the person asked for in 'mix now'
        self._start_at = 0.0                   # where the prepared song starts, in seconds
        self._settling = 0.0                   # until when the playing deck is changing tempo
        self.failures: dict[str, int] = {}     # loads that failed, by file
        self.be = backend
        self.lib = library
        self.s = settings or Settings()
        self.queue: deque[Track] = deque()
        self.history: list[Track] = []
        self.seen: dict[str, None] = {}        # oldest first, every track heard this session (manual mixes too)
        self.style_history: list[str] = []
        self.events: deque[Event] = deque(maxlen=200)
        self.rng = random.Random(self.s.seed)
        self.running = False
        self.state = "idle"
        self.current_deck: int | None = None
        self.next_deck: int | None = None
        self.next_track: Track | None = None
        self.next_style: str | None = None
        self.mix_at: float | None = None       # seconds into the current track
        self._stop = threading.Event()
        self._mix_now = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()

    # ------------------------------------------------------------ public
    def log(self, text: str) -> None:
        if self.events and self.events[-1].text == text:
            self.events[-1].at = time.time()     # the same thing again: don't push the useful lines out
            return
        self.events.append(Event(time.time(), text))

    def start(self) -> str:
        if self.running:
            return "autopilot already running"
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="autopilot")
        self._thread.start()
        self.log("autopilot on")
        return "autopilot on"

    def stop(self) -> str:
        self._stop.set()
        self.running = False
        self.state = "idle"
        self.log("autopilot off")
        return "autopilot off (decks keep playing)"

    def mix_now(self, style: str | None = None) -> str:
        if style:
            if style not in transitions.STYLES:
                raise ValueError(f"unknown style {style}")
            self._asked_style = style
        self._mix_now.set()
        if not self.running:
            self.start()
        return f"mixing now{(' with ' + style) if style else ''}"

    def enqueue(self, track: Track, front: bool = False) -> str:
        with self._lock:
            (self.queue.appendleft if front else self.queue.append)(track)
            if front:
                self._unprepare()
        return f"queued {track.label} (queue {len(self.queue)})"

    def status_text(self) -> str:
        parts = [f"autopilot {'ON' if self.running else 'off'} ({self.state}) flow={self.s.flow}"
                 + (f" moment={self.s.moment}" if self.s.moment else "")]
        if self.s.genres:
            parts.append("genres=" + "/".join(self.s.genres))
        if self.next_track:
            mix = f" at {self.mix_at:.0f}s" if self.mix_at else ""
            parts.append(f"next: {self.next_track.label} on deck {self.next_deck} via {self.next_style}{mix}")
        if self.queue:
            parts.append("queue: " + "; ".join(t.label for t in list(self.queue)[:5]))
        if self.events:
            parts.append("last: " + self.events[-1].text)
        return " | ".join(parts)

    # ------------------------------------------------------------ choosing
    @property
    def broken(self) -> set[str]:
        """Files that failed twice. Once can be a hiccup of the program, not the file's fault."""
        return {p for p, n in self.failures.items() if n >= 2}

    def _load_failed(self, t: Track) -> None:
        self.failures[t.path] = self.failures.get(t.path, 0) + 1
        self._stop.wait(1.0)

    def context(self) -> selector.Context:
        if self.taste:
            self.taste.refresh()             # votes just given in dj-auto's window count right away
        return selector.Context(
            flow=self.s.flow, genres=self.s.genres,
            avoid=set(self.seen) | self.broken, energy=self.s.energy, taste=self.taste,
            recent_artists=[t.artist for t in self.history],
            step=len(self.history),
        )

    def suggestions(self, cur: Track | None, cur_bpm: float, n: int = 5) -> list[selector.Suggestion]:
        return selector.suggest(cur, cur_bpm, self.lib.tracks, self.context(), n=n,
                                jitter=0.04, seed=self.rng.random())

    def _pick(self, cur: Track | None, cur_bpm: float) -> selector.Suggestion | None:
        with self._lock:
            while self.queue:
                t = self.queue.popleft()
                s = selector.score(cur, cur_bpm, t, selector.Context(flow=self.s.flow))  # a request beats taste
                if s and t.path not in self.broken:
                    return s
        sug = self.suggestions(cur, cur_bpm, n=3)
        if sug:
            return sug[0]
        # Everything was played already: at a party a repeat beats silence. Longest ago first.
        recent = set(list(self.seen)[-max(1, len(self.seen) // 2):])
        for genres, avoid in ((self.s.genres, recent), ([], recent), ([], set())):
            ctx = self.context()
            ctx.genres, ctx.avoid = genres, avoid | self.broken
            sug = selector.suggest(cur, cur_bpm, self.lib.tracks, ctx, n=1)
            if sug:
                self.log("no new tracks left: repeating" if genres or not self.s.genres
                         else "no tracks left in " + "/".join(self.s.genres) + ": using other genres")
                return sug[0]
        self.failures.clear()      # better to try the bad ones again than to stop
        return None

    def set_moment(self, name: str) -> None:
        if name not in MOMENTS:
            raise ValueError(f"moment must be one of {', '.join(MOMENTS)}")
        m = MOMENTS[name]
        self.s.moment, self.s.flow, self.s.energy = name, m["flow"], m["energy"]
        self.s.styles, self.s.max_play = list(m["styles"]), m["max_play"]
        self._unprepare()      # what was ready belonged to the previous moment
        self.log(f"moment: {name}")

    def _style_for(self, sug: selector.Suggestion, cur: Track | None) -> str:
        if self._asked_style:
            return self._asked_style
        allowed = self.s.styles
        jump = sug.needs_jump
        if allowed:
            pool = [s for s in allowed if not (jump and s in transitions.NEEDS_SYNC)] or ["cut"]
            pool = [s for s in pool if s not in self.style_history[-1:]] or pool
            return self.rng.choice(pool)
        return transitions.choose_style(self.style_history, jump, cur.genre if cur else "",
                                        sug.track.genre, self.be.features, self.rng, self.taste)

    # ------------------------------------------------------------ loop
    def _playing_deck(self, decks: list[DeckState]) -> DeckState | None:
        live = [d for d in decks if d.loaded and d.playing]
        if not live:
            return None
        if self.current_deck and any(d.deck == self.current_deck for d in live):
            return next(d for d in live if d.deck == self.current_deck)
        return max(live, key=lambda d: d.volume)

    def _unprepare(self) -> None:
        if self.next_track and self.next_deck:
            self.log(f"dropped prepared {self.next_track.label}")
        self.next_track = None
        self.next_style = None
        self.mix_at = None

    def _prepare(self, cur: DeckState) -> None:
        other = 2 if cur.deck == 1 else 1
        bpm = cur.file_bpm if time.monotonic() < self._settling and cur.file_bpm else cur.bpm
        sug = self._pick(cur.track, bpm)
        if not sug:
            self.log("no compatible track found")
            return
        style = self._style_for(sug, cur.track)
        t = sug.track
        self.state = "loading"
        try:
            msg = self.be.load(other, t, play=False)
        except Exception as e:  # noqa: BLE001
            self.state = "playing"
            self.log(f"could not load {t.label}: {e}")
            self._load_failed(t)
            return
        self.log(msg)
        be = self.be
        try:
            be.prepare_style(style)
        except Exception as e:  # noqa: BLE001
            self.log(f"could not prepare {style}: {e}")
        be.set_param(other, "volume", 0.0)
        be.action(other, "reset")
        be.set_param(other, "volume", 0.0)
        # start the incoming track at its intro start (first beat when known)
        start = t.first_beat if t.downbeat else t.intro[0] if t.intro else (t.first_beat or 0.0)
        self._start_at = start if start > 0.05 else 0.0
        self._cue_up(other)
        be.action(other, "keylock", 1)
        if style in transitions.NEEDS_SYNC or not (sug.needs_jump or style == "fade"):
            be.action(other, "sync")
        self.next_deck, self.next_track, self.next_style = other, t, style
        bars = self.s.bars or transitions.default_bars(style)
        mix_len = bars * 4 * cur.spb
        # mix point: outro start if known, else leave the transition time + a phrase at the end
        if cur.outro and cur.outro[0] > 0:
            mix_at = cur.outro[0] - (mix_len * 0.5 if style in ("blend", "filter") else 0)
        else:
            mix_at = cur.duration - mix_len - 16 * cur.spb
        if self.s.max_play:
            mix_at = min(mix_at, cur.pos + self.s.max_play)
        mix_at = max(mix_at, min(cur.duration - mix_len - 2, cur.pos + 8))
        self.mix_at = self._snap_to_bar(cur, mix_at)
        self.state = "ready"
        self.log(f"next: {t.label} ({sug.reasons}) via {style} at {self.mix_at:.0f}s")

    def _cue_up(self, deck: int) -> None:
        """Needle on the first "one". Quantize off meanwhile: it would move the jump to another beat."""
        self.be.action(deck, "quantize", 0)
        self.be.action(deck, "seek", self._start_at)
        self.be.action(deck, "quantize", 1)

    @staticmethod
    def _snap_to_bar(d: DeckState, t: float) -> float:
        fb = d.track.first_beat if d.track and d.track.first_beat is not None else \
            (d.intro[0] if d.intro else 0.0)
        beats = 16 if d.track and d.track.downbeat else 4     # whole phrases when the count is reliable
        bar = beats * 60.0 / (d.file_bpm or d.bpm or 120)  # bar length in track (file) seconds
        n = max(0, round((t - fb) / bar))
        return fb + n * bar

    def _do_mix(self, cur: DeckState, not_before: float | None = None) -> None:
        assert self.next_deck and self.next_track
        style = self.next_style or "cut"
        if self._asked_style and self._asked_style != style:      # asked after this song was prepared
            style = self._asked_style
            self.be.prepare_style(style)
            if style in transitions.NEEDS_SYNC:
                self.be.action(self.next_deck, "sync")
        self._asked_style = None
        bars = self.s.bars
        try:
            plan = transitions.build(style, self.be, cur.deck, self.next_deck, bars, self.s.fx_unit, cur.spb)
        except ValueError as e:
            self.log(str(e))
            plan = transitions.build("cut", self.be, cur.deck, self.next_deck, None, self.s.fx_unit, cur.spb)
            style = "cut"
        # Mixxx goes back to its own cue point moments after loading: check the needle again
        d = self.be.status().decks[self.next_deck - 1]
        if not d.playing and abs(d.pos - self._start_at) > 0.02:
            self._cue_up(self.next_deck)
        # beat 0 = the start of a bar on the outgoing deck, so the two "ones" fall together
        st = self.be.status().decks[cur.deck - 1]
        wait = 0.0 if st.remaining < 4 else transitions.wait_for_bar(st, self.be.time_scale, not_before)
        self.state = f"mixing ({style})"
        self.log(f"mix {cur.track.label if cur.track else 'deck ' + str(cur.deck)} -> {self.next_track.label} [{style}]")
        ok = transitions.run_plan(plan, self.be, cur.deck, time.monotonic() + wait, self._stop,
                                  on_step=lambda s: self.log(f"  {style}: {s}"))
        if not ok and not plan.started:
            return
        if cur.track:
            self.history.append(cur.track)
            self.last_mix = (cur.track, self.next_track, style)
        try:
            if self.lib.cache:
                self.lib.cache.log_play(self.next_track.path, self.next_deck, style)
        except Exception:  # noqa: BLE001
            pass
        self.style_history.append(style)
        self.current_deck = self.next_deck
        self.be.set_param(self.current_deck, "volume", 1.0)
        self._settling = time.monotonic() + settle_tempo(self.be, self.current_deck)
        self.next_deck = self.next_track = self.next_style = None
        self.mix_at = None
        self.state = "playing" if self.running else "idle"

    def _rescue(self) -> None:
        """The song ended before the mix: play the one that was ready instead of leaving silence."""
        d = self.next_deck
        self.be.action(d, "unsync")
        self.be.action(d, "reset")
        self.be.action(d, "play")
        self.log(f"the song ended early: straight to {self.next_track.label}")
        self.current_deck, self.next_deck = d, None
        self.next_track = self.next_style = self.mix_at = None
        self.state = "playing"

    def _start_first(self) -> None:
        t = self.queue.popleft() if self.queue else None
        if t is None:
            sug = self._pick(None, 0)
            if not sug:
                self.log("library is empty")
                return
            t = sug.track
        try:
            self.be.load(1, t, play=False)
        except Exception:
            self._load_failed(t)
            raise
        self.be.action(1, "reset")
        self.be.set_crossfader(0.0)
        self.be.action(1, "play")
        self.current_deck = 1
        self.log(f"start: {t.label}")

    def _loop(self) -> None:
        self.state = "playing"
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as e:  # noqa: BLE001
                self.log(f"autopilot error: {e}")
                time.sleep(1.0)
            time.sleep(0.2)

    def _tick(self) -> None:
        if self.be.mixing:
            return  # a manual transition is running
        ms = self.be.status()
        if not ms.connected:
            self.state = "waiting for program"
            return
        cur = self._playing_deck(ms.decks)
        if cur is None:
            if self.next_track and self.next_deck and ms.decks[self.next_deck - 1].loaded:
                self._rescue()
            elif self.state in ("playing", "ready", "idle", "waiting for program"):
                self._start_first()
            return
        self.current_deck = cur.deck
        for d in ms.decks:
            if d.track and d.playing:
                self.seen.pop(d.track.path, None)
                self.seen[d.track.path] = None
        if self.state == "waiting for program":
            self.state = "playing"
        if self.next_track is None and (cur.pos > 5 or self._mix_now.is_set()):
            self._prepare(cur)
            return
        if self.next_track is not None and self.mix_at is not None:
            early = self.mix_at - 0.6 * self.be.time_scale     # the plan waits for the exact bar
            due = cur.pos >= early and cur.pos >= min(self.s.min_play, cur.duration * 0.5)
            if self._mix_now.is_set() or due or cur.remaining < 4:
                asked = self._mix_now.is_set()
                self._mix_now.clear()
                self._do_mix(cur, None if asked else self.mix_at)
