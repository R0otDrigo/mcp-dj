import json

from mcpdj.setup_wizard import Wizard


def test_set_value_replaces_and_adds(tmp_path):
    w = Wizard(yes=True, config=str(tmp_path / "c.toml"))
    t = 'program = "mixxx"   # comment\n\n[virtualdj]\nurl = "x"\n'
    t = w.set_value(t, None, "program", '"sim"')
    t = w.set_value(t, "virtualdj", "token", '"abc"')
    t = w.set_value(t, "library", "folders", json.dumps(["C:\\Music"]))
    import tomllib
    d = tomllib.loads(t)
    assert d["program"] == "sim" and d["virtualdj"]["token"] == "abc" and d["virtualdj"]["url"] == "x"
    assert d["library"]["folders"] == ["C:\\Music"]


def test_virtualdj_setup_installs_plugin(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Documents" / "VirtualDJ").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    w = Wizard(yes=True, config=str(tmp_path / "c.toml"))
    text = w.setup_virtualdj(w.load_raw())
    dest = home / "Documents" / "VirtualDJ" / "Plugins64" / "SoundEffect"
    assert (dest / "MCPBridgeVDJ.dll").stat().st_size > 50_000
    ini = (dest / "mcp_bridge_vdj.ini").read_text()
    token = ini.split("token=")[1].strip()
    import tomllib
    cfg = tomllib.loads(text)
    assert cfg["virtualdj"]["token"] == token and cfg["virtualdj"]["url"].endswith(":8090")


def test_claude_desktop_config_is_merged(tmp_path, monkeypatch):
    home = tmp_path / "home"
    cfgdir = home / ".config" / "Claude"
    cfgdir.mkdir(parents=True)
    (cfgdir / "claude_desktop_config.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))
    monkeypatch.setenv("HOME", str(home))
    w = Wizard(yes=True, config=str(tmp_path / "c.toml"))
    w.setup_claude_desktop()
    data = json.loads((cfgdir / "claude_desktop_config.json").read_text())
    assert "other" in data["mcpServers"] and data["mcpServers"]["mcp-dj"]["args"][-2:] == ["serve", "--web"]
    assert list(cfgdir.glob("*.backup-*.json"))
