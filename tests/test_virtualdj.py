import time

import pytest

from mcpdj.automix.engine import Autopilot, Settings
from mcpdj.backends.virtualdj import VirtualDJBackend
from mcpdj.library import Library, Track
from mcpdj.tools import DJTools
from types import SimpleNamespace

from fake_vdj import FakeVDJ

SONGS = {
    "C:/Music/a.mp3": {"bpm": 240.0, "len": 40.0, "key": "Am", "artist": "A", "title": "Uno"},
    "C:/Music/b.mp3": {"bpm": 240.0, "len": 40.0, "key": "Em", "artist": "B", "title": "Dos"},
    "C:/Music/c.mp3": {"bpm": 236.0, "len": 40.0, "key": "C", "artist": "C", "title": "Tres"},
}


@pytest.fixture
def vdj():
    fake = FakeVDJ(SONGS, token="secreto")
    srv = fake.serve()
    tracks = [Track(id=f"v{i}", path=p, artist=s["artist"], title=s["title"], bpm=s["bpm"], duration=s["len"],
                    key={"Am": "8A", "Em": "9A", "C": "8B"}[s["key"]], energy=6, first_beat=0.0)
              for i, (p, s) in enumerate(SONGS.items())]
    lib = Library(lambda: tracks)
    be = VirtualDJBackend(lib, f"http://127.0.0.1:{srv.server_address[1]}", token="secreto")
    yield fake, be, lib
    srv.shutdown()


def test_wrong_token_is_reported(vdj):
    fake, be, lib = vdj
    be.token = "mal"
    assert not be.connected()
    assert "password" in be.status().program


def test_load_status_and_controls(vdj):
    fake, be, lib = vdj
    assert be.connected()
    assert "loaded A - Uno" in be.load(1, lib.get("v0"), play=True)
    be.set_param(1, "eq_low", 0.2)
    be.set_crossfader(-1)
    st = be.status()
    d = st.decks[0]
    assert d.playing and d.key == "8A" and d.track.title == "Uno" and abs(d.eq[0] - 0.2) < 1e-6
    assert st.crossfader == -1
    with pytest.raises(RuntimeError):
        be.load(1, lib.get("v1"))                # deck is playing
    assert "on=1" in be.fx(1, deck=1, on=True, effect="echo")
    be.stem(1, "vocal", 0)
    assert fake.decks[1]["stems"]["vocal"] == 0
    assert be.raw("? deck 1 get_bpm") == "240.0"


def test_transitions_on_virtualdj(vdj):
    fake, be, lib = vdj
    app = SimpleNamespace(backend=be, library=lib, autopilot=Autopilot(be, lib, Settings(seed=1)))
    tools = DJTools(app)
    for style in ("bass_swap", "echo_out", "stem_swap", "cut"):
        for n in (1, 2):
            if fake.decks[n]["playing"]:
                be.action(n, "pause")
        be.load(1, lib.get("v0"), play=True)
        be.load(2, lib.get("v1"))
        msg = tools.dj_transition(style=style, bars=1)
        assert style in msg, msg
        tools._mix_thread.join(timeout=20)
        assert fake.decks[2]["playing"] and not fake.decks[1]["playing"], style
        assert fake.decks[2]["level"] == 1.0
        if style == "stem_swap":
            assert fake.decks[1]["stems"]["vocal"] == 1.0 and fake.decks[1]["stems"]["instru"] == 1.0
    assert any("effect_select 1 \"echo\"" in x for x in fake.log)
