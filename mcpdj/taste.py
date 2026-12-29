"""What the person likes, learned from votes.

Two sources, both optional:
  * dj-auto (the companion program): its votes, its "these two don't go together" pairs and its
    beat analysis (exact downbeats). Its folder is only read, unless `teach` is on: then the
    votes given here are also added to its memory, so both programs learn from every vote.
  * votes given here with dj_vote, stored in this program's own JSON-lines file.

With few votes the answers stay close to the average, so two votes can't take over.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path

GOOD = {"buena", "muy buena", "good"}
PRIOR = 6            # imaginary votes at the average, per style
SURE = 0.6           # dj-auto's own confidence needed to trust where the "one" is
OURS = "mixxx"       # session name of our votes inside dj-auto's memory
MIN_PAIR = 4         # votes needed before saying two genres don't mix
# dj-auto technique -> nearest style here
TECHNIQUES = {
    "cambio de bajo": "bass_swap",
    "eco y salida": "echo_out",
    "loop que se acorta": "loop_roll",
    "corte en el uno": "cut",
    "fusion por pistas": "blend",
    "fusion con la voz de a": "stem_swap",
}
# the way back, with dj-auto's own spelling
TEACH = {
    "bass_swap": "cambio de bajo", "echo_out": "eco y salida", "loop_roll": "loop que se acorta",
    "cut": "corte en el uno", "blend": "fusión por pistas", "stem_swap": "fusión con la voz de A",
}
# dj-auto measures its own audio; Mixxx's is not measured. These are the values its model reads as "no opinion".
UNMEASURED = {"beats": 16, "factores": {}, "separacion_ms": 10.0, "salto_db": 2.0, "voces": 0.5, "receta": {}}


def plain(s: str) -> str:
    """Lower case without accents: 'Reggaetón' == 'reggaeton'."""
    return "".join(c for c in unicodedata.normalize("NFD", (s or "").lower())
                   if unicodedata.category(c) != "Mn").strip()


def read_jsonl(p: Path) -> list[dict]:
    """Skips broken lines (a power cut can leave half a line)."""
    out = []
    try:
        text = p.read_text("utf-8", errors="replace")
    except OSError:
        return out
    for line in text.split("\n"):
        try:
            x = json.loads(line) if line.strip() else None
        except ValueError:
            continue
        if isinstance(x, dict):
            out.append(x)
    return out


def append_jsonl(p: Path, rows: list[dict]) -> None:
    """One single write; starts a new line if a power cut left the last one half written."""
    with p.open("ab+") as f:
        broken = False
        if f.seek(0, os.SEEK_END):
            f.seek(-1, os.SEEK_END)
            broken = f.read(1) != b"\n"
        f.write(b"\n" * broken + "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in rows).encode())
        f.flush()
        os.fsync(f.fileno())


def pair(a: str, b: str) -> frozenset:
    return frozenset((a, b))


class Taste:
    def __init__(self, votes_file: str | Path | None = None, djauto: str | Path | None = None,
                 djauto_data: str | Path | None = None, teach: bool = False):
        self.file = Path(votes_file) if votes_file else None
        self.program = Path(djauto) if djauto else None
        self.data = Path(djauto_data) if djauto_data else self.program
        self.teach = teach
        self._lock = threading.Lock()
        self.reload()
        self._teach_djauto()

    # ------------------------------------------------------------ reading
    def _stamp(self) -> tuple:
        files = [self.file]
        if self.data:
            files += [self.data / "biblioteca/biblioteca.sqlite", self.data / "evaluacion/escuchas.jsonl",
                      self.data / "evaluacion/parejas.jsonl"]
        return tuple(f.stat().st_mtime_ns if f and f.exists() else 0 for f in files)

    def refresh(self) -> None:
        if self._stamp() != self._read_at:
            self.reload()

    def reload(self) -> None:
        self._read_at = self._stamp()
        styles: dict[str, list[int]] = {}
        genres: dict[frozenset, list[int]] = {}
        banned_pairs: set[frozenset] = set()
        never: set[str] = set()
        total = 0

        def add(table, key, good):
            row = table.setdefault(key, [0, 0])
            row[0] += bool(good)
            row[1] += 1

        for technique, gs, good in self._djauto_votes():
            total += 1
            st = TECHNIQUES.get(plain(technique))
            if st:
                add(styles, st, good)
            if len(gs) == 2 and all(gs):
                add(genres, pair(plain(gs[0]), plain(gs[1])), good)
        for x in read_jsonl(self.file) if self.file else []:
            kind = x.get("kind")
            if kind == "vote":
                total += 1
                if not x.get("bad_pair"):        # a bad pair is not the style's fault
                    add(styles, x.get("style", ""), x.get("good"))
                gs = x.get("genres") or []
                if len(gs) == 2 and all(gs):
                    add(genres, pair(plain(gs[0]), plain(gs[1])), x.get("good"))
                if x.get("bad_pair"):
                    banned_pairs.add(pair(*x["paths"]))
            elif kind == "never":
                (never.discard if x.get("undo") else never.add)(x["path"])
        self.styles, self.genres, self.total = styles, genres, total
        self.banned_pairs = banned_pairs
        self.never = never
        self.grid = self._djauto_grid()
        self._add_djauto_pairs()

    def _djauto_votes(self):
        if not self.program:
            return
        seen: dict[tuple, tuple] = {}
        base = self.program / "src/dj_auto/motor/base_votos.jsonl"
        for x in read_jsonl(base) + read_jsonl(self.data / "evaluacion/escuchas.jsonl"):
            if x.get("sesion") == OURS:      # ours: already counted from our own file
                continue
            if x.get("reservada") or x.get("rescate") or not x.get("nota"):
                continue
            m = x.get("mezcla") or {}
            tech = m.get("tecnica") or re.sub(r"^\d+-|\.wav$", "", x.get("archivo", "")).replace("-", " ")
            # the last vote on a mix is the one that counts
            seen[x.get("sesion"), x.get("archivo")] = (tech, m.get("generos") or x.get("generos") or [],
                                                       x["nota"] in GOOD)
        yield from seen.values()

    def _djauto_grid(self) -> dict[str, dict]:
        """dj-auto's beat analysis by absolute path: bpm, first downbeat and genre."""
        out: dict[str, dict] = {}
        self._by_djauto_id: dict[str, str] = {}
        db = self.data / "biblioteca/biblioteca.sqlite" if self.data else None
        if not db or not db.exists():
            return out
        try:
            con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
            con.row_factory = sqlite3.Row
            rows = con.execute("SELECT * FROM canciones").fetchall()
            con.close()
        except sqlite3.Error:
            return out
        music = self.data / "musica"
        for r in rows:
            r = dict(r)
            try:
                beats, ones = json.loads(r["tiempos"]), json.loads(r["unos"])
            except (ValueError, TypeError):
                continue
            rel = Path(r["ruta"])
            path = os.path.realpath(rel if rel.is_absolute() else music / rel)
            down = next((t for t, u in zip(beats, ones) if u), None)
            genre = r.get("genero") or (rel.parts[0] if not rel.is_absolute() and len(rel.parts) > 1 else "")
            # hand corrections move the count in ways only dj-auto knows how to apply
            trusted = r.get("correcciones") in (None, "", "[]") and r.get("veredicto") != "mal"
            sure = trusted and float(r.get("confianza_uno") or 0) >= SURE
            out[path] = {"bpm": float(r["bpm"] or 0), "genre": genre,
                         "downbeat": float(down) if down is not None and sure else None,
                         "beat": float(beats[0]) if beats and trusted else None}
            self._by_djauto_id[r["id"]] = path
        return out

    def _add_djauto_pairs(self) -> None:
        if not self.data:
            return
        state: dict[frozenset, bool] = {}
        for x in read_jsonl(self.data / "evaluacion/parejas.jsonl"):
            ids = x.get("ids") or []
            if len(ids) == 2:
                state[pair(*ids)] = not x.get("quitada")
        for ids, on in state.items():
            paths = [self._by_djauto_id.get(i) for i in ids]
            if on and all(paths) and len(paths) == 2:
                self.banned_pairs.add(pair(*paths))

    # ------------------------------------------------------------ writing
    def _write(self, row: dict) -> None:
        if not self.file:
            return
        with self._lock:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            with self.file.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"at": time.time(), **row}, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
        self.reload()
        self._teach_djauto()

    def _teach_djauto(self) -> None:
        """Adds to dj-auto's memory the votes it doesn't have yet. Never edits or removes what is there."""
        if not (self.teach and self.data and self.file):
            return
        ev = self.data / "evaluacion"
        if not (ev / "escuchas.jsonl").exists():     # it seeds this file itself, and only if it doesn't exist
            return
        ids = {path: i for i, path in self._by_djauto_id.items()}
        try:
            with self._lock:
                known = {x.get("archivo") for x in read_jsonl(ev / "escuchas.jsonl") if x.get("sesion") == OURS}
                measures, votes, pairs = [], [], []
                for x in read_jsonl(self.file):
                    if x.get("kind") != "vote":
                        continue
                    tech = TEACH.get(x["style"], "mixxx " + x["style"].replace("_", " "))
                    key = {"sesion": OURS, "archivo": f"{round(x['at'] * 1000)}-{tech.replace(' ', '-')}.wav"}
                    if key["archivo"] in known:
                        continue
                    when = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(x["at"]))
                    a, b = (Path(p).stem for p in x["paths"])
                    both = [ids[p] for p in x["paths"] if p in ids]
                    both = both if len(both) == 2 else []
                    measures.append({**key, "mezcla": {"tecnica": tech, **UNMEASURED, "generos": x.get("genres") or []}})
                    votes.append({"fecha": when, **key, "nota": "buena" if x.get("good") else "mala", "comentario": "",
                                  "errores": [], "a": a, "b": b, "ids": both})
                    if x.get("bad_pair") and both:
                        pairs.append({"fecha": when, "ids": both, "a": a, "b": b, "generos": x.get("genres") or []})
                # the vote goes last: it is what marks the rest as done
                for name, rows in (("aprendizaje", measures), ("parejas", pairs), ("escuchas", votes)):
                    if rows:
                        append_jsonl(ev / f"{name}.jsonl", rows)
        except OSError:                              # read-only or full disk: the vote is safe in our own file
            pass

    def vote(self, a, b, style: str, good: bool, bad_pair: bool = False) -> None:
        self._write({"kind": "vote", "style": style, "good": good, "bad_pair": bad_pair,
                     "paths": [os.path.realpath(a.path), os.path.realpath(b.path)], "genres": [a.genre, b.genre]})

    def never_play(self, track, undo: bool = False) -> None:
        self._write({"kind": "never", "path": os.path.realpath(track.path), "undo": undo})

    # ------------------------------------------------------------ answers
    def average(self) -> float:
        g, n = (sum(v[i] for v in self.styles.values()) for i in (0, 1))
        return g / n if n else 0.5

    def style_factor(self, style: str) -> float:
        """1 = as liked as the average. Squared so clear preferences are noticed."""
        avg = self.average()
        g, n = self.styles.get(style, (0, 0))
        return (((g + PRIOR * avg) / (n + PRIOR)) / avg) ** 2 if avg else 1.0

    def genre_clash(self, a: str, b: str) -> float:
        """0 = fine or unknown .. 1 = these two genres were never liked together."""
        a, b = plain(a), plain(b)
        if not a or not b or a == b:
            return 0.0
        g, n = self.genres.get(pair(a, b), (0, 0))
        return max(0.0, 1 - 2 * g / n) if n >= MIN_PAIR else 0.0

    def bad_pair(self, a: str, b: str) -> bool:
        return bool(self.banned_pairs) and pair(os.path.realpath(a), os.path.realpath(b)) in self.banned_pairs

    def is_never(self, path: str) -> bool:
        return bool(self.never) and os.path.realpath(path) in self.never

    def enrich(self, t) -> None:
        """Put dj-auto's beat analysis on a library track. Its downbeat is a real bar start."""
        g = self.grid.get(os.path.realpath(t.path)) if self.grid else None
        if not g:
            return
        if g["downbeat"] is not None:
            t.first_beat, t.downbeat = g["downbeat"], True
        elif t.first_beat is None:
            t.first_beat = g["beat"]
        if not t.bpm and g["bpm"]:
            t.bpm = g["bpm"]
        t.genre = t.genre or g["genre"]
        t.analyzed = (t.analyzed + "+" if t.analyzed else "") + "djauto"

    def text(self) -> str:
        if not self.total:
            return "no votes yet: use dj_vote after a transition"
        st = ", ".join(f"{k} {g}/{n}" for k, (g, n) in sorted(self.styles.items(), key=lambda x: -x[1][0] / x[1][1]))
        bad = ", ".join("+".join(sorted(k)) + f" {g}/{n}" for k, (g, n) in self.genres.items()
                        if len(k) == 2 and n >= MIN_PAIR and g / n < 0.25)
        return (f"{self.total} votes; liked by style: {st}" + (f"; genres that clash: {bad}" if bad else "")
                + f"; bad pairs {len(self.banned_pairs)}; never-play {len(self.never)}; "
                f"tracks with dj-auto beats {len(self.grid)}")
