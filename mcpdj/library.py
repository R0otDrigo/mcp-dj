"""Music library: read Mixxx's mixxxdb.sqlite or VirtualDJ's database.xml (read-only),
merge with our own analysis cache, search and format tracks compactly."""
from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

from . import keys

AUDIO_EXT = {".mp3", ".wav", ".flac", ".aiff", ".aif", ".m4a", ".aac", ".ogg", ".opus", ".wma"}


@dataclass
class Track:
    id: str                      # "m123" (Mixxx id), "v12" (VirtualDJ index), "f.." (folder)
    path: str
    artist: str = ""
    title: str = ""
    genre: str = ""
    bpm: float = 0.0
    key: str | None = None       # Camelot, e.g. "8A"
    duration: float = 0.0        # seconds
    rating: int = 0
    plays: int = 0
    energy: float | None = None  # 1..10 (our analysis, or a heuristic)
    loudness: float | None = None  # LUFS-ish (our analysis)
    intro: tuple[float, float] | None = None   # seconds (start, end)
    outro: tuple[float, float] | None = None
    first_beat: float | None = None
    downbeat: bool = False       # first_beat is known to be the "one" of a bar
    cues: list[tuple[str, float]] = field(default_factory=list)  # (label, seconds)
    comment: str = ""
    source: str = ""             # mixxx / virtualdj / folder
    analyzed: str = ""           # which tool filled bpm/key/energy

    @property
    def label(self) -> str:
        if self.artist and self.title:
            return f"{self.artist} - {self.title}"
        return self.title or Path(self.path).stem

    def row(self) -> str:
        """One compact line, cheap in tokens."""
        k = self.key or "?"
        e = f" E{self.energy:.0f}" if self.energy is not None else ""
        g = f" [{self.genre}]" if self.genre else ""
        return f"{self.id} | {self.label}{g} | {self.bpm:.1f} {k}{e} | {fmt_time(self.duration)}"

    def detail(self) -> dict:
        d = asdict(self)
        d["key_name"] = keys.name(self.key) if self.key else None
        return {k: v for k, v in d.items() if v not in (None, "", [], 0, 0.0) or k in ("bpm",)}


def fold(s: str) -> str:
    """Lower case without accents, so 'reggaeton' finds 'Reggaetón'."""
    return "".join(c for c in unicodedata.normalize("NFD", (s or "").lower()) if not unicodedata.combining(c))


def fmt_time(sec: float | None) -> str:
    if not sec or sec < 0:
        return "-:--"
    m, s = divmod(int(round(sec)), 60)
    return f"{m}:{s:02d}"


def default_mixxx_db() -> Path | None:
    cands = []
    if os.name == "nt":
        la = os.environ.get("LOCALAPPDATA")
        if la:
            cands.append(Path(la) / "Mixxx" / "mixxxdb.sqlite")
    home = Path.home()
    cands += [home / ".mixxx" / "mixxxdb.sqlite",
              home / ".local/share/mixxx/mixxxdb.sqlite",
              home / "Library/Containers/org.mixxx.mixxx/Data/Library/Application Support/Mixxx/mixxxdb.sqlite",
              home / "Library/Application Support/Mixxx/mixxxdb.sqlite"]
    for c in cands:
        if c.exists():
            return c
    return None


def default_vdj_db() -> Path | None:
    home = Path.home()
    cands = [home / "Documents" / "VirtualDJ" / "database.xml",
             home / "OneDrive" / "Documents" / "VirtualDJ" / "database.xml"]
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        cands.append(Path(os.environ["LOCALAPPDATA"]) / "VirtualDJ" / "database.xml")
    for c in cands:
        if c.exists():
            return c
    return None


# ---------------------------------------------------------------- readers

def read_mixxx(db_path: str | Path) -> list[Track]:
    """Read Mixxx's library without locking it (read-only URI, works while Mixxx runs)."""
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            """SELECT l.id, l.artist, l.title, l.genre, l.bpm, l.key, l.key_id, l.duration,
                      l.rating, l.timesplayed, l.samplerate, l.comment, tl.location
               FROM library l JOIN track_locations tl ON l.location = tl.id
               WHERE IFNULL(l.mixxx_deleted,0)=0 AND IFNULL(tl.fs_deleted,0)=0"""
        ).fetchall()
        cue_rows = con.execute(
            "SELECT track_id, type, position, length, hotcue, label FROM cues WHERE position >= 0"
        ).fetchall()
    finally:
        con.close()
    by_track: dict[int, list] = {}
    for c in cue_rows:
        by_track.setdefault(c["track_id"], []).append(c)
    out = []
    for r in rows:
        sr = r["samplerate"] or 44100
        t = Track(
            id=f"m{r['id']}", path=r["location"], artist=r["artist"] or "", title=r["title"] or "",
            genre=r["genre"] or "", bpm=float(r["bpm"] or 0), duration=float(r["duration"] or 0),
            rating=int(r["rating"] or 0), plays=int(r["timesplayed"] or 0), comment=r["comment"] or "",
            source="mixxx",
        )
        t.key = keys.from_mixxx_id(r["key_id"]) or keys.parse(r["key"])
        if t.bpm or t.key:
            t.analyzed = "mixxx"
        for c in by_track.get(r["id"], []):
            # Mixxx stores cue positions in interleaved stereo samples
            sec = c["position"] / (sr * 2.0)
            length = (c["length"] or 0) / (sr * 2.0)
            typ = c["type"]
            if typ == 6:  # intro
                t.intro = (round(sec, 2), round(sec + length, 2))
            elif typ == 7:  # outro
                t.outro = (round(sec, 2), round(sec + length, 2))
            elif typ == 1:
                t.cues.append((c["label"] or f"hotcue {c['hotcue'] + 1}", round(sec, 2)))
            elif typ == 2:
                t.cues.append(("main cue", round(sec, 2)))
        out.append(t)
    return out


def read_virtualdj(xml_path: str | Path) -> list[Track]:
    """Parse VirtualDJ's database.xml (<Song FilePath><Tags/><Infos/><Scan/><Poi/></Song>)."""
    tree = ET.parse(str(xml_path))
    out = []
    for i, song in enumerate(tree.getroot().iter("Song")):
        path = song.get("FilePath", "")
        tags = song.find("Tags")
        infos = song.find("Infos")
        scan = song.find("Scan")
        t = Track(id=f"v{i}", path=path, source="virtualdj")
        if tags is not None:
            t.artist = tags.get("Author", "")
            t.title = tags.get("Title", "") or Path(path).stem
            t.genre = tags.get("Genre", "")
            try:
                t.rating = int(tags.get("Stars", "0") or 0)
            except ValueError:
                pass
            if tags.get("Bpm"):
                try:
                    t.bpm = float(tags.get("Bpm"))
                except ValueError:
                    pass
            if tags.get("Key"):
                t.key = keys.parse(tags.get("Key"))
        if infos is not None:
            try:
                t.duration = float(infos.get("SongLength", "0") or 0)
                t.plays = int(infos.get("PlayCount", "0") or 0)
            except ValueError:
                pass
        if scan is not None:
            b = scan.get("Bpm")
            if b:
                try:
                    v = float(b)
                    t.bpm = 60.0 / v if 0 < v < 5 else v  # VDJ stores seconds per beat
                except ValueError:
                    pass
            if scan.get("Key"):
                t.key = keys.parse(scan.get("Key")) or t.key
            t.analyzed = "virtualdj"
        for poi in song.findall("Poi"):
            try:
                pos = float(poi.get("Pos", "-1"))
            except ValueError:
                continue
            typ = (poi.get("Type") or "").lower()
            nm = poi.get("Name") or typ
            if typ == "beatgrid":
                t.first_beat = pos
            elif typ == "automix":
                point = (poi.get("Point") or "").lower()
                if point == "realstart":
                    t.intro = (pos, pos)
                elif point == "fadestart":
                    t.outro = (pos, t.duration or pos)
            elif typ in ("cue", "") and pos >= 0:
                t.cues.append((nm or "cue", round(pos, 2)))
        out.append(t)
    return out


def _tags(p: Path) -> dict:
    """Artist/title/genre/length/bpm/key from file tags, if mutagen is installed."""
    try:
        import mutagen
    except ImportError:
        return {}
    try:
        f = mutagen.File(str(p), easy=True)
    except Exception:  # noqa: BLE001
        return {}
    if f is None:
        return {}
    first = lambda k: (f.get(k) or [""])[0] if hasattr(f, "get") else ""  # noqa: E731
    out = {"artist": first("artist"), "title": first("title"), "genre": first("genre")}
    try:
        out["duration"] = float(f.info.length)
    except Exception:  # noqa: BLE001
        pass
    try:
        out["bpm"] = float(first("bpm") or 0)
    except ValueError:
        pass
    k = keys.parse(first("initialkey")) if "initialkey" in getattr(f, "keys", lambda: [])() else None
    if k:
        out["key"] = k
    return out


def read_folder(root: str | Path) -> list[Track]:
    out = []
    for p in sorted(Path(root).rglob("*")):
        if p.suffix.lower() in AUDIO_EXT:
            stem = p.stem
            artist, title = ("", stem)
            if " - " in stem:
                artist, title = stem.split(" - ", 1)
            t = Track(id=f"f{len(out)}", path=str(p), artist=artist, title=title, source="folder")
            tg = _tags(p)
            t.artist = tg.get("artist") or t.artist
            t.title = tg.get("title") or t.title
            t.genre = tg.get("genre", "")
            t.duration = tg.get("duration", 0.0)
            t.bpm = tg.get("bpm", 0.0) or 0.0
            t.key = tg.get("key")
            out.append(t)
    return out


# ---------------------------------------------------------------- analysis cache

class AnalysisCache:
    """Our own sidecar database with better/extra data (energy, loudness, phrases)."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._con() as con:
            con.execute(
                """CREATE TABLE IF NOT EXISTS analysis (
                     path TEXT PRIMARY KEY, mtime REAL, bpm REAL, key TEXT, energy REAL,
                     loudness REAL, first_beat REAL, intro_end REAL, outro_start REAL,
                     duration REAL, tool TEXT, at REAL)"""
            )
            con.execute(
                """CREATE TABLE IF NOT EXISTS history (
                     at REAL, path TEXT, deck INTEGER, transition TEXT)"""
            )

    def _con(self):
        return sqlite3.connect(self.path, timeout=10)

    def get_all(self) -> dict[str, dict]:
        with self._lock, self._con() as con:
            con.row_factory = sqlite3.Row
            return {r["path"]: dict(r) for r in con.execute("SELECT * FROM analysis")}

    def put(self, row: dict) -> None:
        cols = ["path", "mtime", "bpm", "key", "energy", "loudness", "first_beat", "intro_end",
                "outro_start", "duration", "tool", "at"]
        row = {**{c: None for c in cols}, **row, "at": time.time()}
        with self._lock, self._con() as con:
            con.execute(
                f"INSERT OR REPLACE INTO analysis ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                [row[c] for c in cols],
            )

    def log_play(self, path: str, deck: int, transition: str = "") -> None:
        with self._lock, self._con() as con:
            con.execute("INSERT INTO history VALUES (?,?,?,?)", (time.time(), path, deck, transition))

    def recent(self, limit: int = 30) -> list[tuple[float, str, int, str]]:
        with self._lock, self._con() as con:
            return list(con.execute("SELECT at, path, deck, transition FROM history ORDER BY at DESC LIMIT ?", (limit,)))


# ---------------------------------------------------------------- library

GENRE_ENERGY = {
    "reggaeton": 7, "dembow": 8, "perreo": 8, "trap": 6, "salsa": 7, "cumbia": 6, "bachata": 5,
    "merengue": 8, "house": 7, "techno": 8, "edm": 8, "pop": 6, "rock": 7, "balada": 3, "chill": 3,
}


class Library:
    def __init__(self, tracks_loader, cache: AnalysisCache | None = None, refresh_seconds: float = 30, taste=None):
        self._loader = tracks_loader
        self.taste = taste
        self.cache = cache
        self.refresh_seconds = refresh_seconds
        self._tracks: list[Track] = []
        self._by_id: dict[str, Track] = {}
        self._by_path: dict[str, Track] = {}
        self._loaded_at = 0.0
        self._lock = threading.Lock()

    # -- loading
    def refresh(self, force: bool = False) -> None:
        with self._lock:
            if not force and self._tracks and time.time() - self._loaded_at < self.refresh_seconds:
                return
            tracks = list(self._loader())
            if self.taste:
                self.taste.refresh()
            extra = self.cache.get_all() if self.cache else {}
            for t in tracks:
                a = extra.get(t.path)
                if a:
                    if not t.bpm and a.get("bpm"):
                        t.bpm = float(a["bpm"])
                    if not t.key and a.get("key"):
                        t.key = a["key"]
                    if a.get("energy") is not None:
                        t.energy = float(a["energy"])
                    t.loudness = a.get("loudness")
                    if t.first_beat is None:
                        t.first_beat = a.get("first_beat")
                    if not t.intro and a.get("intro_end"):
                        t.intro = (t.first_beat or 0.0, float(a["intro_end"]))
                    if not t.outro and a.get("outro_start"):
                        t.outro = (float(a["outro_start"]), t.duration or float(a["outro_start"]))
                    if not t.duration and a.get("duration"):
                        t.duration = float(a["duration"])
                    t.analyzed = (t.analyzed + "+" if t.analyzed else "") + (a.get("tool") or "mcpdj")
                if self.taste:
                    self.taste.enrich(t)
                if t.energy is None:
                    t.energy = heuristic_energy(t)
            self._tracks = tracks
            self._by_id = {t.id: t for t in tracks}
            self._by_path = {os.path.normcase(t.path): t for t in tracks}
            self._loaded_at = time.time()

    @property
    def tracks(self) -> list[Track]:
        self.refresh()
        return self._tracks

    def get(self, ref: str) -> Track | None:
        self.refresh()
        if ref in self._by_id:
            return self._by_id[ref]
        t = self._by_path.get(os.path.normcase(ref))
        if t:
            return t
        hits = self.search(ref, limit=1)
        return hits[0] if hits else None

    def by_path(self, path: str) -> Track | None:
        self.refresh()
        return self._by_path.get(os.path.normcase(path))

    # -- search
    def search(self, query: str = "", bpm: tuple[float, float] | None = None, key: str | None = None,
               genre: str | None = None, energy: tuple[float, float] | None = None,
               limit: int = 10, sort: str = "") -> list[Track]:
        """Words must all appear in artist/title/genre/comment/path. Also understands
        inline filters: bpm:90-100, key:8A, genre:salsa, energy:6-9."""
        self.refresh()
        words = []
        for tok in re.findall(r'\S+:"[^"]+"|"[^"]+"|\S+', query or ""):
            m = re.fullmatch(r"(bpm|key|genre|energy):(.+)", tok, re.I)
            if m:
                k, v = m.group(1).lower(), m.group(2).strip('"')
                if k in ("bpm", "energy"):
                    lo, _, hi = v.partition("-")
                    rng = (float(lo), float(hi or lo))
                    if k == "bpm":
                        bpm = rng
                    else:
                        energy = rng
                elif k == "key":
                    key = v
                else:
                    genre = v
            else:
                words.append(fold(tok.strip('"')))
        kc = keys.parse(key) if key else None
        res = []
        for t in self._tracks:
            hay = fold(f"{t.artist} {t.title} {t.genre} {t.comment} {Path(t.path).name}")
            if any(w not in hay for w in words):
                continue
            if bpm and not (bpm[0] - 0.05 <= t.bpm <= bpm[1] + 0.05):
                continue
            if kc and t.key != kc:
                continue
            if genre and fold(genre) not in fold(t.genre):
                continue
            if energy and (t.energy is None or not (energy[0] <= t.energy <= energy[1])):
                continue
            res.append(t)
        if sort in ("bpm", "energy", "duration", "rating", "plays"):
            res.sort(key=lambda t: getattr(t, sort) or 0)
        else:
            res.sort(key=lambda t: t.label.lower())
        return res[: max(1, limit)]

    def stats(self) -> str:
        ts = self.tracks
        if not ts:
            return "library empty"
        analyzed = sum(1 for t in ts if t.bpm and t.key)
        genres: dict[str, int] = {}
        for t in ts:
            g = (t.genre or "?").strip() or "?"
            genres[g] = genres.get(g, 0) + 1
        top = ", ".join(f"{g}:{n}" for g, n in sorted(genres.items(), key=lambda x: -x[1])[:8])
        bpms = sorted(t.bpm for t in ts if t.bpm)
        rng = f"{bpms[0]:.0f}-{bpms[-1]:.0f}" if bpms else "?"
        return f"{len(ts)} tracks, {analyzed} with bpm+key, bpm {rng}, genres {top}"


def heuristic_energy(t: Track) -> float:
    g = fold(t.genre)
    base = next((v for k, v in GENRE_ENERGY.items() if k in g), 5)
    if t.bpm:
        b = t.bpm if t.bpm >= 70 else t.bpm * 2
        base += max(-2, min(2, (b - 110) / 20))
    return float(max(1, min(10, round(base, 1))))


def merged_loader(*loaders) -> Iterable[Track]:
    def load():
        out, seen = [], set()
        for ld in loaders:
            for t in ld():
                k = os.path.realpath(t.path)
                if k in seen:
                    continue  # same file in Mixxx's database and in a folder: the first loader wins
                seen.add(k)
                if t.source == "folder":
                    t.id = f"f{len(out)}"  # ids restart in every folder
                out.append(t)
        return out
    return load
