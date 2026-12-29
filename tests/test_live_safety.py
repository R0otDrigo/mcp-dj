"""What must not happen at a real party: bars that clash, silence, a muffled deck, a night at one tempo."""
import json
import sqlite3
import threading
import time
from types import SimpleNamespace

from mcpdj.automix import selector, transitions
from mcpdj.automix.engine import MOMENTS, Autopilot, Settings, settle_tempo
from mcpdj.backends.base import DeckState
from mcpdj.backends.sim import SimBackend
from mcpdj.library import Library, Track, merged_loader
from mcpdj.taste import Taste
from mcpdj.tools import DJTools


def track(i, bpm=100.0, genre="Cumbia", **kw):
    return Track(id=f"m{i}", path=f"/m/{i}.mp3", title=f"T{i}", artist=f"A{i}", genre=genre, bpm=bpm, key="8A",
                 duration=60, energy=6, first_beat=0.0, **kw)


def pilot(tracks, speed=1.0, taste=None, **settings):
    lib = Library(lambda: tracks)
    be = SimBackend(lib, speed=speed)
    return Autopilot(be, lib, Settings(seed=1, **settings), taste=taste)


def test_wait_lands_on_the_one():
    t = track(1)
    t.first_beat = 0.3
    for pos in (10.0, 11.234, 12.7, 13.9):
        beats = (pos - 0.3) / 0.6
        d = DeckState(1, True, True, pos=pos, duration=60, bpm=110, file_bpm=100, beat_phase=beats % 1, track=t)
        at = pos + transitions.wait_for_bar(d) * 1.1             # the deck runs 10 % faster than the file
        bar = (at - 0.3) / 2.4
        assert abs(bar - round(bar)) < 0.01
        assert at - pos < 2.4 + 0.1
    d.pos, d.beat_phase = 20.0, ((20 - 0.3) / 0.6) % 1
    at = 20 + transitions.wait_for_bar(d, not_before=0.3 + 2.4 * 10) * 1.1
    assert abs(at - (0.3 + 24)) < 0.01


def test_mix_starts_on_the_bar():
    ap = pilot([track(1), track(2)])
    be = ap.be
    be.load(1, ap.lib.get("m1"), play=True)
    be.load(2, ap.lib.get("m2"))
    be.action(1, "seek", 10.9)             # beat 18.17: the bar starts at 12.0
    hit = []
    old = be.action
    be.action = lambda d, a, v=None: (hit.append(be.status().decks[0].pos) if (d, a) == (2, "play") else None, old(d, a, v))[1]
    ap.next_deck, ap.next_track, ap.next_style = 2, ap.lib.get("m2"), "cut"
    ap._do_mix(be.status().decks[0])
    assert abs(hit[0] - 12.0) < 0.08


def test_small_library_repeats_instead_of_silence():
    ap = pilot([track(i) for i in range(4)])
    for i in range(4):
        ap.seen[f"/m/{i}.mp3"] = None
    s = ap._pick(ap.lib.get("m3"), 100)
    assert s and s.track.id == "m0"         # the one heard longest ago
    ap.s.genres = ["Vals"]                  # nothing in that genre: still music
    assert ap._pick(ap.lib.get("m3"), 100)


def test_song_that_ends_early_goes_to_the_ready_one():
    ap = pilot([track(1), track(2)])
    ap.be.load(1, ap.lib.get("m1"))
    ap.be.load(2, ap.lib.get("m2"))
    ap.next_deck, ap.next_track, ap.state = 2, ap.lib.get("m2"), "ready"
    ap._tick()
    d = ap.be.status().decks
    assert d[1].playing and d[1].volume == 1.0 and d[1].track.id == "m2"


def test_stop_half_way_leaves_a_clean_deck():
    for style in transitions.STYLES:
        ap = pilot([track(1), track(2)])
        be = ap.be
        be.load(1, ap.lib.get("m1"), play=True)
        be.load(2, ap.lib.get("m2"))
        plan = transitions.build(style, be, 1, 2, spb=0.6)
        plan.steps = [(0 if i == 0 else 99, *s[1:]) for i, s in enumerate(plan.steps)]
        stop = threading.Event()
        threading.Timer(0.1, stop.set).start()
        assert not transitions.run_plan(plan, be, 1, time.monotonic(), stop)
        time.sleep(0.05)
        a, b = be.status().decks
        assert b.playing and not a.playing, style
        assert b.volume == 1.0 and b.eq == (0.5, 0.5, 0.5) and b.filter == 0.5, style


def test_tempo_goes_home_after_the_mix():
    ap = pilot([track(1, 100), track(2, 106)], speed=30)
    ap.be.load(1, ap.lib.get("m1"), play=True)
    ap.be.load(2, ap.lib.get("m2"), play=True)
    ap.be.action(2, "sync")
    ap.be.action(1, "pause")
    assert ap.be.status().decks[1].bpm == 100
    secs = settle_tempo(ap.be, 2)
    time.sleep(secs + 0.3)
    assert abs(ap.be.status().decks[1].bpm - 106) < 0.01


def fake_djauto(tmp_path):
    (tmp_path / "src/dj_auto/motor").mkdir(parents=True)
    (tmp_path / "evaluacion").mkdir()
    (tmp_path / "biblioteca").mkdir()
    rows = [{"sesion": "s", "archivo": f"{i}-x.wav", "nota": "mala",
             "mezcla": {"tecnica": "corte en el uno", "generos": ["Reggaetón", "Salsa"]}} for i in range(6)]
    rows += [{"sesion": "t", "archivo": f"{i}-x.wav", "nota": "buena",
              "mezcla": {"tecnica": "eco y salida", "generos": ["Salsa", "Salsa"]}} for i in range(6)]
    (tmp_path / "src/dj_auto/motor/base_votos.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n{"half', "utf-8")
    con = sqlite3.connect(tmp_path / "biblioteca/biblioteca.sqlite")
    con.execute("CREATE TABLE canciones (id, ruta, bpm, tiempos, unos, correcciones, veredicto, genero, confianza_uno)")
    for i, n in (("a", "Salsa/1.mp3"), ("b", "Salsa/2.mp3")):
        con.execute("INSERT INTO canciones VALUES (?,?,?,?,?,?,?,?,?)",
                    (i, n, 95.0, "[0.1, 0.73, 1.36]", "[0, 1, 0]", "[]", None, None, 0.9))
    con.commit()
    con.close()
    (tmp_path / "evaluacion/parejas.jsonl").write_text('{"ids": ["a", "b"], "a": "1", "b": "2"}\n', "utf-8")
    return tmp_path


def test_djauto_votes_beats_and_pairs(tmp_path):
    root = fake_djauto(tmp_path)
    ta = Taste(tmp_path / "votes.jsonl", root)
    assert ta.style_factor("cut") < 0.7 < 1.3 < ta.style_factor("echo_out")
    assert ta.style_factor("filter") == 1.0                  # no votes: no opinion
    assert ta.genre_clash("reggaeton", "SALSA") == 1.0 and ta.genre_clash("Salsa", "Salsa") == 0
    a, b = (Track(id=x, path=str(root / f"musica/Salsa/{x}.mp3"), bpm=95, duration=60) for x in "12")
    ta.enrich(a)
    assert a.downbeat and a.first_beat == 0.73 and a.genre == "Salsa"
    assert selector.score(a, 95, b, selector.Context(taste=ta)) is None      # "no van juntas"
    assert selector.score(a, 95, b, selector.Context()) is not None


def test_votes_and_do_not_play(tmp_path):
    ta = Taste(tmp_path / "v.jsonl")
    ap = pilot([track(1), track(2), track(3)], taste=ta)
    tools = DJTools(SimpleNamespace(library=ap.lib, backend=ap.be, autopilot=ap))
    assert "no transition" in tools.dj_vote("good")
    ap.last_mix = (ap.lib.get("m1"), ap.lib.get("m2"), "cut")
    tools.dj_vote("bad_pair")
    tools.dj_vote("never", ref="m3")
    again = Taste(tmp_path / "v.jsonl")                      # survives a restart
    assert again.bad_pair("/m/2.mp3", "/m/1.mp3") and again.is_never("/m/3.mp3")
    assert not again.styles                                  # a bad pair doesn't blame the style
    ap.seen.clear()
    assert ap.suggestions(ap.lib.get("m1"), 100) == []
    tools.dj_vote("allow", ref="m3")
    assert [s.track.id for s in ap.suggestions(ap.lib.get("m1"), 100)] == ["m3"]


def test_moments():
    ap = pilot([track(1)])
    for m in MOMENTS:
        ap.set_moment(m)
        assert all(s in transitions.STYLES for s in ap.s.styles) and ap.s.flow in selector.FLOWS


def test_folder_ids_and_duplicates():
    mk = lambda *n: lambda: [Track(id=f"f{i}", path=p, source="folder") for i, p in enumerate(n)]  # noqa: E731
    ts = merged_loader(mk("/a/1.mp3"), mk("/b/2.mp3", "/a/1.mp3"))()
    assert [t.path for t in ts] == ["/a/1.mp3", "/b/2.mp3"] and len({t.id for t in ts}) == 2


def test_asked_style_wins_even_if_another_was_ready():
    ap = pilot([track(1), track(2)], speed=20)
    ap.be.load(1, ap.lib.get("m1"), play=True)
    ap.be.load(2, ap.lib.get("m2"))
    ap.next_deck, ap.next_track, ap.next_style, ap.running = 2, ap.lib.get("m2"), "blend", True
    ap.mix_now("cut")
    ap._do_mix(ap.be.status().decks[0])
    assert ap.style_history == ["cut"] and ap._asked_style is None


def test_a_hiccup_while_loading_does_not_ban_the_library():
    ap = pilot([track(1), track(2)])
    ap.be.load(1, ap.lib.get("m1"), play=True)
    ap._stop.set()                                  # no waiting between tries
    good, ap.be.load = ap.be.load, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("busy"))
    for _ in range(4):
        ap._prepare(ap.be.status().decks[0])
        assert ap.next_track is None
    ap.be.load = good
    ap._prepare(ap.be.status().decks[0])
    ap._prepare(ap.be.status().decks[0]) if not ap.next_track else None
    assert ap.next_track.id == "m2"


def test_never_types_when_the_search_box_has_no_focus():
    import pytest

    from mcpdj.backends.mixxx import MixxxBackend, SearchLoader
    from mcpdj.transport import Transport
    be = MixxxBackend(Library(lambda: []), Transport(), loader=SearchLoader())
    be.call = lambda *a: "0"
    with pytest.raises(RuntimeError, match="search box"):
        be.loader.focus_box()


def test_window_title_with_and_without_music():
    import re

    from mcpdj.backends.mixxx import TITLE
    for t in ("Mixxx", "Mixxx 2.5.0", "La Combi - Chicha Neón | Mixxx"):
        assert re.search(TITLE, t)
    assert not re.search(TITLE, "Manual | Mixxx - Google Chrome")


def test_needle_is_checked_right_before_the_mix():
    t2 = track(2, downbeat=True)
    t2.first_beat = 1.2
    ap = pilot([track(1), t2], speed=20)
    ap.be.load(1, ap.lib.get("m1"), play=True)
    ap._prepare(ap.be.status().decks[0])
    assert ap.be.decks[1].pos == 1.2
    ap.be.decks[1].pos = 0.0                         # what Mixxx does on its own after loading
    starts = []
    old = ap.be.action
    ap.be.action = lambda d, a, v=None: (starts.append(ap.be.decks[1].pos) if (d, a) == (2, "play") else None, old(d, a, v))[1]
    ap._do_mix(ap.be.status().decks[0])
    assert starts[0] == 1.2


def test_votes_go_back_to_djauto_once(tmp_path):
    root = fake_djauto(tmp_path / "dj")
    ev = root / "evaluacion"
    a, b = (Track(id=x, path=str(root / f"musica/Salsa/{x}.mp3"), genre="Salsa") for x in "12")
    mine = tmp_path / "votes.jsonl"
    Taste(mine, root).vote(a, b, "echo_out", True)                  # off by default: nothing is written
    assert not (ev / "escuchas.jsonl").exists()
    Taste(mine, root, teach=True).vote(a, b, "bass_swap", False)    # dj-auto has not started yet: wait for it
    assert not (ev / "escuchas.jsonl").exists()
    (ev / "escuchas.jsonl").write_text('{"half', "utf-8")
    ta = Taste(mine, root, teach=True)                              # catches up
    ta.vote(a, b, "filter", False, bad_pair=True)
    before = ta.total
    ta = Taste(mine, root, teach=True)
    votes = [json.loads(x) for x in (ev / "escuchas.jsonl").read_text("utf-8").split("\n")[1:] if x]
    assert [v["nota"] for v in votes] == ["buena", "mala", "mala"] and votes[0]["ids"] == ["a", "b"]
    assert len((ev / "aprendizaje.jsonl").read_text("utf-8").splitlines()) == 3
    assert len((ev / "parejas.jsonl").read_text("utf-8").splitlines()) == 2
    assert ta.total == before                                       # and they are not counted twice
