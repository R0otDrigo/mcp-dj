"""Local web panel: decks, recommendations, autopilot buttons and the chat with the mixing AI.

Only listens on 127.0.0.1. Stdlib only (no web framework needed).
"""
from __future__ import annotations

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .automix import transitions
from .chat import ChatAgent, ChatSettings

STATIC = Path(__file__).resolve().parent / "web_static"


def state_json(app, tools) -> dict:
    ms = app.backend.status()
    ap = app.autopilot
    decks = []
    for d in ms.decks:
        t = d.track
        decks.append({
            "deck": d.deck, "loaded": d.loaded, "playing": d.playing, "pos": round(d.pos, 1),
            "duration": round(d.duration, 1), "bpm": round(d.bpm, 2), "key": d.key, "sync": d.sync,
            "volume": round(d.volume, 2), "eq": d.eq, "filter": d.filter, "loop": d.loop,
            "title": t.label if t else ("(pista sin identificar)" if d.loaded else ""),
            "genre": t.genre if t else "", "energy": t.energy if t else None, "id": t.id if t else None,
        })
    sug = []
    try:
        live = [d for d in ms.decks if d.loaded and d.playing]
        cur = max(live, key=lambda d: d.volume) if live else None
        ctx = ap.context()
        ctx.avoid |= {d.track.path for d in ms.decks if d.track}
        from .automix import selector
        for s in selector.suggest(cur.track if cur else None, cur.bpm if cur else 0, app.library.tracks, ctx, n=6):
            t = s.track
            sug.append({"id": t.id, "title": t.label, "bpm": t.bpm, "key": t.key, "energy": t.energy,
                        "genre": t.genre, "score": s.score, "why": s.reasons})
    except Exception as e:  # noqa: BLE001
        sug = [{"error": str(e)}]
    return {
        "program": ms.program, "connected": ms.connected, "crossfader": ms.crossfader, "decks": decks,
        "autopilot": {"running": ap.running, "state": ap.state, "flow": ap.s.flow, "moment": ap.s.moment, "genres": ap.s.genres,
                      "styles": ap.s.styles, "next": ap.next_track.label if ap.next_track else None,
                      "next_style": ap.next_style, "mix_at": ap.mix_at,
                      "queue": [t.label for t in list(ap.queue)[:8]]},
        "events": [{"at": e.at, "text": e.text} for e in list(ap.events)[-25:]],
        "suggestions": sug, "styles": transitions.STYLES, "library": app.library.stats(),
        "analysis": tools.dj_analyze("status"), "time": time.time(),
    }


def start_web(app, tools, port: int = 8765) -> None:
    agent = ChatAgent(tools)
    cfg = app.config

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, json.dumps(obj, default=str).encode())

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                self._json(state_json(app, tools))
            elif self.path == "/api/config":
                self._json({"provider": cfg.get("chat.provider", "none"), "model": cfg.get("chat.model", ""),
                            "base_url": cfg.get("chat.base_url", "")})
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):
            # browsers only: refuse cross-site posts
            origin = self.headers.get("Origin", "")
            if origin and not origin.startswith(("http://127.0.0.1", "http://localhost")):
                self._send(403, b"forbidden", "text/plain")
                return
            n = int(self.headers.get("Content-Length", "0") or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                self._json({"error": "bad json"}, 400)
                return
            if self.path == "/api/tool":
                self._json({"result": tools.call(body.get("name", ""), body.get("args") or {})})
            elif self.path == "/api/chat":
                st = body.get("settings") or {}
                provider = st.get("provider") or cfg.get("chat.provider", "none")
                # config-file values belong to the config-file provider: never send them to another one
                same = provider == cfg.get("chat.provider", "none")
                settings = ChatSettings(
                    provider=provider,
                    model=st.get("model") or (cfg.get("chat.model", "") if same else ""),
                    base_url=st.get("base_url") or (cfg.get("chat.base_url", "") if same else ""),
                    api_key=st.get("api_key") or (_env_key(cfg) if same else ""),
                    effort=st.get("effort") or "medium",
                )
                self._json(agent.ask(body.get("session", "web"), body.get("message", ""), settings))
            elif self.path == "/api/chat/reset":
                agent.reset(body.get("session", "web"))
                self._json({"ok": True})
            else:
                self._send(404, b"not found", "text/plain")

    srv = ThreadingHTTPServer((cfg.get("web.host", "127.0.0.1"), port), H)
    srv.serve_forever()


def _env_key(cfg) -> str:
    import os
    name = cfg.get("chat.api_key_env", "")
    return os.environ.get(name, "") if name else ""
