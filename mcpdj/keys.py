"""Musical keys: parse any notation, convert to Camelot, score harmonic compatibility."""
from __future__ import annotations

import re

# Mixxx ChromaticKey enum (same numbers are used by the library column key_id
# and by the [ChannelN],key control): 1..12 major C..B, 13..24 minor Cm..Bm.
_NOTES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
_ALIASES = {
    "C": 0, "B#": 0, "C#": 1, "DB": 1, "D": 2, "D#": 3, "EB": 3, "E": 4, "FB": 4,
    "F": 5, "E#": 5, "F#": 6, "GB": 6, "G": 7, "G#": 8, "AB": 8, "A": 9,
    "A#": 10, "BB": 10, "B": 11, "CB": 11,
}
# Camelot number for each pitch class
_CAM_MAJOR = {0: 8, 7: 9, 2: 10, 9: 11, 4: 12, 11: 1, 6: 2, 1: 3, 8: 4, 3: 5, 10: 6, 5: 7}
_CAM_MINOR = {9: 8, 4: 9, 11: 10, 6: 11, 1: 12, 8: 1, 3: 2, 10: 3, 5: 4, 0: 5, 7: 6, 2: 7}
_MAJOR_FROM_CAM = {v: k for k, v in _CAM_MAJOR.items()}
_MINOR_FROM_CAM = {v: k for k, v in _CAM_MINOR.items()}


def from_mixxx_id(key_id: int | float | None) -> str | None:
    """Mixxx key enum -> Camelot ('8A')."""
    if key_id is None:
        return None
    k = int(key_id)
    if 1 <= k <= 12:
        return f"{_CAM_MAJOR[k - 1]}B"
    if 13 <= k <= 24:
        return f"{_CAM_MINOR[k - 13]}A"
    return None


def to_mixxx_id(camelot: str | None) -> int:
    c = parse(camelot)
    if not c:
        return 0
    n, mode = int(c[:-1]), c[-1]
    if mode == "B":
        return _MAJOR_FROM_CAM[n] + 1
    return _MINOR_FROM_CAM[n] + 13


def parse(text: str | None) -> str | None:
    """Parse '8A', '08A', 'Am', 'A min', 'A minor', 'F#', 'Gbm', '1m'/'1d' (Open Key) -> Camelot."""
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    m = re.fullmatch(r"0?(1[0-2]|[1-9])\s*([ABab])", s)
    if m:
        return f"{int(m.group(1))}{m.group(2).upper()}"
    m = re.fullmatch(r"0?(1[0-2]|[1-9])\s*([mdMD])", s)  # Open Key: 1d = C major = 8B
    if m:
        n = int(m.group(1))
        cam = ((n + 6) % 12) + 1
        return f"{cam}{'A' if m.group(2).lower() == 'm' else 'B'}"
    m = re.fullmatch(r"([A-Ga-g])\s*([#b♯♭]?)\s*(m|min|minor|maj|major|M)?", s)
    if not m:
        return None
    note = (m.group(1) + m.group(2).replace("♯", "#").replace("♭", "b")).upper()
    pc = _ALIASES.get(note)
    if pc is None:
        return None
    mode = m.group(3) or ""
    minor = mode in ("m", "min", "minor")
    return f"{(_CAM_MINOR if minor else _CAM_MAJOR)[pc]}{'A' if minor else 'B'}"


def name(camelot: str | None) -> str:
    """Camelot -> musical name ('8A' -> 'Am')."""
    c = parse(camelot)
    if not c:
        return "?"
    n, mode = int(c[:-1]), c[-1]
    if mode == "A":
        return _NOTES[_MINOR_FROM_CAM[n]] + "m"
    return _NOTES[_MAJOR_FROM_CAM[n]]


def shift(camelot: str, semitones: int) -> str:
    """Key after pitch-shifting by `semitones` (one semitone = 7 steps on the wheel)."""
    c = parse(camelot)
    if not c:
        return camelot
    n, mode = int(c[:-1]), c[-1]
    return f"{((n - 1 + 7 * semitones) % 12) + 1}{mode}"


def compat(a: str | None, b: str | None) -> float:
    """Harmonic compatibility 0..1 between two Camelot keys.

    1.0 same key; 0.9 adjacent (+-1) or relative major/minor; 0.75 energy boost (+2)
    or diagonal (+1 and mode change); 0.5 when unknown; lower otherwise.
    """
    ca, cb = parse(a), parse(b)
    if not ca or not cb:
        return 0.5
    na, ma = int(ca[:-1]), ca[-1]
    nb, mb = int(cb[:-1]), cb[-1]
    d = (nb - na) % 12
    dist = min(d, 12 - d)
    if ma == mb:
        if dist <= 3:
            return (1.0, 0.9, 0.75, 0.4)[dist]
        return 0.5 if d in (5, 7) else 0.15  # +-1 semitone: fixable with key shift
    if dist == 0:
        return 0.9
    if dist == 1:
        return 0.7
    return 0.1


def relation(a: str | None, b: str | None) -> str:
    ca, cb = parse(a), parse(b)
    if not ca or not cb:
        return "unknown"
    na, ma = int(ca[:-1]), ca[-1]
    nb, mb = int(cb[:-1]), cb[-1]
    d = (nb - na) % 12
    if ma == mb:
        return {0: "same", 1: "+1", 11: "-1", 2: "+2 boost", 10: "-2",
                7: "+1 semitone", 5: "-1 semitone"}.get(d, "clash")
    if d == 0:
        return "relative"
    if d in (1, 11):
        return "diagonal"
    return "clash"
