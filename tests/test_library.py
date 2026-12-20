import sqlite3

from mcpdj.library import Library, read_mixxx, read_virtualdj


def make_mixxx_db(path):
    con = sqlite3.connect(path)
    con.executescript("""
    CREATE TABLE track_locations (id INTEGER PRIMARY KEY, location TEXT, filename TEXT, directory TEXT,
        filesize INTEGER, fs_deleted INTEGER, needs_verification INTEGER);
    CREATE TABLE library (id INTEGER PRIMARY KEY, artist TEXT, title TEXT, album TEXT, genre TEXT, location INTEGER,
        comment TEXT, duration FLOAT, samplerate INTEGER, bpm FLOAT, key TEXT, key_id INTEGER, rating INTEGER,
        timesplayed INTEGER, mixxx_deleted INTEGER);
    CREATE TABLE cues (id INTEGER PRIMARY KEY, track_id INTEGER, type INTEGER, position INTEGER, length INTEGER,
        hotcue INTEGER, label TEXT, color INTEGER);
    INSERT INTO track_locations VALUES (1,'/m/a.mp3','a.mp3','/m',1,0,0),(2,'/m/b.mp3','b.mp3','/m',1,0,0),(3,'/m/c.mp3','c.mp3','/m',1,1,0);
    INSERT INTO library VALUES (1,'X','Uno','', 'Salsa',1,'',200.5,44100,100.0,'Am',22,3,1,0),
                               (2,'Y','Dos','', 'Reggaeton',2,'',180,44100,95.0,'',0,0,0,0),
                               (3,'Z','Borrada','','Pop',3,'',100,44100,120,'C',1,0,0,0);
    INSERT INTO cues VALUES (1,1,6,88200,441000,-1,'',0),(2,1,7,8820000,882000,-1,'',0),(3,1,1,441000,0,0,'drop',0);
    """)
    con.commit()
    con.close()


def test_read_mixxx(tmp_path):
    db = tmp_path / "mixxxdb.sqlite"
    make_mixxx_db(db)
    ts = read_mixxx(db)
    assert [t.title for t in ts] == ["Uno", "Dos"]   # fs_deleted skipped
    t = ts[0]
    assert t.key == "8A" and t.bpm == 100.0 and t.id == "m1"
    assert t.intro == (1.0, 6.0)          # samples are interleaved stereo
    assert t.outro[0] == 100.0
    assert t.cues == [("drop", 5.0)]


def test_search_filters(tmp_path):
    db = tmp_path / "mixxxdb.sqlite"
    make_mixxx_db(db)
    lib = Library(lambda: read_mixxx(db))
    assert [t.title for t in lib.search("bpm:90-96")] == ["Dos"]
    assert [t.title for t in lib.search("genre:salsa")] == ["Uno"]
    assert [t.title for t in lib.search("key:Am")] == ["Uno"]
    assert lib.get("m2").title == "Dos"
    assert lib.get("/m/a.mp3").title == "Uno"
    assert "2 tracks" in lib.stats()
    assert lib.get("m2").energy is not None   # heuristic energy filled in


def test_read_virtualdj(tmp_path):
    x = tmp_path / "database.xml"
    x.write_text("""<?xml version="1.0" encoding="UTF-8"?>
<VirtualDJ_Database Version="2024">
 <Song FilePath="C:\\Music\\a.mp3" FileSize="1">
  <Tags Author="Bad Demo" Title="Perreo" Genre="Reggaeton" Stars="4" />
  <Infos SongLength="201.5" PlayCount="3" />
  <Scan Version="801" Bpm="0.631579" Key="Am" Volume="1.1" />
  <Poi Pos="0.12" Type="beatgrid" />
  <Poi Name="Drop" Pos="45.2" Num="1" />
  <Poi Pos="190.0" Type="automix" Point="fadeStart" />
 </Song>
</VirtualDJ_Database>""", encoding="utf-8")
    t = read_virtualdj(x)[0]
    assert t.artist == "Bad Demo" and round(t.bpm, 1) == 95.0 and t.key == "8A"
    assert t.first_beat == 0.12 and t.outro[0] == 190.0 and ("Drop", 45.2) in t.cues
