"""Optional audio analysis with open-source tools (librosa + numpy).

Fills what the DJ program doesn't give: energy (1..10), loudness, first beat,
intro end and outro start. Can also re-estimate BPM and key when they're missing.

Install with:  pip install "mcp-dj[analysis]"
"""
from __future__ import annotations

import os
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from . import keys

# Krumhansl-Kessler key profiles
_MAJ = [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
_MIN = [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]
_PC = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def available() -> bool:
    try:
        import librosa  # noqa: F401
        import numpy  # noqa: F401
        return True
    except Exception:
        return False


def estimate_key(chroma_mean) -> str:
    import numpy as np

    best, best_r = None, -2.0
    for i in range(12):
        for prof, minor in ((_MAJ, False), (_MIN, True)):
            r = float(np.corrcoef(chroma_mean, np.roll(prof, i))[0, 1])
            if r > best_r:
                best_r, best = r, _PC[i] + ("m" if minor else "")
    return keys.parse(best) or "?"


def fold_bpm(bpm: float, lo: float = 70, hi: float = 180) -> float:
    while bpm and bpm < lo:
        bpm *= 2
    while bpm > hi:
        bpm /= 2
    return bpm


def tempo_and_phase(onset_env, sr: int, hop: int = 512, phase_env=None) -> tuple[float, float]:
    """Tempo by autocorrelation of the onset envelope (with a soft prior around 110 BPM)
    and the first beat by the best phase of a pulse train. Pure numpy, no numba."""
    import numpy as np

    o = onset_env - onset_env.mean()
    fps = sr / hop
    ac = np.correlate(o, o, mode="full")[len(o) - 1:]
    best_bpm, best_s = 120.0, -np.inf
    for bpm in np.arange(70.0, 180.0, 0.25):
        lag = fps * 60.0 / bpm
        i = int(lag)
        frac = lag - i
        if i + 1 >= len(ac):
            continue
        v = (1 - frac) * ac[i] + frac * ac[i + 1]
        # reward 2x lag too (bars) and prefer the common DJ range
        j = int(2 * lag)
        if j + 1 < len(ac):
            v += 0.5 * ac[j]
        prior = np.exp(-0.5 * (np.log2(bpm / 110.0) / 0.9) ** 2)
        if v * prior > best_s:
            best_s, best_bpm = v * prior, bpm
    # refine tempo and phase together with a pulse-train (comb) score
    env = np.maximum(onset_env if phase_env is None else phase_env, 0)
    best = (-1.0, best_bpm, 0.0)
    for bpm in np.arange(best_bpm * 0.97, best_bpm * 1.03, 0.02):
        period = fps * 60.0 / bpm
        for ph in np.arange(0, period, 0.5):
            pos = np.rint(np.arange(ph, len(env) - 1, period)).astype(int)
            sc = env[pos].mean()
            if sc > best[0]:
                best = (sc, bpm, ph)
    _, best_bpm, ph = best
    return float(best_bpm), float(ph / fps)


def analyze_file(path: str, max_seconds: float = 240) -> dict:
    """Return a row for AnalysisCache. Raises on unreadable files."""
    import librosa
    import numpy as np

    y, sr = librosa.load(path, sr=22050, mono=True, duration=max_seconds)
    if y.size == 0:
        raise ValueError("empty audio")
    duration = librosa.get_duration(path=path)
    onset_env = librosa.onset.onset_strength(y=y, sr=sr)
    # kicks/bass sit below ~150 Hz: their onsets mark the beat better than hi-hats
    low_env = librosa.onset.onset_strength(y=y, sr=sr, fmax=150, n_mels=24)
    bpm, first_beat = tempo_and_phase(onset_env, sr, phase_env=low_env)
    bpm = fold_bpm(bpm)
    chroma = librosa.feature.chroma_cqt(y=y, sr=sr)
    key = estimate_key(chroma.mean(axis=1))
    rms = librosa.feature.rms(y=y)[0]
    loud_db = float(20 * np.log10(np.mean(rms) + 1e-9))
    onsets = librosa.onset.onset_detect(onset_envelope=onset_env, sr=sr, units="time")
    onset_rate = len(onsets) / (len(y) / sr)
    centroid = float(np.mean(librosa.feature.spectral_centroid(y=y, sr=sr)))
    # energy: loudness, rhythmic density, brightness, tempo -> 1..10
    e = (
        0.45 * np.interp(loud_db, [-32, -8], [0, 10])
        + 0.25 * np.interp(onset_rate, [0.5, 6], [0, 10])
        + 0.15 * np.interp(centroid, [800, 3500], [0, 10])
        + 0.15 * np.interp(bpm, [70, 140], [0, 10])
    )
    energy = float(np.clip(round(e, 1), 1, 10))
    # intro end / outro start: where the smoothed RMS crosses 70 % of its median
    hop_t = 512 / sr
    k = max(1, int(4 / hop_t))
    smooth = np.convolve(rms, np.ones(k) / k, mode="same")
    thr = 0.7 * np.median(smooth)
    above = np.where(smooth >= thr)[0]
    intro_end = float(above[0] * hop_t) if len(above) else None
    outro_start = float(above[-1] * hop_t) if len(above) else None
    if outro_start and len(y) / sr < duration - 1:
        outro_start = None  # we only read part of the file
    return {
        "path": path, "mtime": os.path.getmtime(path), "bpm": round(bpm, 2), "key": key,
        "energy": energy, "loudness": round(loud_db, 1), "first_beat": round(first_beat, 3),
        "intro_end": round(intro_end, 2) if intro_end else None,
        "outro_start": round(outro_start, 2) if outro_start else None,
        "duration": round(duration, 2), "tool": "librosa",
    }


def _safe(path: str) -> dict | str:
    try:
        return analyze_file(path)
    except Exception as e:  # noqa: BLE001
        return f"{Path(path).name}: {e}"


def analyze_many(paths: list[str], cache, workers: int | None = None, skip_done: bool = True,
                 progress=None) -> tuple[int, list[str]]:
    """Analyze files in parallel and store them in the cache. Returns (done, errors)."""
    if not available():
        raise RuntimeError("analysis needs librosa: pip install \"mcp-dj[analysis]\"")
    done_rows = cache.get_all() if skip_done else {}
    todo = []
    for p in paths:
        r = done_rows.get(p)
        try:
            mt = os.path.getmtime(p)
        except OSError:
            continue
        if r and r.get("mtime") == mt:
            continue
        todo.append(p)
    errors: list[str] = []
    n = 0
    workers = workers or max(1, (os.cpu_count() or 2) - 1)
    t0 = time.time()
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(_safe, todo):
            if isinstance(res, dict):
                cache.put(res)
                n += 1
            else:
                errors.append(res)
            if progress:
                progress(n + len(errors), len(todo), time.time() - t0)
    return n, errors
