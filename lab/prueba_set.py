"""Prueba de extremo a extremo: habla MCP como Claude, mezcla en el Mixxx real y mide el audio."""
import asyncio
import json
import re
import subprocess
import sys
import time
import urllib.request

import numpy as np
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

STYLES = sys.argv[1:] or ["bass_swap", "echo_out", "filter"]
WAV = "/tmp/set.f32"


async def main():
    p = StdioServerParameters(command=sys.executable, args=["-m", "mcpdj", "serve", "--attach"],
                              env={"PYTHONPATH": "/mcp-dj", "XDG_DATA_HOME": "/data/share", "HOME": "/data/home", "PATH": "/usr/bin:/bin"})
    async with stdio_client(p) as (r, w), ClientSession(r, w) as s:
        await s.initialize()

        async def call(name, **a):
            return (await s.call_tool(name, a)).content[0].text

        rows = [x.split(" | ") for x in (await call("dj_library", limit=100)).splitlines()]
        file_bpm = {x[1].rsplit(" [", 1)[0]: float(x[2].split()[0]) for x in rows}
        first = {}                                    # dónde cae el primer "uno" de cada canción
        for x in rows:
            m = re.search(r"first_beat=([\d.]+)", await call("dj_track", ref=x[0]))
            first[x[1].rsplit(" [", 1)[0]] = float(m[1]) if m else 0.0
        print("herramientas:", len((await s.list_tools()).tools))
        print(await call("dj_vote", rate="status"))
        for d in (1, 2):
            await call("dj_deck", deck=d, do="pause")
        await call("dj_autopilot", action="set", bars=2)
        rec = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "pulse", "-i", "mezcla.monitor", "-ac", "1", "-ar", "8000", "-f", "f32le", WAV],
                               env={"PULSE_SERVER": "unix:/tmp/run/pulse-lab", "PATH": "/usr/bin:/bin"})
        t0 = time.time()
        print(await call("dj_autopilot", action="on"))
        await asyncio.sleep(6)
        for st in STYLES:
            for _ in range(60):
                if "(ready)" in await call("dj_autopilot", action="status"):
                    break
                await asyncio.sleep(0.25)
            await call("dj_autopilot", action="next", style=st)
            gaps = []
            for _ in range(45):                       # con los dos decks sonando: ¿caen juntos los "unos"?
                vals = (await call("dj_raw", command="get [Channel1] play"), await call("dj_raw", command="get [Channel2] play"))
                if vals == ("1", "1"):
                    g = [json.loads(urllib.request.urlopen("http://127.0.0.1:8765/api/state").read())["decks"] for _ in range(1)][0]
                    beats = [(d["pos"] - first[d["title"]]) * file_bpm[d["title"]] / 60 for d in g]
                    gap = (beats[0] - beats[1] + 2) % 4 - 2
                    gaps.append(gap)
                await asyncio.sleep(0.2)
            if gaps:
                gaps.sort()
                print(f"   {st}: diferencia de compas {gaps[len(gaps) // 2]:+.2f} beats ({len(gaps)} medidas)")
            print(f"[{time.time() - t0:.0f}s]", await call("dj_status"))
        print(await call("dj_vote", rate="status"))
        await call("dj_autopilot", action="off")
        rec.terminate()
        rec.wait()
        for d in (1, 2):
            await call("dj_deck", deck=d, do="pause")
    a = np.fromfile(WAV, np.float32)
    k = 8000 // 4
    rms = np.sqrt((a[: len(a) // k * k].reshape(-1, k) ** 2).mean(1))
    on = np.where(rms > 0.01)[0]
    body = rms[on[0]:on[-1] + 1]
    low = [round((on[0] + i) / 4, 2) for i in np.where(body < 0.01)[0]]
    if low:
        print("segundos con nivel muy bajo:", low)
    print(f"audio {len(a) / 8000:.0f}s; rms medio {body.mean():.3f}; silencio dentro del set {(body < 0.01).sum() / 4:.2f}s; pico {abs(a).max():.2f}")


asyncio.run(main())
