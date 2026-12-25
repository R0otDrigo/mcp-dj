import json

import pytest

from mcpdj.setup_wizard import Wizard


@pytest.fixture(autouse=True)
def fake_home(tmp_path, monkeypatch):
    """Every path the wizard can touch points inside tmp_path, on any OS."""
    home = tmp_path / "home"
    home.mkdir()
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(home))
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    return home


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


def test_virtualdj_setup_installs_plugin(tmp_path, fake_home):
    home = fake_home
    (home / "Documents" / "VirtualDJ").mkdir(parents=True)
    w = Wizard(yes=True, config=str(tmp_path / "c.toml"))
    text = w.setup_virtualdj(w.load_raw())
    dest = home / "Documents" / "VirtualDJ" / "Plugins64" / "SoundEffect"
    assert (dest / "MCPBridgeVDJ.dll").stat().st_size > 50_000
    ini = (dest / "mcp_bridge_vdj.ini").read_text()
    token = ini.split("token=")[1].strip()
    import tomllib
    cfg = tomllib.loads(text)
    assert cfg["virtualdj"]["token"] == token and cfg["virtualdj"]["url"].endswith(":8090")


def test_claude_desktop_config_is_merged(tmp_path, fake_home):
    cfg = Wizard.json_clients()[0][1]
    assert fake_home in cfg.parents
    cfgdir = cfg.parent
    cfgdir.mkdir(parents=True)
    cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))
    w = Wizard(yes=True, config=str(tmp_path / "c.toml"))
    w.setup_claude_desktop()
    data = json.loads(cfg.read_text())
    assert "other" in data["mcpServers"] and data["mcpServers"]["mcp-dj"]["args"][-2:] == ["serve", "--web"]
    assert list(cfgdir.glob("*.backup-*.json"))


def test_other_mcp_apps_get_the_server(tmp_path, fake_home):
    home = fake_home
    (home / ".cursor").mkdir(parents=True)
    gemini = home / ".gemini"
    gemini.mkdir()
    (gemini / "settings.json").write_text(json.dumps({"theme": "dark"}))
    w = Wizard(yes=True, config=str(tmp_path / "c.toml"))
    w.setup_json_clients()
    cursor = json.loads((home / ".cursor" / "mcp.json").read_text())
    assert cursor["mcpServers"]["mcp-dj"]["args"][-2:] == ["serve", "--web"]
    g = json.loads((gemini / "settings.json").read_text())
    assert g["theme"] == "dark" and "mcp-dj" in g["mcpServers"]
    assert not (home / ".codeium").exists()  # apps that are not installed are left alone
    assert not Wizard.json_clients()[0][1].exists()
