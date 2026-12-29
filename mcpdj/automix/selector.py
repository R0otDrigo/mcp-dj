"""Pick the next track: tempo, harmonic key (Camelot), energy flow, genre, freshness."""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from .. import keys
from ..library import Track, fold

FLOWS = {
    # name: energy change wanted per track
    "steady": 0.0,
    "warmup": +0.5,
    "peak": +0.2,
    "cooldown": -0.6,
    "wave": None,      # alternate up and down
}

FAR_TEMPO = 0.145


@dataclass
class Context:
    flow: str = "steady"
    genres: list[str] = field(default_factory=list)   # only these genres (empty = any)
    avoid: set[str] = field(default_factory=set)       # paths already played
    recent_artists: list[str] = field(default_factory=list)
    max_tempo_change: float = 0.08                     # 8 % is about what sync handles cleanly
    allow_tempo_jumps: bool = True                     # allow genre/tempo changes with cut/echo styles
    step: int = 0
    energy: tuple[float, float] | None = None          # preferred range (moment of the event)
    taste: object = None                               # mcpdj.taste.Taste


@dataclass
class Suggestion:
    track: Track
    score: float
    tempo_pct: float            # tempo change needed (fraction, after half/double)
    bpm_factor: float           # 0.5, 1 or 2
    key_rel: str
    reasons: str

    @property
    def needs_jump(self) -> bool:
        return abs(self.tempo_pct) > 0.08

    def row(self) -> str:
        t = self.track
        e = f" E{t.energy:.0f}" if t.energy is not None else ""
        return (f"{t.id} | {t.label} | {t.bpm:.1f} {t.key or '?'}{e} | "
                f"{self.score:.2f} ({self.reasons})")


def tempo_match(cur_bpm: float, cand_bpm: float) -> tuple[float, float]:
    """Smallest relative tempo change, allowing half/double time. Returns (pct, factor)."""
    if not cur_bpm or not cand_bpm:
        return 0.0, 1.0
    best = (9.9, 1.0)
    for f in (0.5, 1.0, 2.0):
        pct = (cand_bpm * f - cur_bpm) / cur_bpm
        if abs(pct) < abs(best[0]):
            best = (pct, f)
    return best


def target_energy(cur: float, ctx: Context) -> float:
    d = FLOWS.get(ctx.flow, 0.0)
    if d is None:
        d = 0.8 if ctx.step % 2 == 0 else -0.8
    return max(1.0, min(10.0, cur + d))


def score(cur: Track | None, cur_bpm: float, cand: Track, ctx: Context) -> Suggestion | None:
    if cand.path in ctx.avoid or (cur and cand.path == cur.path):
        return None
    if ctx.taste and (ctx.taste.is_never(cand.path) or (cur and ctx.taste.bad_pair(cur.path, cand.path))):
        return None
    if ctx.genres:
        hay = fold(f"{cand.genre} {cand.path}")   # genre tag or a folder named after it
        if not any(fold(g) in hay for g in ctx.genres):
            return None
    pct, factor = tempo_match(cur_bpm, cand.bpm)
    if abs(pct) > ctx.max_tempo_change and not ctx.allow_tempo_jumps:
        return None
    if cand.bpm:
        s_tempo = max(0.0, 1 - abs(pct) / ctx.max_tempo_change) if abs(pct) <= ctx.max_tempo_change \
            else max(0.0, 0.3 - abs(pct))
    else:
        s_tempo = 0.4
    cur_key = cur.key if cur else None
    s_key = keys.compat(cur_key, cand.key)
    rel = keys.relation(cur_key, cand.key)
    ce = cur.energy if cur and cur.energy is not None else 5.0
    te = target_energy(ce, ctx)
    s_energy = max(0.0, 1 - abs((cand.energy or 5.0) - te) / 4)
    if cur and cur.genre and cand.genre:
        s_genre = 1.0 if fold(cur.genre) == fold(cand.genre) else 0.55
    else:
        s_genre = 0.7
    s_extra = 0.03 * min(5, cand.rating)
    if cand.artist and cand.artist in ctx.recent_artists[-3:]:
        s_extra -= 0.15
    total = 0.32 * s_tempo + 0.30 * s_key + 0.20 * s_energy + 0.15 * s_genre + s_extra
    clash = ctx.taste.genre_clash(cur.genre, cand.genre) if ctx.taste and cur else 0.0
    total -= 0.25 * clash
    if ctx.energy and cand.energy is not None:
        lo, hi = ctx.energy
        total -= 0.12 * max(0.0, lo - cand.energy, cand.energy - hi)
    if abs(pct) > FAR_TEMPO:
        total -= 0.10          # hardly any style makes these sound good
    bits = [f"tempo {pct * 100:+.1f}%" + (f" x{factor:g}" if factor != 1 else ""), f"key {rel}"]
    if cand.energy is not None:
        bits.append(f"E{cand.energy - ce:+.0f}")
    if s_genre < 1 and cand.genre:
        bits.append(f"to {cand.genre}")
    if clash:
        bits.append("genres rarely liked together")
    return Suggestion(cand, round(total, 3), pct, factor, rel, ", ".join(bits))


def suggest(cur: Track | None, cur_bpm: float, pool: list[Track], ctx: Context, n: int = 5,
            jitter: float = 0.0, seed: int | None = None) -> list[Suggestion]:
    rng = random.Random(seed)
    out = []
    for cand in pool:
        s = score(cur, cur_bpm, cand, ctx)
        if s:
            if jitter:
                s.score = round(s.score + rng.uniform(0, jitter), 3)
            out.append(s)
    out.sort(key=lambda s: -s.score)
    return out[:n]
