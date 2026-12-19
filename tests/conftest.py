import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mcpdj.automix.engine import Autopilot, Settings  # noqa: E402
from mcpdj.backends.sim import SimBackend  # noqa: E402
from mcpdj.library import Library, Track  # noqa: E402

TRACKS = [
    ("Demo Perreo", "Noche de Calor", "Reggaeton", 95, "8A", 6.5),
    ("Demo Perreo", "Dembow Arequipa", "Reggaeton", 96, "9A", 7.0),
    ("La Combi", "Cumbia del Misti", "Cumbia", 98, "8B", 6.0),
    ("Salsa Sur", "Sabor a Yanahuara", "Salsa", 100, "7A", 7.5),
    ("Demo Perreo", "Sin Frenos", "Reggaeton", 92, "10A", 8.0),
    ("Electro Andino", "Volcán", "House", 124, "4A", 8.0),
    ("Electro Andino", "Sillar", "House", 126, "5A", 8.5),
    ("La Combi", "Chicha Neón", "Cumbia", 97, "9B", 6.5),
]


def make_tracks(duration=60.0):
    out = []
    for i, (a, t, g, b, k, e) in enumerate(TRACKS):
        out.append(Track(id=f"m{i+1}", path=f"/music/{a} - {t}.mp3", artist=a, title=t, genre=g, bpm=b,
                         key=k, duration=duration, energy=e, source="test", first_beat=0.0))
    return out


class FakeApp(SimpleNamespace):
    pass


@pytest.fixture
def sim_app():
    lib = Library(lambda: make_tracks(), cache=None)
    be = SimBackend(lib, speed=8.0)
    ap = Autopilot(be, lib, Settings(seed=3, min_play=5))
    return FakeApp(library=lib, backend=be, autopilot=ap, config=SimpleNamespace(get=lambda k, d=None: d))
