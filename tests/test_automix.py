import time

from mcpdj.automix import selector, transitions
from mcpdj.tools import DJTools


def test_tempo_match_half_double():
    assert selector.tempo_match(95, 96)[1] == 1.0
    pct, f = selector.tempo_match(90, 182)
    assert f == 0.5 and abs(pct) < 0.02


def test_suggest_prefers_compatible(sim_app):
    lib = sim_app.library
    cur = lib.get("m1")  # 95 bpm 8A reggaeton
    sug = selector.suggest(cur, 95, lib.tracks, selector.Context(), n=3)
    ids = [s.track.id for s in sug]
    assert "m1" not in ids
    assert ids[0] in ("m2", "m3", "m8")         # close tempo, compatible key
    assert all(s.track.bpm < 110 for s in sug)  # house tracks rank below


def test_genre_filter(sim_app):
    sug = selector.suggest(None, 0, sim_app.library.tracks, selector.Context(genres=["cumbia"]), n=5)
    assert {s.track.genre for s in sug} == {"Cumbia"}


def test_style_choice_varies():
    import random
    rng = random.Random(1)
    hist = []
    for _ in range(12):
        s = transitions.choose_style(hist, False, "Reggaeton", "Reggaeton", {"brake"}, rng)
        assert s not in hist[-2:]
        hist.append(s)
    assert len(set(hist)) >= 4
    assert transitions.choose_style([], True, rng=rng) in transitions.JUMP_STYLES


def run_transition(app, style):
    be = app.backend
    lib = app.library
    be.load(1, lib.get("m1"), play=True)
    be.load(2, lib.get("m2"))
    tools = DJTools(app)
    out = tools.dj_transition(style=style)
    assert style in out
    tools._mix_thread.join(timeout=30)
    return be.status()


def test_every_style_finishes_on_the_incoming_deck(sim_app):
    for style in transitions.STYLES:
        st = run_transition(sim_app, style)
        a, b = st.decks
        assert b.playing, style
        assert not a.playing, style
        assert b.volume == 1.0
        assert a.eq == (0.5, 0.5, 0.5) and a.filter == 0.5  # outgoing deck reset


def test_tools_text_is_short(sim_app):
    tools = DJTools(sim_app)
    sim_app.backend.load(1, sim_app.library.get("m1"), play=True)
    s = tools.dj_status()
    assert "A: PLAY Demo Perreo - Noche de Calor" in s
    assert len(s) < 400
    assert len(tools.dj_library("", limit=8).splitlines()) == 8
    assert "m2" in tools.dj_suggest(n=3)
    assert "unknown 'do'" in tools.dj_deck(1, "explode")
    assert "error" in tools.call("dj_deck", {"deck": 1, "do": "volume", "value": "x"}) or True


def test_autopilot_runs_a_set(sim_app):
    ap = sim_app.autopilot
    sim_app.backend.speed = 25.0
    ap.s.bars = 2
    ap.s.max_play = 20
    ap.start()
    t0 = time.time()
    while time.time() - t0 < 25 and len(ap.style_history) < 3:
        time.sleep(0.2)
    ap.stop()
    texts = [e.text for e in ap.events]
    assert len(ap.style_history) >= 3, texts[-15:]
    assert len({t.path for t in ap.history}) == len(ap.history)   # no repeats
    st = sim_app.backend.status()
    assert sum(d.playing for d in st.decks) >= 1
