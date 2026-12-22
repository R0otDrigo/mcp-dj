"""Builds the VirtualDJ plugin for Linux (same source as the Windows DLL) and talks to its HTTP
server through the real VirtualDJ backend. The fake host stands in for VirtualDJ."""
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from mcpdj.backends.virtualdj import VirtualDJBackend
from mcpdj.library import Library

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "vdj_plugin"


@pytest.mark.skipif(not shutil.which("g++"), reason="g++ not installed")
def test_plugin_http_bridge(tmp_path):
    so = tmp_path / "libmcpbridgevdj.so"
    host = tmp_path / "fake_host"
    subprocess.run(["g++", "-std=c++17", "-O1", "-shared", "-fPIC", "-o", str(so), str(SRC / "mcp_bridge_vdj.cpp"),
                    "-lpthread"], check=True)
    subprocess.run(["g++", "-std=c++17", "-O1", "-o", str(host), str(SRC / "test/fake_host.cpp"), "-ldl"], check=True)
    (tmp_path / "mcp_bridge_vdj.ini").write_text("port=8197\ntoken=clave\n")
    p = subprocess.Popen([str(host), str(so), "basic", "6"], stdout=subprocess.PIPE, text=True)
    try:
        assert "READY" in p.stdout.readline() + p.stdout.readline()
        be = VirtualDJBackend(Library(lambda: []), "http://127.0.0.1:8197", token="clave")
        assert be.raw("? deck 1 get_bpm") == "128.5"
        assert be.raw("? deck 1 get_loaded_song 'filepath'").endswith("canción ñ.mp3")
        assert be.raw("deck 1 play") == "true"
        assert be.raw("deck 1 fail") == "false"
        bad = VirtualDJBackend(Library(lambda: []), "http://127.0.0.1:8197", token="otra")
        with pytest.raises(PermissionError):
            bad.raw("? deck 1 get_bpm")
    finally:
        out, _ = p.communicate(timeout=15)
    assert "CMD deck 1 play" in out and "RELEASED" in out
