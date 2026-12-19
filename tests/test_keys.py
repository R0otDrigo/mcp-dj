from mcpdj import keys


def test_parse_many_notations():
    assert keys.parse("Am") == "8A"
    assert keys.parse("A minor") == "8A"
    assert keys.parse("8a") == "8A"
    assert keys.parse("08B") == "8B"
    assert keys.parse("C") == "8B"
    assert keys.parse("F#m") == "11A"
    assert keys.parse("Gbm") == "11A"
    assert keys.parse("1m") == "8A"   # Open Key
    assert keys.parse("1d") == "8B"
    assert keys.parse("nonsense") is None


def test_mixxx_ids_round_trip():
    for i in range(1, 25):
        assert keys.to_mixxx_id(keys.from_mixxx_id(i)) == i
    assert keys.from_mixxx_id(22) == "8A"   # A minor
    assert keys.from_mixxx_id(24) == "10A"  # B minor
    assert keys.from_mixxx_id(1) == "8B"    # C major


def test_compat_and_names():
    assert keys.compat("8A", "8A") == 1.0
    assert keys.compat("8A", "9A") == 0.9
    assert keys.compat("8A", "8B") == 0.9
    assert keys.compat("8A", "2A") < 0.3
    assert keys.name("8A") == "Am" and keys.name("8B") == "C"
    assert keys.shift("8A", 1) == "3A"   # A minor + 1 semitone = Bb minor
    assert keys.relation("8A", "10A") == "+2 boost"
