"""The DJ tool set, shared by the MCP server and the built-in chat.

Every tool returns short plain text, so an AI spends few tokens reading it.
"""
from __future__ import annotations

import threading
import time
from typing import Any

from . import keys
from .automix import selector, transitions
from .automix.engine import MOMENTS, settle_tempo
from .backends.base import DECK_ACTIONS, DECK_PARAMS

STEMS = ("stem_vocal", "stem_instru", "stem_bass", "stem_kick", "stem_hihat")
DECK_DO = list(DECK_PARAMS) + list(DECK_ACTIONS) + list(STEMS)

# JSON-schema specs (also used for LLM tool calling in the chat)
SPECS: list[dict[str, Any]] = [
    {"name": "dj_status", "description": "Decks, mixer and autopilot in a few lines. Call this first.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "dj_deck",
     "description": ("Control one deck. do = a parameter (" + ", ".join(DECK_PARAMS) + ") with value, "
                     "or an action (" + ", ".join(DECK_ACTIONS) + "). Knobs are 0..1 with 0.5 neutral "
                     "(filter <0.5 low-pass, >0.5 high-pass). seek is seconds, seek_pct 0..1, "
                     "loop/loop_roll take beats, hotcue a number. Give seconds to fade a parameter. "
                     "stem_vocal/stem_instru/stem_bass/stem_kick/stem_hihat 0..1 need a program with stems (VirtualDJ)."),
     "parameters": {"type": "object", "properties": {
         "deck": {"type": "integer", "minimum": 1, "maximum": 4},
         "do": {"type": "string", "enum": DECK_DO},
         "value": {"type": "number"},
         "seconds": {"type": "number", "description": "fade time for parameters"}},
         "required": ["deck", "do"]}},
    {"name": "dj_mixer", "description": "Crossfader (-1 left .. 1 right) and master volume (0..1), optionally faded over seconds.",
     "parameters": {"type": "object", "properties": {
         "crossfader": {"type": "number"}, "master": {"type": "number"}, "seconds": {"type": "number"}}}},
    {"name": "dj_fx", "description": "Effect unit 1-4: assign to a deck, on/off, mix (dry/wet 0..1), meta knob 0..1, effect name (VirtualDJ) or next/prev preset (Mixxx).",
     "parameters": {"type": "object", "properties": {
         "unit": {"type": "integer", "minimum": 1, "maximum": 4}, "deck": {"type": "integer"},
         "on": {"type": "boolean"}, "mix": {"type": "number"}, "meta": {"type": "number"},
         "effect": {"type": "string"}}, "required": ["unit"]}},
    {"name": "dj_library",
     "description": ("Search the music library. Words match artist/title/genre/file; inline filters "
                     "bpm:90-100 key:8A genre:salsa energy:6-9. Empty query with stats=true gives a summary. "
                     "Rows: id | artist - title [genre] | bpm key energy | length."),
     "parameters": {"type": "object", "properties": {
         "query": {"type": "string"}, "limit": {"type": "integer", "default": 10},
         "sort": {"type": "string", "enum": ["", "bpm", "energy", "duration", "rating", "plays"]},
         "stats": {"type": "boolean"}}}},
    {"name": "dj_track", "description": "All known data of one track (id from dj_library, a path, or words): bpm, key, energy, cues, intro/outro.",
     "parameters": {"type": "object", "properties": {"ref": {"type": "string"}}, "required": ["ref"]}},
    {"name": "dj_load", "description": "Load a track (id, path or words) on a deck, optionally playing it.",
     "parameters": {"type": "object", "properties": {
         "deck": {"type": "integer"}, "ref": {"type": "string"}, "play": {"type": "boolean"}},
         "required": ["deck", "ref"]}},
    {"name": "dj_suggest",
     "description": "Best next tracks for what's playing (tempo, Camelot key, energy flow, genre). flow: steady|warmup|peak|cooldown|wave.",
     "parameters": {"type": "object", "properties": {
         "n": {"type": "integer", "default": 5}, "flow": {"type": "string"},
         "genre": {"type": "string"}, "after": {"type": "string", "description": "track ref instead of the playing one"}}}},
    {"name": "dj_transition",
     "description": ("Mix now from the playing deck to the other loaded deck. styles: "
                     + "; ".join(f"{k}: {v}" for k, v in transitions.STYLES.items()) + ". style=auto picks one."),
     "parameters": {"type": "object", "properties": {
         "style": {"type": "string", "default": "auto"}, "bars": {"type": "integer"},
         "from_deck": {"type": "integer"}, "to_deck": {"type": "integer"}}}},
    {"name": "dj_autopilot",
     "description": ("Automatic DJ. action: on|off|status|next (mix now)|queue (add ref)|clear|set. "
                     "set accepts flow, genres (comma list), styles (comma list), bars, max_play (seconds per track), "
                     "moment (event preset: " + "|".join(MOMENTS) + "; it sets flow, energy, styles and max_play)."),
     "parameters": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["on", "off", "status", "next", "queue", "clear", "set"]},
         "ref": {"type": "string"}, "flow": {"type": "string"}, "genres": {"type": "string"},
         "styles": {"type": "string"}, "bars": {"type": "integer"}, "max_play": {"type": "number"},
         "style": {"type": "string"}, "moment": {"type": "string", "enum": list(MOMENTS)}}, "required": ["action"]}},
    {"name": "dj_vote",
     "description": ("Teach it the person's taste. rate: good|bad (last transition), bad_pair (those two songs never "
                     "together), never (ban ref, e.g. the couple's do-not-play list), allow (undo never), status."),
     "parameters": {"type": "object", "properties": {
         "rate": {"type": "string", "enum": ["good", "bad", "bad_pair", "never", "allow", "status"]},
         "ref": {"type": "string"}}, "required": ["rate"]}},
    {"name": "dj_analyze",
     "description": "Analyze tracks with librosa (open source) to add energy, loudness, phrase points and missing BPM/key. scope: missing|all|status|<track ref>.",
     "parameters": {"type": "object", "properties": {"scope": {"type": "string", "default": "missing"},
                                                     "limit": {"type": "integer"}}}},
    {"name": "dj_raw",
     "description": "Expert escape hatch. Mixxx: 'get|set|param <group> <key> [value]'. VirtualDJ: any VDJScript, prefix '?' to query.",
     "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}},
]


class DJTools:
    def __init__(self, app):
        self.app = app
        self.be = app.backend
        self.lib = app.library
        self.ap = app.autopilot
        self._analysis = {"running": False, "done": 0, "total": 0, "errors": []}
        self._mix_thread: threading.Thread | None = None

    # ------------------------------------------------ dispatch
    def call(self, name: str, args: dict | None = None) -> str:
        fn = getattr(self, name, None)
        if fn is None or name not in {s["name"] for s in SPECS}:
            return f"unknown tool {name}"
        try:
            return fn(**(args or {}))
        except TypeError as e:
            return f"bad arguments for {name}: {e}"
        except Exception as e:  # noqa: BLE001
            return f"error: {e}"

    # ------------------------------------------------ tools
    def dj_status(self) -> str:
        ms = self.be.status()
        return ms.text() + "\n" + self.ap.status_text()

    def dj_deck(self, deck: int, do: str, value: float | None = None, seconds: float | None = None) -> str:
        if do in STEMS:
            stem = getattr(self.be, "stem", None)
            if stem is None:
                return f"{self.be.name} has no stems; use VirtualDJ for stem control"
            stem(deck, do[5:], 1.0 if value is None else float(value))
            return f"deck {deck} {do}={value}"
        if do in DECK_PARAMS:
            if value is None:
                return f"{do} needs a value"
            if seconds:
                self.be.ramp(deck, do, float(value), float(seconds))
                return f"deck {deck} {do} -> {value} over {seconds}s"
            self.be.set_param(deck, do, float(value))
            return f"deck {deck} {do}={value}"
        if do not in DECK_ACTIONS:
            return f"unknown 'do': {do}. Use one of: {', '.join(DECK_DO)}"
        self.be.action(deck, do, value)
        return f"deck {deck} {do}{'' if value is None else ' ' + str(value)}: ok"

    def dj_mixer(self, crossfader: float | None = None, master: float | None = None,
                 seconds: float | None = None) -> str:
        out = []
        if crossfader is not None:
            if seconds:
                self.be.ramp(0, "crossfader", float(crossfader), float(seconds))
            else:
                self.be.set_crossfader(float(crossfader))
            out.append(f"crossfader {crossfader:+.2f}")
        if master is not None:
            self.be.set_master(float(master))
            out.append(f"master {master:.2f}")
        return ", ".join(out) or "nothing changed"

    def dj_fx(self, unit: int, deck: int | None = None, on: bool | None = None, mix: float | None = None,
              meta: float | None = None, effect: str | None = None) -> str:
        return self.be.fx(unit, deck=deck, on=on, mix=mix, meta=meta, effect=effect)

    def dj_library(self, query: str = "", limit: int = 10, sort: str = "", stats: bool = False) -> str:
        if stats:
            return self.lib.stats()
        hits = self.lib.search(query, limit=limit, sort=sort)
        if not hits:
            return "no matches"
        return "\n".join(t.row() for t in hits)

    def dj_track(self, ref: str) -> str:
        t = self.lib.get(ref)
        if not t:
            return "track not found"
        d = t.detail()
        parts = [f"{k}={v}" for k, v in d.items() if k not in ("id",)]
        return f"{t.id}: " + "; ".join(parts)

    def dj_load(self, deck: int, ref: str, play: bool = False) -> str:
        t = self.lib.get(ref)
        if not t:
            return "track not found"
        return self.be.load(deck, t, play=play)

    def _current(self):
        ms = self.be.status()
        live = [d for d in ms.decks if d.loaded and d.playing]
        cur = max(live, key=lambda d: d.volume) if live else next((d for d in ms.decks if d.loaded), None)
        return ms, cur

    def dj_suggest(self, n: int = 5, flow: str | None = None, genre: str | None = None,
                   after: str | None = None) -> str:
        ctx = self.ap.context()
        if flow:
            ctx.flow = flow
        if genre:
            ctx.genres = [g.strip() for g in genre.split(",") if g.strip()]
        if after:
            t = self.lib.get(after)
            bpm = t.bpm if t else 0
        else:
            _, cur = self._current()
            t = cur.track if cur else None
            bpm = cur.bpm if cur else 0
            if cur:
                ctx.avoid |= {d.track.path for d in self.be.status().decks if d.track}
        sug = selector.suggest(t, bpm, self.lib.tracks, ctx, n=n)
        if not sug:
            return "nothing compatible"
        head = f"after {t.label} ({bpm:.1f} {t.key or '?'} E{t.energy or 0:.0f}):" if t else "to start:"
        return head + "\n" + "\n".join(s.row() for s in sug)

    def dj_transition(self, style: str = "auto", bars: int | None = None, from_deck: int | None = None,
                      to_deck: int | None = None) -> str:
        if self._mix_thread and self._mix_thread.is_alive():
            return "a transition is already running"
        ms, cur = self._current()
        out = from_deck or (cur.deck if cur else 1)
        inc = to_deck or (2 if out == 1 else 1)
        d_out, d_in = ms.decks[out - 1], ms.decks[inc - 1]
        if not d_in.loaded:
            return f"deck {inc} is empty: load a track first (dj_load or dj_suggest)"
        jump = False
        if d_out.bpm and d_in.file_bpm:
            pct, _ = selector.tempo_match(d_out.bpm, d_in.file_bpm)
            jump = abs(pct) > 0.08
        if style == "auto":
            style = transitions.choose_style(self.ap.style_history, jump,
                                             d_out.track.genre if d_out.track else "",
                                             d_in.track.genre if d_in.track else "", self.be.features,
                                             taste=self.ap.taste)
        self.be.prepare_style(style)
        plan = transitions.build(style, self.be, out, inc, bars, self.ap.s.fx_unit, d_out.spb)
        if plan.sync and not jump:
            self.be.action(inc, "sync")
        if not d_in.playing:
            self.be.set_param(inc, "volume", 0.0)
        stop = threading.Event()
        d_now = self.be.status().decks[out - 1]
        wait = transitions.wait_for_bar(d_now, self.be.time_scale)
        self.ap.style_history.append(style)
        self.ap.log(f"manual {style}: deck {out} -> {inc}")

        def run():
            transitions.run_plan(plan, self.be, out, time.monotonic() + wait, stop,
                                 on_step=lambda s: self.ap.log(f"  {style}: {s}"))
            self.be.set_param(inc, "volume", 1.0)
            settle_tempo(self.be, inc)
            self.ap.current_deck = inc
            if d_out.track and d_in.track:
                self.ap.last_mix = (d_out.track, d_in.track, style)

        self._mix_thread = threading.Thread(target=run, daemon=True)
        self._mix_thread.start()
        secs = plan.beats * d_out.spb
        return f"{style} from deck {out} to {inc}: {plan.beats:g} beats (~{secs:.0f}s). {plan.description}"

    def dj_autopilot(self, action: str, ref: str | None = None, flow: str | None = None,
                     genres: str | None = None, styles: str | None = None, bars: int | None = None,
                     max_play: float | None = None, style: str | None = None, moment: str | None = None) -> str:
        ap = self.ap
        if moment and action in ("on", "set"):
            ap.set_moment(moment)
        if action == "on":
            self._apply(flow, genres, styles, bars, max_play)
            return ap.start() + " | " + ap.status_text()
        if action == "off":
            return ap.stop()
        if action == "next":
            return ap.mix_now(style)
        if action == "queue":
            t = self.lib.get(ref or "")
            return ap.enqueue(t) if t else "track not found"
        if action == "clear":
            ap.queue.clear()
            return "queue cleared"
        if action == "set":
            self._apply(flow, genres, styles, bars, max_play)
            return ap.status_text()
        recent = [e.text for e in list(ap.events)[-6:]]
        return ap.status_text() + ("\n" + "\n".join(recent) if recent else "")

    def _apply(self, flow, genres, styles, bars, max_play) -> None:
        s = self.ap.s
        if flow:
            if flow not in selector.FLOWS:
                raise ValueError(f"flow must be one of {', '.join(selector.FLOWS)}")
            s.flow = flow
        if genres is not None:
            s.genres = [g.strip() for g in genres.split(",") if g.strip()]
        if styles is not None:
            bad = [x for x in styles.split(",") if x.strip() and x.strip() not in transitions.STYLES]
            if bad:
                raise ValueError(f"unknown styles {bad}")
            s.styles = [x.strip() for x in styles.split(",") if x.strip()]
        if bars:
            s.bars = int(bars)
        if max_play is not None:
            s.max_play = float(max_play) or None

    def dj_vote(self, rate: str, ref: str | None = None) -> str:
        taste = self.ap.taste
        if taste is None:
            return "votes are not available"
        if rate == "status":
            return taste.text()
        if rate in ("never", "allow"):
            t = self.lib.get(ref or "") if ref else None
            if not t:
                return "track not found"
            taste.never_play(t, undo=rate == "allow")
            if rate == "never" and self.ap.next_track and self.ap.next_track.path == t.path:
                self.ap._unprepare()
            return f"{t.label}: {'will not play' if rate == 'never' else 'allowed again'}"
        if rate not in ("good", "bad", "bad_pair"):
            return "rate must be good, bad, bad_pair, never, allow or status"
        if not self.ap.last_mix:
            return "no transition to vote on yet"
        a, b, style = self.ap.last_mix
        taste.vote(a, b, style, rate == "good", bad_pair=rate == "bad_pair")
        return f"saved: {a.label} -> {b.label} [{style}] {rate}"

    def dj_analyze(self, scope: str = "missing", limit: int | None = None) -> str:
        from . import analysis

        st = self._analysis
        if scope == "status":
            return (f"analysis {'running' if st['running'] else 'idle'}: {st['done']}/{st['total']} done"
                    + (f", {len(st['errors'])} errors" if st["errors"] else ""))
        if st["running"]:
            return "analysis already running: " + self.dj_analyze("status")
        if not analysis.available():
            return 'analysis needs librosa: pip install "mcp-dj[analysis]"'
        tracks = self.lib.tracks
        if scope == "missing":
            paths = [t.path for t in tracks if "librosa" not in t.analyzed]
        elif scope == "all":
            paths = [t.path for t in tracks]
        else:
            t = self.lib.get(scope)
            if not t:
                return "track not found"
            paths = [t.path]
        if limit:
            paths = paths[:limit]
        st.update(running=True, done=0, total=len(paths), errors=[])

        def prog(done, total, _el):
            st["done"] = done

        def run():
            try:
                _, errs = analysis.analyze_many(paths, self.lib.cache, skip_done=(scope != "all"), progress=prog)
                st["errors"] = errs
            finally:
                st["running"] = False
                self.lib.refresh(force=True)

        threading.Thread(target=run, daemon=True).start()
        return f"analyzing {len(paths)} tracks in the background; ask dj_analyze scope=status"

    def dj_raw(self, command: str) -> str:
        return self.be.raw(command)


def key_help() -> str:
    return "Camelot: same number = same key family; +-1 or A<->B with the same number mix well. " + \
        " ".join(f"{c}={keys.name(c)}" for c in ("8A", "8B", "9A", "5A"))
