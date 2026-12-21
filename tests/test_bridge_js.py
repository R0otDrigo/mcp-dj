import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_bridge_script_protocol():
    r = subprocess.run(["node", str(ROOT / "tests/js/bridge_harness.js"), str(ROOT / "mcpdj/mixxx_bridge/MCP_Bridge.js")],
                       capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    by_id = {m.split("|")[0]: m for m in out}
    assert by_id["0"].startswith("0|1/1|ev|hello")
    assert by_id["1"].startswith("1|1/1|ok|pong|")
    assert by_id["3"] == "3|1/1|ok|1,95"
    st = json.loads(by_id["4"].split("|", 3)[3])
    assert st["decks"][0]["bpm"] == 95 and st["decks"][0]["key"] == 22 and st["decks"][0]["intro"][0] == 1.0
    assert st["decks"][1] == {"d": 2, "ld": 0}
    assert by_id["5"].startswith("5|1/1|err|unknown op")
    assert by_id["6"] == "6|1/1|ok|0"            # toggled play 1 -> 0
    assert by_id["9"] == "9|1/1|ok|1,1"          # ramp reached 1, delayed seq ran
