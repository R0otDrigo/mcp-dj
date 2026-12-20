"""Generate small synthetic test tracks (kick, hats, bass, chord) at known BPM/key.

Used only for tests and demos inside a machine without a real music library.

    python tools/make_test_tracks.py <out_dir> [seconds]
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np

SR = 44100
NOTE = {"C": 0, "C#": 1, "D": 2, "D#": 3, "E": 4, "F": 5, "F#": 6, "G": 7, "G#": 8, "A": 9, "A#": 10, "B": 11}

# (artist, title, genre, bpm, key)
TRACKS = [
    ("Demo Perreo", "Noche de Calor", "Reggaeton", 95, "Am"),
    ("Demo Perreo", "Dembow Arequipa", "Reggaeton", 96, "Em"),
    ("La Combi", "Cumbia del Misti", "Cumbia", 98, "C"),
    ("Salsa Sur", "Sabor a Yanahuara", "Salsa", 100, "Dm"),
    ("Demo Perreo", "Sin Frenos", "Reggaeton", 92, "Bm"),
    ("Electro Andino", "Volcán", "House", 124, "Fm"),
    ("Electro Andino", "Sillar", "House", 126, "Cm"),
    ("La Combi", "Chicha Neón", "Cumbia", 97, "G"),
]


def midi_hz(n: float) -> float:
    return 440.0 * 2 ** ((n - 69) / 12)


def make(bpm: float, key: str, seconds: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    minor = key.endswith("m")
    root = NOTE[key[:-1] if minor else key]
    n = int(seconds * SR)
    t = np.arange(n) / SR
    out = np.zeros(n)
    beat = 60.0 / bpm
    nbeats = int(seconds / beat)
    for b in range(nbeats):
        s = int(b * beat * SR)
        # kick
        L = min(int(0.25 * SR), n - s)
        tt = np.arange(L) / SR
        f = 50 + 90 * np.exp(-tt * 30)
        out[s:s + L] += 0.9 * np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt * 9)
        # off-beat hat
        h = s + int(beat * SR / 2)
        if h < n:
            L = min(int(0.05 * SR), n - h)
            out[h:h + L] += 0.15 * rng.standard_normal(L) * np.exp(-np.arange(L) / SR * 80)
    # chord pad + bass (root, third, fifth)
    third = 3 if minor else 4
    chord = [root + 48, root + 48 + third, root + 48 + 7, root + 60]
    for m in chord:
        out += 0.06 * np.sin(2 * np.pi * midi_hz(m) * t)
    out += 0.18 * np.sin(2 * np.pi * midi_hz(root + 36) * t) * (0.6 + 0.4 * np.sin(2 * np.pi * t / beat))
    # quiet intro/outro (8 beats) so intro/outro detection has something
    ramp = int(8 * beat * SR)
    env = np.ones(n)
    env[:ramp] = np.linspace(0.3, 1, ramp)
    env[-ramp:] = np.linspace(1, 0.3, ramp)
    out *= env
    out /= np.max(np.abs(out)) * 1.1
    return out.astype(np.float32)


def main() -> None:
    out_dir = Path(sys.argv[1])
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 75
    out_dir.mkdir(parents=True, exist_ok=True)
    import soundfile as sf

    for i, (artist, title, genre, bpm, key) in enumerate(TRACKS):
        audio = make(bpm, key, seconds, i)
        wav = out_dir / f"_{i}.wav"
        sf.write(wav, audio, SR)
        mp3 = out_dir / f"{artist} - {title}.mp3"
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-y", "-i", str(wav), "-b:a", "192k",
             "-metadata", f"artist={artist}", "-metadata", f"title={title}",
             "-metadata", f"genre={genre}", str(mp3)],
            check=True,
        )
        wav.unlink()
        print(mp3.name, bpm, key)


if __name__ == "__main__":
    main()
